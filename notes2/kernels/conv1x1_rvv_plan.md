# RVV 1×1 Conv2D Kernel for MobileNet (Plan)

Written 2026-10-27, not started. This is a handoff for the agent that implements the kernel. The
background is the board benchmark in `notes2/fpga/vcu118_mobilenet.md` ("Benchmarking"), and the
measured runs are `rvv.json`, `scalar.json` and `rvv.log` in the repo root (not committed).

## Working rules

- **The user runs Bazel, Vivado and the board.** Don't run `bazel`/`bazelisk`. Hand the user the
  exact commands and wait for the output. Plain `python3` scripts and reading files are fine.
- Commit messages carry **no links or session URLs**.
- `sw/opt/litert-micro/conv.cc` and its tests are upstream (Google) files. Keep their copyright
  header. Files written from scratch for this work get **no** Google copyright line (only the
  Apache SPDX header used in `fpga/*.py`).
- Commit only when the user asks. Work on the `study` branch.

## Why

MobileNet v1 0.25 on the VCU118 (RVV bitstream, 35 MHz) takes **858 M cycles** per inference.
The per-layer profiler shows that **CONV_2D is 98.6 % of it, and none of it uses vectors.**
`ConvPerChannel` in `sw/opt/litert-micro/conv.cc:1161` only has vector paths for **4×4** filters.
MobileNet has none, so every conv falls through to `tflite::reference_integer_ops::ConvPerChannel`
(the "Fallback kernel" `MicroPrintf`, which never reaches the board UART).

| Op | RVV build | Scalar build | Speed-up |
|---|---|---|---|
| CONV_2D (15 layers) | 846.5 M | 847.4 M | 1.00× |
| DEPTHWISE_CONV_2D (13 layers) | 7.5 M | 418.0 M | 55× (RVV kernels work) |
| Whole inference | 858.4 M | 1269.7 M | 1.48× |

Of those 15 conv layers, 14 are **1×1 pointwise** convs (about 724 M cycles, **84 %** of the
inference). Layer 0 is a 3×3 stride-2 conv (122 M, 14 %). This plan is the 1×1 kernel. Layer 0 and
a matrix-engine (VME) version are later phases at the end.

### The 1×1 layers (from `rvv.log`; channels are MobileNet v1 with α = 0.25)

| Layer | Out H×W | Cin → Cout | MACs | Cycles now | Cycles/MAC |
|---|---|---|---|---|---|
| 2 | 112×112 | 8 → 16 | 1.61 M | 79.1 M | 49 |
| 4 | 56×56 | 16 → 32 | 1.61 M | 52.3 M | 32 |
| 6 | 56×56 | 32 → 32 | 3.21 M | 78.0 M | 24 |
| 8 | 28×28 | 32 → 64 | 1.61 M | 39.0 M | 24 |
| 10 | 28×28 | 64 → 64 | 3.21 M | 64.7 M | 20 |
| 12 | 14×14 | 64 → 128 | 1.61 M | 32.4 M | 20 |
| 14, 16, 18, 20, 22 | 14×14 | 128 → 128 | 3.21 M each | 58.1 M each | 18 |
| 24 | 7×7 | 128 → 256 | 1.61 M | 29.1 M | 18 |
| 26 | 7×7 | 256 → 256 | 3.21 M | 54.8 M | 17 |
| 28 (classifier) | 1×1 | 256 → 1000 | 0.26 M | 4.5 M | 18 |
| **Total** | | | **≈ 33.9 M** | **≈ 724 M** | ~21 |

The shapes are inferred from the standard architecture. They're consistent with the measured
cycles (the reference kernel costs ~17–20 cycles/MAC, plus a per-pixel overhead that dominates at
small Cin). **Confirm them** from the model before relying on them: print the shapes in `ConvPrepare`
under npusim, or read `demos/npu_image_classification/models/mobilenet_v1_0.25_224_int8.tflite`
with a flatbuffer reader. Check padding (1×1 should be VALID, i.e. pad 0), stride 1, dilation 1, and
whether every layer has a bias.

**Target:** the RVV depthwise kernel already reaches ~1.4 cycles/MAC on this core (layer 13:
225 k MACs in 318 k cycles). A 1×1 conv is a plain GEMM, so **≤ 1.5 cycles/MAC** is a reasonable
goal: about 50 M cycles for all 1×1 layers instead of 724 M, and roughly **4–5× for the whole
inference** (858 M → ~185 M, with layer 0 then dominant).

## What a 1×1 conv computes

For the int8 TFLite conv, with filter layout OHWI = `[Cout][1][1][Cin]`, input `in[p][ic]` (p = output
pixel, since stride 1 and no padding make pixel p of the output read pixel p of the input):

```
acc[p][oc] = bias[oc] + Σ_ic (in[p][ic] + input_offset) * w[oc][ic]
out[p][oc] = clamp(requant(acc[p][oc], multiplier[oc], shift[oc]) + output_offset)
```

`requant` is exactly what `PostprocessAcc` in `sw/opt/litert-micro/accumulator_util.h` does with
vectors (bias add, left shift, `vsmul`, rounding right shift, offset, saturate, clamp). It takes accs laid
out as `[out_w][out_d]` int32 and writes int8 `[out_w][out_d]`. **Reuse it unchanged**: the depthwise
kernels use it and match the reference byte for byte.

**Fold the input offset into the bias** once in Prepare:
`eff_bias[oc] = bias[oc] + input_offset * Σ_ic w[oc][ic]`.
The inner loop then only needs `in * w`. (`RepackWeightsD48` computes `weight_sums` for the same reason.)

Range: `in` ∈ [−128, 127] and `w` ∈ [−127, 127], so each product fits in int16 × int16 → int32. With
Cin ≤ 256 the sum is ≤ 256 × 128 × 127 ≈ 4.2 M, well inside int32. `eff_bias` adds at most 128 ×
256 × 127 more, still fine.

## Design

### Vectorize over output channels (recommended)

For a block of `P` output pixels and a chunk of output channels `oc0 … oc0+vl`:

```
for ic in 0..Cin-1:
    wv  = load Wt[ic][oc0 : oc0+vl]            # repacked weights, contiguous, int8 → sext to int16
    for each pixel j in block (unrolled, P = 4):
        a   = in[p0 + j][ic]                    # scalar int8 → int16
        acc_j = vwmacc.vx(acc_j, a, wv)         # int16 × int16 → int32
store acc_j to accs[(p0 + j) * Cout + oc0 …]
```

- **Weights are repacked in Prepare** to `Wt[ic][oc]` (transposed), so each `ic` gives one contiguous
  load of `vl` output channels. Keep them **int8** and sign-extend in the loop: one `vsext.vf2` per
  weight load, amortised over P pixels. The int16 repack would need about 904 KB for all 1×1 layers and
  overflow the arena (see Memory).
- **Pixel blocking (P = 4)** reuses each weight vector 4 times. With VLEN = 128 (`vlenb` = 16), an
  e32 m4 accumulator holds 16 output channels. Four accumulators use 16 vector registers, the int16
  weights 2 (m2), and the int8 weights 1. That fits in 32. Every Cout in MobileNet is a multiple of 16.
  Try P = 8 with m2 accumulators (8 oc) as a variant if measurements suggest the scalar loads are the
  limit.
- `vwmacc.vx` takes the activation as a scalar register, so there is one scalar `lb` per (pixel, ic).
  That's cheap compared with the vector MAC, which covers 16 output channels.
- Loop order: pixel blocks outer, oc chunks middle, ic inner. The accumulators stay in registers
  across the whole ic loop. For the classifier (P = 1 pixel, Cout = 1000), the remainder loop
  handles single pixels and the oc loop covers 1000 in chunks of `vl`.
- After a block (or a whole output row) of accs is ready, call
  `PostprocessAcc(accs, eff_bias, shift_left, multiplier, shift_right, output_offset, min, max,
  &out[p0 * Cout], P_done, Cout)`.
- The pixel remainder (`H*W % P`) uses the same loop with fewer accumulators. Write it as a template
  on P, or as a P = 1 tail.

Rejected alternative: vectorizing over `ic` with a reduction (`vwredsum`) per output. That needs a
reduction per output value, and small Cin (8, 16) leaves the vector mostly empty.

Write it with RVV intrinsics (`riscv_vector.h`), like `depthwise_conv.cc`. Use inline asm only if the
compiler's register allocation is clearly the problem (`conv.cc` has `CONV_MAC` macros as a pattern).
Check the generated code with `riscv64-unknown-elf-objdump -d` from the Bazel toolchain
(`external/toolchain_coralnpu_v2/bin/`) for spills inside the ic loop.

### Where it plugs in (`sw/opt/litert-micro/conv.cc`)

1. **`OpDataConvCustom`** (in `memory_util.h`; it's shared): add `int8_t *repacked_weights_1x1`,
   `int32_t *eff_bias_1x1`, and the precomputed `uint8_t *shift_left_1x1` / `uint8_t *shift_right_1x1`.
2. **`ConvPrepare`:** if `filter_height == 1 && filter_width == 1 && stride == 1 && dilation == 1 &&
   padding == 0` and the types are int8 / int8 / int32 bias:
   - allocate `Cin * Cout` bytes with `AllocatePersistentBuffer` and transpose OHWI → `[ic][oc]`;
   - allocate `eff_bias` (Cout × int32) and fill it as described above (`input_offset` = −input zero
     point; `OpDataConv` has `input_zero_point`);
   - allocate the shift arrays and fill them with `PrepareShiftParams`. Today `ConvPerChannel` does this
     on every call;
   - request a **small** accumulator scratch buffer (`P_row × Cout × 4` bytes, e.g. one output row:
     112 × 16 × 4 = 7 KB). Don't request the full-tensor one that every conv requests today
     (`accs_buffer_index`, `H × W × Cout × 4`, 802 KB for layer 2). This may also lower
     `arena used bytes`.
   - Put the repack in a function declared in `conv.h` (like `RepackWeightsD48`), so the unit test
     calls the same code.
3. **`ConvPerChannel`:** test for the 1×1 case **before** the `make_aligned_array` filter and bias copies
   and the `PrepareShiftParams` call. Today those run on every call, even for the fallback. That wastes
   ~170 k cycles per inference on layer 28 alone, because its 256 KB filter is copied to the heap each
   time. Call the new `Conv1x1PerChannel(...)` with the Prepare data and return.
   If `repacked_weights_1x1 == nullptr` (allocation failed, or not eligible), continue down the existing
   path unchanged.
4. Leave the 4×4 paths alone.

### Memory

- **Arena:** the board reserves 2 MB (`kTensorArenaSize` in `fpga/sw/mobilenet_vcu118.cc`) and uses
  1,139,692 bytes now. The int8 repacks of all 1×1 layers are ≈ 452 KB in total (the classifier alone is
  256 KB), plus Cout × 4 bytes of `eff_bias` and Cout × 2 bytes of shifts per layer. That means about
  1.6 MB, which fits. Smaller accumulator scratch for these layers may bring it back down. The board prints
  `arena used bytes` at startup; check it. (Whether 2 MB fits the SRAM depends on the bitstream; see
  "SRAM size" in `vcu118_mobilenet.md`.)
- **Where the weights live:** the persistent buffers are in the arena, i.e. **SRAM behind the
  crossbar** (`.extbss` at `0x20000000`). Activations are there too. The existing kernels instead copy
  weights to the **heap**, which is in DTCM (`heap_location = "DTCM"` in `rules/coralnpu_v2.bzl`;
  `make_aligned_array` → `aligned_alloc`), and they do it on every call. Do the first version with the
  arena. Then **measure** the alternative of repacking once into a DTCM buffer (allocated once and never
  freed; fine for this one-interpreter program, but say so in a comment). The per-layer profiler shows
  whether weight loads from SRAM are the bottleneck. The DTCM option must not overlap the top 64 KB of
  DTCM (the loader's RAM during loading, then the stack).

## Tests

### Unit test against the reference (npusim): `sw/opt/litert-micro/test/`

The existing harness is `conv_test.cc` + `conv_test.py` (`py_test :conv_sim_test`, MPACT npusim).
It runs `tflite::reference_integer_ops::ConvPerChannel` and the optimised `ConvPerChannel` on random
data and requires **byte-exact** output. It also prints both cycle counts.

- In `run_optimized()`, add the 1×1 setup (call the new repack/prepare helper from `conv.h`) next to
  the existing 4×4 setup. Use `MockAllocatePersistentBuffer` and the mock scratch buffer.
- Add 1×1 cases to `test_cases` in `conv_test.py`. The buffers are 64 KB (`input_data`, `filter_data`,
  `output_data`) and 256 entries (`bias_data`, multipliers). Either enlarge them (the binary has 1 MB
  DTCM) or scale the spatial size down. Cover:
  - Cin 8 → Cout 16 (e.g. 56×56; 112×112 doesn't fit 64 KB), Cin 16 → 32, 32 → 32, 32 → 64,
    64 → 64, 64 → 128, 128 → 128 (14×14), 128 → 256 and 256 → 256 (7×7);
  - the classifier, 1×1×256 → 1000: needs `filter_data` ≥ 256 KB and bias/multiplier/shift arrays
    ≥ 1000 entries;
  - a pixel count that isn't a multiple of P (e.g. 5×5, or 7×7 = 49) and a Cout that isn't a multiple of
    16 (e.g. 24), to exercise the tails;
  - with and without bias (`bias_data == nullptr` path).
- The harness uses `input_offset = 128`, `output_offset = −128`, and random multipliers and shifts.
  Keep those and add one case with `input_offset = 0` and a narrow activation range (e.g. ReLU6-like
  min/max), because MobileNet's convs have a fused ReLU6.
- Command for the user: `bazelisk test //sw/opt/litert-micro/test:conv_sim_test --test_output=all`
  (the speed-up per case is printed).

### Whole model on npusim

`demos/npu_image_classification` runs the same model on npusim (`run_on_npusim`, see
`vcu118_mobilenet.md` → "Checking results"). The output scores for one image must not change at all
compared with before the kernel (same int8 scores, same output CRC32). If a scalar-build reference is
easier: the board's scalar build (`//fpga:mobilenet_run_scalar`) gives TFLM reference results for the
same input.

### Board benchmark (user)

```bash
bazelisk run //fpga:mobilenet_run -- fpga/mobilenet_images/jpg/owl.jpg \
  --tag rvv-conv1x1 --json rvv_conv1x1.json --log rvv_conv1x1.log --layers
python3 fpga/mobilenet_prep.py compare rvv.json rvv_conv1x1.json
```

Check:
- `output crc32` is identical to `rvv.log` (0x24B801FE for that image, `input crc32` 0x32C62A3D).
  Any difference is a bug, since the kernel must be exact.
- In the layer table, every 1×1 layer drops (target ≤ 1.5 cycles/MAC; the MAC counts are in the table above).
- Layer 28 loses its ~170 k cycles of filter copying, on top of the kernel speed-up.
- `arena used bytes` stays under 2,097,152.

## Acceptance

1. `conv_sim_test` passes, including all the new 1×1 cases, byte-exact.
2. The existing 4×4 cases still pass (no change to those paths).
3. The board output CRC for owl is unchanged, and the `compare` shows the 1×1 layers' speed-up.
4. `notes2/fpga/vcu118_mobilenet.md`: record the new numbers ("Board results" / "Benchmarking") and
   update the "Speed" open item. Add a short section to this file with what was done and measured.

## Later phases (not part of this work)

### Layer 0: 3×3 stride-2 conv, Cin = 3 → Cout = 8 (122 M cycles, 14 %)

Once the 1×1 kernel is in, this is the largest layer. It's a direct conv with tiny Cin, so
vectorizing over the 8 output channels alone leaves half of a 16-lane vector idle. Options: im2col
per output row (27 values per pixel), then the same `vwmacc.vx` GEMM loop with K = 27; or vectorize
over output pixels. Padding is SAME here, so the borders need care. Plan it separately after
measuring phase 1.

### VME (matrix engine, Zvt) version of the 1×1 kernel

- Hardware: `enableVme` / `VmeCoreMini`, RTL in `hdl/verilog/rvv/design/Zvt/`. It has 16 tile
  registers (16×16 int32 at VLEN = 128). Integer matmul is `vtmmu` (u8 × u8) and `vtmms`
  (**int8 × uint8**) → int32 tile accumulate. There are tile zero, move and load/store instructions too.
- Software: **nothing exists yet** besides the cocotb tests in `tests/cocotb/vme_test/`. The toolchain
  doesn't know the opcodes; `vme_test_utils.h` and `vme_matmul_test_program.cc` emit them with
  `.insn` / `.word`. Reuse those wrappers.
- Mapping: the 1×1 conv is a GEMM with M = pixels, K = Cin, N = Cout. The model is int8 × int8, so
  store the weights as `w + 128` (uint8) at Prepare and use `vtmms`. Then subtract
  `128 × Σ_ic in[p][ic]` per pixel, plus the same `eff_bias` fold for the input offset.
- FPGA: upstream has `matrix_*` configurations at 30 MHz for the Nexus board only. The VCU118 targets
  build the vector subsystem (`fpga/BUILD`, "VCU118 builds the vector (RVV only) subsystem"). A VCU118
  matrix bitstream needs new targets and timing closure. Keep the RVV kernel as the fallback when there
  is no VME, and compare the two bitstreams with the same ELF and different `--tag`s.

## Key files

| File | What |
|---|---|
| `sw/opt/litert-micro/conv.cc` | `ConvPerChannel` dispatch (line ~1161), `ConvPrepare` (~1300), `RepackWeightsD48` (weight_sums pattern) |
| `sw/opt/litert-micro/conv.h` | Exported functions (put the 1×1 repack here) |
| `sw/opt/litert-micro/memory_util.h` | `OpDataConvCustom`, `make_aligned_array` |
| `sw/opt/litert-micro/accumulator_util.h` | `PrepareShiftParams`, `PostprocessAcc` (reuse) |
| `sw/opt/litert-micro/depthwise_conv.cc` | Style reference for an RVV kernel that matches the reference byte for byte |
| `sw/opt/litert-micro/test/conv_test.{cc,py}`, `test/BUILD` | Unit test harness (npusim) |
| `fpga/sw/mobilenet_vcu118.cc` | Board program, uses `Register_CONV_2D()` from `conv.cc`; prints the per-layer profile |
| `notes2/fpga/vcu118_mobilenet.md` | Board flow, benchmark, results |
