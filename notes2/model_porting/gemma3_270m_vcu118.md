# Gemma 3 270M on the VCU118: Findings and Plan

Written 2026-10-27, not started. Covers what the repo's Gemma kernel tests are, how they handle
memory, what a Gemma run on the VCU118 would need, and a staged plan that starts with one decoder
layer. Background: `notes2/model_porting/mobilenet_v2_vcu118.md` (the first model with weights in
DDR) and `notes2/fpga/vcu118_uart_loader.md` (the loader and its 115200 limit).

## Working rules

Same as the MobileNet v2 port:
- **The user runs Bazel, Vivado and the board.** Hand over the exact commands and wait for output.
- Host Python outside Bazel goes in a uv project in the repo (`demos/`), run in the FHS shell.
- Commit messages carry **no links or session URLs**. Commit only when asked; branch `study`.
- Files written from scratch get **no** Google copyright line (Apache SPDX header only).
- **The UART loader stays as it is:** 115200 baud (921600 doesn't work), every run sends every
  segment, and there's no CRC-skip (rejected 2026-10-27). Ask before proposing loader changes.

## Summary

- The Gemma code in the repo is a **set of RVV kernels with per-kernel tests**, not a model runner.
  Nothing loads a whole model, keeps a KV cache, or runs layers in order.
- The kernels cover most of a decoder layer's compute (linear layers, attention, RMSNorm, GeGLU,
  residual add), in fp32 and bf16, and int8 for the matmul only.
- **Full Gemma 3 270M fits in DDR but can't be loaded in practice:** ~270 MB (int8) or ~540 MB
  (bf16) at 11.1 KB/s is **~7 h or ~13.5 h per run**. This is the blocker, not the compute.
- Each decode token is ~270 M MACs, about the same as MobileNet v2 per image. With all weights read
  from uncached DDR for every token, expect **minutes per token**, likely limited by DDR bandwidth.
- **Plan:** run **one decoder layer** on the board first. Do timing with weights generated on the
  core (nothing to load), then correctness with real weights (~17 min bf16 load). Extrapolate to the
  full model from the measured per-layer cycles, then decide about a faster DDR load path, which
  would need a new bitstream.

## What the Gemma tests are

Directory: `tests/cocotb/rvv/ml_ops/gemma_kernels/` (upstream, Google copyright).

| Kernel (file) | Entry points | Types | Role in Gemma |
|---|---|---|---|
| `rvv_matmul.cc` | `rvv_gemv_1d_f32(A, B, C, K, N)`, `rvv_tiled_matmul_2d_f32(A, B, C, M, K, N)` | fp32 | Linear layers: GEMV for decode (M=1), tiled GEMM for prefill |
| `rvv_bf16_matmul.cc` | `rvv_gemv_1d_bf16`, `rvv_tiled_matmul_2d_bf16` | bf16 | Same |
| `rvv_int8_matmul.cc` | `rvv_gemv_int8(A, B, C, K, N)`, `rvv_matmul_int8(A, B, C, M, K, N)` | int8 → **int32** | Same, but no scales or requantization |
| `rvv_flashattention_kernel.cc` | `FlashAttentionRVV(q_heads, kv_heads, q_len, kv_len, dim, Q, K, V, O)`, `FlashAttentionRVV_Bf16` | fp32, bf16 | Grouped-query attention (4 Q heads share 1 KV head). **No causal mask, no sliding window** (the golden model is "unmasked") |
| `rvv_rms_norm.cc` | `RmsNormF(seq_len, hidden, eps, in, …)`, `RmsNormBf16` | fp32, bf16 | RMSNorm |
| `rvv_tanh_gelu_mul.cc` | `rvv_tanh_gelu_mul_f32(gate, up, out, n)`, `_bf16` | fp32, bf16 | GeGLU: `gelu_tanh(gate) * up` |
| `rvv_residual_add.cc` | `rvv_residual_add_f32(A, B, Y, n)`, `_bf16` | fp32, bf16 | Residual connections |

Each `*_runner.cc` is a small `main()`. It reads `active_*` dimension variables from `.data`, calls
one kernel on fixed-size global buffers, stores `mcycle` in `cycle_count`, and returns, which halts
the core.

**How they run:**
- **Simulation (cocotb):** `cocotb_test_suite` targets against `RvvCoreMiniHighmemAxi` (Verilator
  or VCS), all tagged `manual`. The Python test writes inputs to the buffers by symbol name, starts
  the core, waits for halt, reads the output back and compares it with NumPy (cosine similarity for
  attention). Inputs are synthetic (`np.random.seed(42)`) unless `test_data/*.npy` exists. That
  folder isn't in our checkout. `tests/cocotb/dump_gemma_tensors.py` fills it from
  `google/gemma-3-270m-it` (layer 0 Q/K/V/O and the first RMSNorm), using PyTorch and Transformers
  outside Bazel (`third_party/gemma_requirements.txt`).
- **FPGA:** `fpga_tests/run_gemma_matmul_fpga.py` and `run_gemma_matmul_bf16_fpga.py` (matmul only)
  use `coralnpu_test_utils/sim_backends/fpga_test_fixture.py` → `FtdiSpiMaster` → the C++
  `nexus_loader`. That's the **Nexus board's FTDI SPI path**. Our VCU118 flow only has the ROM UART
  loader, so these scripts don't run on our board as they are.
- Matmul test shapes come from Gemma 3 270M: 1×640×512 (single-token decode GEMV), 1×1024×64,
  12×640×512 (12-token prefill), 64×256×512.

## How they handle memory

There's no tiling between memories, no DMA, no cache: **each test sizes its buffers for one layer
and puts them where they fit.**

| Test | Buffers | Where |
|---|---|---|
| int8 matmul | up to 128×640 + 640×512 int8, 128×512 int32 (~0.6 MB) | DTCM (`.data`) |
| fp32 / bf16 matmul | up to 256×640, 640×1024, 256×1024 | DDR (`.ddr_data`) |
| flash attention | Q, K, V, O: 4×256×640 floats each (2.6 MB each) | DDR (`.ddr_data`) |
| flash attention scratch | `float S_buf[1024]` (4 KB) per row | stack (DTCM) |
| tanh-GELU-mul | Gate, Up, Output | DDR (`.ddr_data`) |

- The kernels stream straight from DDR. This is the same situation as MobileNet v2's weights.
- The DDR targets set `enable_vmem = False`: a segment at `0x80000000` makes the flat `.bin` 2 GB,
  which `srec_cat` can't handle. The v2 MobileNet targets use the same fix.
- All binaries are 1 MB ITCM / 1 MB DTCM (the highmem layout), the same as our bitstream.

## Gemma 3 270M: size and compute

Architecture figures are **from memory, not checked**. Check them against the model's
`config.json` before relying on them (step 1).

| | Value |
|---|---|
| Layers | 18 |
| Hidden size | 640 |
| Attention | 4 query heads, 1 KV head, head dim 256 (Q is 1024 wide) |
| FFN | GeGLU, intermediate 2048 |
| Vocabulary | 262,144; the embedding is tied to the output projection |
| Parameters | ~270 M: ~168 M embedding (262,144 × 640) + ~100 M in the layers |
| Attention pattern | local sliding window and global layers interleaved (5:1); QK-norm; RMSNorm before and after each sublayer; RoPE |

Per decoder layer (weights; decode MACs per token equal the weight count):

| Projection | Shape | Weights |
|---|---|---|
| q_proj | 640 → 1024 | 655,360 |
| k_proj, v_proj | 640 → 256 each | 327,680 |
| o_proj | 1024 → 640 | 655,360 |
| gate_proj, up_proj | 640 → 2048 each | 2,621,440 |
| down_proj | 2048 → 640 | 1,310,720 |
| **Total** | | **~5.57 M → 5.6 MB int8, 11.1 MB bf16** |

| | int8 | bf16 |
|---|---|---|
| One layer | 5.6 MB, ~8.5 min to load | 11.1 MB, **~17 min** |
| 18 layers | ~100 MB, ~2.5 h | ~200 MB, ~5 h |
| Embedding / output projection | ~168 MB, ~4.2 h | ~336 MB, ~8.4 h |
| **Whole model** | **~270 MB, ~7 h** | **~540 MB, ~13.5 h** |
| Fits in DDR (`0x80000000`–`0xBFFFFFEF`, ~1 GB) | yes | yes |

Load times are at 11.1 KB/s (115200 baud, measured).

**Compute per decode token:** ~100 M MACs in the layers + ~168 M for the logits ≈ **270 M MACs**,
about MobileNet v2's ~300 M. Every weight byte is read from DDR once per token (a GEMV has no reuse).

Measured with MobileNet v2 on the board (2026-10-27, `notes2/fpga/vcu118_mobilenet.md`):
- **Streaming DDR reads:** RVV `Memcpy` DDR → SRAM moves **0.672 bytes/cycle ≈ 23.5 MB/s** at 35 MHz.
  That's the best case for reading weights: **~11.5 s per token** for 270 MB of int8 and **~23 s** for
  bf16, before any compute.
- **Byte-at-a-time DDR reads cost ~15 extra cycles each:** the reference conv runs ~33 cycles/MAC with
  weights in DDR and ~17 with weights in ITCM. A kernel that reads weights with scalar loads would
  be far slower than the streaming figure. The Gemma GEMV kernels must stream weights with vector
  loads (they do: `vle` on B rows), and that's worth checking against the 0.672 bytes/cycle bound in
  step 2.
- For comparison, MobileNet v2 takes 301 s per image on the reference conv.

KV cache: 1 KV head × 256 × (K + V) = 512 values per token per layer; 18 layers × 512 tokens × 2 bytes
(bf16) ≈ 9.4 MB. Small next to the weights; it lives in DDR.

## What's missing for a full model

| Piece | Status |
|---|---|
| Linear layers | kernels exist (fp32, bf16, int8). int8 returns int32 with no scales: a quantized path needs per-channel scales and requantization (or dequantize to bf16 per row) |
| Attention | kernel exists; needs a **causal mask** for prefill and a **sliding window** for local layers. Decode (q_len = 1) needs neither |
| RoPE | **missing**: no rotary-embedding kernel in `sw/` or the Gemma tests |
| QK-norm, the extra norms | the RMSNorm kernel can do them; Gemma's `(1 + weight)` scaling must be checked against the kernel |
| GeGLU, residual add | kernels exist |
| Embedding lookup (scaled by √640) | missing (simple: a row copy from DDR) |
| Logits + argmax over 262k | missing; a GEMV over the tied embedding plus a scan |
| KV cache, layer loop, token loop | missing: a board program like `mobilenet_vcu118.cc` |
| Weight export and packing | missing: a host script (uv project) from the HF checkpoint to one binary blob in DDR, with an offset table |
| Tokenizer | host side (`transformers` or `sentencepiece` in uv), sending token IDs in DDR like the image batch |
| Loading | the blocker: hours at 115200 |

Reusing the kernels: they're compiled as `srcs` in `tests/cocotb/rvv/ml_ops/gemma_kernels/BUILD`, and
there's no `cc_library` for them. Board programs in `fpga/` need either a `cc_library` in that BUILD
(an upstream file: keep its copyright, add minimal targets) or `exports_files` for the `.cc` files.

## Plan

### Step 1. Facts on the host (uv project, no board)

- New uv project `demos/gemma_check/` (Python 3.11, `torch` CPU, `transformers`, `numpy`). Download
  `google/gemma-3-270m-it` (Hugging Face login and license acceptance needed: **user**).
- Print `config.json` and per-tensor shapes and dtypes. Correct the architecture table above.
- Run one prompt in fp32 and bf16, and save layer 0's input, output and every intermediate
  (`.npy`). These are the references for step 3. `tests/cocotb/dump_gemma_tensors.py` shows the
  hook approach.

### Step 2. One layer, timing only (synthetic weights, nothing to load)

- Board program `fpga/sw/gemma_layer_vcu118.cc`: one decoder layer in **bf16** (all kernels exist in
  bf16; int8 lacks the rest), decode mode (q_len = 1) over a fake KV cache of N past tokens.
- Weights and the KV cache in `.ddr_bss` (NOLOAD, nothing over UART), **filled on the core** with a
  PRNG. Activations (640 or 2048 values) in DTCM.
- Print a `LAYER`-style line per kernel (cycles, instret), like `mobilenet_vcu118.cc`.
- RoPE is missing: time the layer without it first. It's O(1024) per token, negligible next to 5.6 M
  MACs.
- Result: cycles per layer and per kernel → **seconds per token ≈ 18 × layer + logits GEMV**. Time
  the logits GEMV as one 640 × 262,144 bf16 GEMV over synthetic data in DDR (336 MB).
- Load time: only the program (~200 KB, ~20 s).

### Step 3. One layer, correctness (real weights)

- Export layer 0's bf16 weights from step 1 into one blob with an offset table (~11.1 MB), as a
  `.ddr_data` array (`generate_cc_arrays(section = "ddr_data")`) or as `--data blob@0x80000000`.
  **~17 min per load** at 115200.
- Add RoPE, the causal mask (prefill), QK-norm and Gemma's norm variant until the board's layer-0
  output matches step 1's reference (cosine similarity ≥ 0.999 for bf16; byte-exact isn't expected
  across bf16 kernel orderings).
- Input: the reference's layer-0 input for one token, in DDR like an image.

### Step 4. Decide: loading path (user)

With steps 2–3 measured:
- seconds per token for the full model;
- whether a faster DDR load path is worth a **new bitstream**. Options: a JTAG-to-AXI master driven
  from Vivado Tcl, or bringing the Nexus SPI path (`nexus_loader`) to the VCU118.
- int8 with scales (half the bytes, more kernel work) vs. bf16 (kernels exist, twice the bytes).

Don't start the full model before this decision. At 115200 every run costs 7–13.5 hours of loading.

### Step 5. Full model (only after step 4)

Weight packer for all layers and the embedding; board program with the layer loop, the KV cache,
local and global attention, logits and argmax; host side for the tokenizer, sending prompt token IDs
and reading generated IDs back.

## Open questions for the user

- Use the HF checkpoint (needs a Hugging Face account and accepting Gemma's license), or random
  weights only for now (steps 2 and 4 only)?
- bf16 first (recommended: all kernels exist) or go straight to int8?
- Is a bitstream change for faster DDR loading acceptable later? It decides whether step 5 is
  realistic.

## Key files

| File | What |
|---|---|
| `tests/cocotb/rvv/ml_ops/gemma_kernels/*.cc` | The RVV kernels and their per-kernel runners |
| `tests/cocotb/rvv/ml_ops/gemma_kernels/BUILD` | Kernel test binaries (`enable_vmem = False` for DDR buffers), cocotb suites |
| `tests/cocotb/rvv/ml_ops/gemma_kernels/cocotb_tests/` | Simulation tests and the NumPy golden models |
| `tests/cocotb/rvv/ml_ops/gemma_kernels/fpga_tests/` | Nexus-board matmul tests (FTDI SPI, not our UART) |
| `tests/cocotb/dump_gemma_tensors.py` | Extracts real layer-0 tensors from `google/gemma-3-270m-it` |
| `coralnpu_test_utils/sim_backends/fpga_test_fixture.py`, `coralnpu_test_utils/ftdi_spi_master.py` | The Nexus SPI host path |
| `fpga/sw/mobilenet_vcu118.cc` | Pattern for a VCU118 board program (UART output, DDR calibration wait, cycle lines) |
| `toolchain/coralnpu_tcm.ld.tpl` | `.ddr_data` / `.ddr_bss` at `0x80000000` |
