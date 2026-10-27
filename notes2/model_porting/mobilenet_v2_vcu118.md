# Porting MobileNet v2 (int8) to the VCU118 Board

Written 2026-10-27; **ported and running on the board the same day** (see "Done" at the end). A handoff for the agent doing the port. It covers the general
checklist for any new model, then step by step for **Arm's MobileNet v2 1.0 224 int8**, the model
chosen to replace MobileNet v1 0.25 on the board.

Background: `notes2/fpga/vcu118_mobilenet.md` (the board flow, the benchmark),
`notes2/kernels/conv1x1_rvv_plan.md` (the conv kernel this model needs to be fast), and
`demos/model_check/` (the host check that picked this model).

## Working rules

- **The user runs Bazel, Vivado and the board.** Don't run `bazel`/`bazelisk`. Hand over the exact
  commands and wait for the output.
- Host Python outside Bazel goes in a uv project in the repo (`demos/model_check/` already exists),
  run inside the FHS shell (`nix develop`; `flake.nix` provides `uv` and `python311`).
- Commit messages carry **no links or session URLs**. Commit only when the user asks; branch `study`.
- Files written from scratch get **no** Google copyright line (just the Apache SPDX header used in
  `fpga/*.py`). Edited upstream files keep theirs.

## Why this model

The current model (Keras MobileNet v1 0.25, converted by us) was calibrated on noise and reads the
board's input as pixels in [0, 1] instead of [−1, 1]. Its outputs are flat 5-way ties, so no image
gets a real answer (`notes2/fpga/vcu118_mobilenet_accuracy_plan.md`).

| | Current: v1 0.25 int8 (ours) | New: v2 1.0 224 int8 (Arm ML-Zoo) |
|---|---|---|
| Format | full int8, per-channel | full int8, per-channel (`MLIR Converted`) |
| Size | 0.60 MB | **4.02 MB** |
| Input | `[1,224,224,3]` int8, scale 1/255, zp −128 → pixels mean [0, 1] | `[1,224,224,3]` int8, scale 2/255, zp −1 → pixels mean [−0.996, 1.004] |
| Output | `[1,1000]` int8 softmax, scale 1/256, zp −128 | **`[1,1001]`** int8 softmax, scale 1/256, zp −128 (index 0 = background) |
| Ops | CONV_2D 15, DEPTHWISE_CONV_2D 13, MEAN, SHAPE, STRIDED_SLICE, PACK, RESHAPE, SOFTMAX | CONV_2D 36, DEPTHWISE_CONV_2D 17, **ADD 10, AVERAGE_POOL_2D 1**, RESHAPE, SOFTMAX |
| Compute | ~41 M MACs | **~300 M MACs** |
| Accuracy | flat, nearly random on the samples | ImageNet top-1 69.7 % (Arm). Host check: 10 of 12 samples sensible, mostly 40–94 % confidence |

Host check (user's run, 2026-10-27, `uv run check_model.py`, XNNPACK kernels): bird → chickadee 80 %,
cat → Egyptian cat 66 %, cat_on_snow → lynx 45 % (Egyptian cat 2nd), dragonfly 87 %, grace_hopper →
military uniform 66 %, hot_dog → hotdog 41 %, labrador → Labrador retriever 28 %, owl → ruffed grouse
30 % (miss), parrot → macaw 91 %, potato_chips → packet 79 %, both sunflowers → daisy 94 %.

**Source (pin this):** `ARM-software/ML-zoo` at commit `e0aa361b03c738047b9147d1a50e3f2dcb13dbcb`,
`models/image_classification/mobilenet_v2_1.0_224/tflite_int8/mobilenet_v2_1.0_224_INT8.tflite`.
Fetch URL `https://github.com/ARM-software/ML-zoo/raw/<commit>/<path>` (Git LFS, so use `github.com/.../raw/`,
not `raw.githubusercontent.com`). 4,020,936 bytes, **sha256
`bd8d56b80557a5fca7acf14f61e5339285c02810f7d7afa714b9763fc4b86e95`** (SHA-1 `8de7996d…` as in Arm's
README). Both were checked on 2026-10-27. Apache-2.0. Arm made it by post-training quantization on
ImageNet validation images (their `recreate_model/`).

**Labels:** Arm's labels are byte-identical to our
`demos/npu_image_classification/models/imagenet_labels.txt` (1001 lines, line 0 `background`).
Reuse that file. With 1001 outputs the **label offset is 0** (today's code adds 1).

## Checklist for any model (do this first, for v2 and any later one)

`demos/model_check/check_model.py` prints most of this. The per-layer shapes below came from a
throwaway flatbuffer reader; the agent may add a `--layers` option to `check_model.py` to print them.

| Check | Why | v2 answer |
|---|---|---|
| No uint8 tensors, int8 input/output | TFLite Micro refuses the old uint8 scheme | ok |
| Ops | `MicroMutableOpResolver<N>` must list exactly what the model uses | 6 ops, 2 new |
| Input shape, scale, zero point | Board sends `pixel − 128` int8 of a 224×224 bilinear stretch. That is right only if scale ≈ 2/255 and zp ≈ −1 (→ [−1, 1]) | ok (exact value is pixel − 128.5, so within ½ step) |
| Output size | `kNumClasses`, the `OUT` lines, host parsing, label offset | 1001, offset 0 |
| Model size → where it lives | ITCM 1 MB (shared with code), DTCM 1 MB (top 64 KB = loader/stack, heap in DTCM), SRAM 4 MB @ `0x20000000` (arena), DDR 2 GB @ `0x80000000` | 4.02 MB → **DDR** |
| Arena | TFLM tensors + scratch buffers of our RVV kernels, in SRAM (`.extbss`) | see "Arena" below |
| Which kernels hit RVV paths | Sets expected speed (`vcu118_mobilenet.md`, Benchmarking) | depthwise yes, conv no |
| Run time | `--monitor` default is 120 s + 30 s per image | minutes per image |
| Load time | UART at 115200 ≈ 11.1 KB/s | ≈ 6 min for the model |

## v2 layer facts

From the model file (stride and padding not shown):

- **Conv:** 35 of 36 CONV_2D are **1×1**. Layer 0 is 3×3 (3 → 32, stride 2, 224 → 112). The largest
  activations are at 112×112 (×16, ×32, ×96). The last conv is the classifier, 1×1×1280 → 1001,
  with a **1.28 MB filter**.
- **Depthwise:** all 17 are 3×3, some stride 2. Largest output 56×56×144.
- **ADD:** residual connections between same-shape tensors (56×56×24, 28×28×32, 14×14×64,
  14×14×96, 7×7×160).
- **AVERAGE_POOL_2D:** 7×7×1280 → 1×1×1280 (global pool), then the classifier conv, RESHAPE to `[1001]`, SOFTMAX.

## Kernel choice for v2: RVV depthwise, reference conv

Register the **TFLM reference CONV_2D** (`op_resolver.AddConv2D()`) in the RVV build of the v2
program, **not** `coralnpu_v2::opt::litert_micro::Register_CONV_2D()`. Keep the RVV depthwise kernel.
Reasons:

1. **No speed lost.** The RVV conv has paths for 4×4 filters only. Every v2 conv (1×1 and the 3×3)
   would fall back to the reference code anyway (`ConvPerChannel`, `sw/opt/litert-micro/conv.cc:1161`).
2. **Its Prepare would break the arena.** `ConvPrepare` requests a full-output int32 scratch buffer
   for every conv (`H × W × Cout × 4`). That is up to **4.82 MB** on v2 (112×112×96), more than the
   whole 4 MB SRAM, so `AllocateTensors` would fail.
3. **It copies every filter to the DTCM heap on every call** (`make_aligned_array`), before falling
   back. The classifier's 1.28 MB filter doesn't fit in DTCM, so the allocation would fail. That's
   harmless (the fallback uses the original pointer) but pointless work.

Switch to the RVV conv once the 1×1 kernel from `notes2/kernels/conv1x1_rvv_plan.md` exists and its
Prepare asks for small scratch only. That plan's shapes were for v1. v2's 1×1 layers are the same
kind but bigger (Cin and Cout up to 1280 and 1001), so extend its unit-test cases then.

Register the other new ops with the TFLM reference kernels: `AddAdd()`, `AddAveragePool2D()`,
`AddReshape()`, `AddSoftmax()`. `sw/opt/litert-micro/pooling.cc` only has MAX_POOL_2D. The resolver
becomes `MicroMutableOpResolver<6>`.

The scalar build (`-DSCALAR_ONLY`) registers the reference DEPTHWISE_CONV_2D as today, so the two
v2 builds differ only in depthwise. That's a clean benchmark of the depthwise kernel on a bigger model.

## Arena

TFLM's planner places tensors and scratch buffers in the arena by lifetime, so the peak is about the
worst single op, not the sum. Estimates from the model's shapes (activations int8; RVV depthwise
scratch is int32 `H × W × C`):

| Where | Live tensors | RVV depthwise scratch | Total |
|---|---|---|---|
| Conv 3 (112×112×16 → ×96) | 0.20 + 1.20 MB | — | ~1.4 MB |
| Depthwise 4 (112×112×96 → 56×56×96) | 1.20 + 0.30 MB | 1.20 MB | ~2.7 MB |
| Depthwise 7 (56×56×144, stride 1) | 0.45 + 0.45 MB (+ 75 KB residual) | 1.81 MB | ~2.8 MB |

- Set `kTensorArenaSize` (`fpga/sw/mobilenet_vcu118.cc`, today 2 MB) to **3.5 MB** for v2. SRAM is
  4 MB (`EXTMEM` in `toolchain/coralnpu_tcm.ld.tpl`), and `.extbss` holds only the arena (check with
  `riscv64-unknown-elf-size -A` / `nm` that nothing else lands in EXTMEM). It's NOLOAD, so the bigger arena costs
  no load time.
- The board prints `arena used bytes`. Record it, then trim the reservation to that plus margin.
- The scalar build doesn't use the depthwise scratch, so it should need ~1.5 MB.

## Where the model lives: DDR

4.02 MB fits in neither ITCM nor, with the arena, SRAM. Put it in **DDR**:

- `rules/utils.bzl` → `generate_cc_arrays(..., section = "ddr_data")` adds
  `__attribute__((section(".ddr_data"), aligned(16)))` to the array. The linker script places `.ddr_data`
  at `0x80000000` as a loadable segment, so the UART loader sends it like any other ELF segment.
  The loader already refuses DDR writes before calibration, and the program waits for calibration
  before touching DDR (`WaitForDdrCalibration`, done before `GetModel`).
- No overlap with the image batch: model at `0x80000000` (4 MB), batch header at `0xBFFFFFF0`,
  images from `0xC0000000`.
- **Name the downloaded file without dots** (e.g. `downloaded_file_path = "mobilenet_v2_1_0_224_int8.tflite"`).
  TFLM's `generate_cc_arrays.py` names the array `g_` + the text between the last two dots
  (`mobilenet_v1_0.25_224_int8.tflite` became `g_25_224_int8_model_data`), so a dotted name would give
  `g_0_224_INT8_model_data`. Check the generated header for the actual symbol.

**Load time.** ~4 MB at 11.1 KB/s is about **6 minutes** per run, on top of the images. The UART is
limited to 115200: `--baud 921600` was tried on the board on 2026-10-27 and doesn't work
(`vcu118_uart_loader.md`). Skipping segments already in DDR (by read-back CRC) was considered and
**rejected** by the user on 2026-10-27: every run sends the whole model, and the loader's
read-back CRC check after each write stays as it is. Don't add it.

**Speed risk: weights in DDR.** In v1 the weights are in ITCM. In v2, the reference conv reads a
weight byte from DDR for every MAC, through the crossbar and DDR controller, with no data cache. That
may be much slower than the v1 path. **Measure before fixing:** compare v2's per-layer cycles/MAC
(`LAYER` lines, MACs from the shapes above) with v1's ~17–20 cycles/MAC for 1×1 layers. If DDR
dominates, the fix belongs in the conv path: copy each layer's filter in bulk into SRAM or DTCM first.
The RVV kernels already do this with `make_aligned_array`, and the 1×1 kernel's Prepare repack can
target fast memory. Don't add a general model-copy at startup: there isn't room.

## Step by step

### 1. Fetch the model with Bazel

- `MODULE.bazel`: an `http_file`, like the sample images (`mobilenet_image_*`):
  `name = "mobilenet_v2_int8_model"`, the pinned URL above, the sha256 above,
  `downloaded_file_path = "mobilenet_v2_1_0_224_int8.tflite"`. The user then runs Bazel, and
  `MODULE.bazel.lock` changes; that's expected.
- `fpga/BUILD`: `generate_cc_arrays` twice (`.cc` and `.h`, as in `demos/npu_image_classification/BUILD`)
  with `section = "ddr_data"`, plus a `cc_library` (`mobilenet_v2_1_0_224_int8_lib`).
- `demos/model_check/fetch_models.py` already downloads the same file by the `master` URL. Switch it
  to the pinned commit URL too (same sha256).

### 2. Board program: one source, model chosen at build time

Don't fork `fpga/sw/mobilenet_vcu118.cc`. Select the model with a define, e.g.
`-DMODEL_MOBILENET_V2`, and keep everything model-specific in one block at the top:
- the model header and array symbol;
- `kNumClasses` (1000 / 1001);
- `kTensorArenaSize` (2 MB / 3.5 MB);
- the op list (`RegisterOps`, resolver size);
- a model name for the banner.

Changes:
- **Banner:** `MOBILENET VCU118 (<kernels>)` plus a new line `model: mobilenet_v2_1.0_224_int8`, and
  `classes: 1001`. The host reads `classes:`. A log without it means 1000, which keeps old logs valid.
- **`kNumClasses` everywhere:** `inference_output`, the output-tensor size check, `PrintResults`.
  Top-k already loops to `kNumClasses`, and so do the `OUT` lines (1001 → 32 lines, last one with 9 bytes).
- **Op resolver:** as in "Kernel choice" above.
- **Arena:** the new size; `.extbss` as today.
- **Input check:** `input->bytes != kImageBytes` stays (224×224×3 for both models).
- Leave `kImageAddr`, the batch header and the benchmark lines (`LAYER`, `copy cycles`, …) as they are.

`fpga/BUILD`: targets `mobilenet_v2_vcu118` (RVV depthwise, reference conv) and
`mobilenet_v2_vcu118_scalar` (`-DSCALAR_ONLY`), with the same `itcm_size_kbytes`/`dtcm_size_kbytes = 1024`,
the v2 model library, and the new define. Extend the `mobilenet_run` `py_binary` loop with the two v2
suffixes so `bazel run //fpga:mobilenet_v2_run -- …` exists.

### 3. Host side: classes from the log

`fpga/mobilenet_lib.py` hardcodes `NUM_CLASSES = 1000` and the `+ 1` label offset.
- `parse_log`/`parse_scores`/`top_k`/`read_reference`/`compare`/`decode`: take the class count from
  the log's `classes:` line (default 1000), not the constant.
- **Label offset** = `len(labels) − classes` (0 for 1001, 1 for 1000), as `check_model.py` does. Refuse
  any other combination with a clear message.
- `mobilenet_run.py`: `--monitor` default to fit v2. Measure one image first (see step 5), then set the
  default from the program's banner or from a BUILD `args` value per target, e.g. 120 s + the measured
  per-image time × 1.5 per image. Until then the user passes `--monitor`.
- The benchmark (`benchmark()`, JSON, `compare`) needs no change. The model name from the banner should go into
  the JSON (`kernels` already comes from the banner; add `model`) so that `compare` can warn when two runs
  used different models.
- Tests (`fpga/mobilenet_lib_test.py`): a 1001-class log fixture. Generate it from the real first board
  run, or hand-make one from `mobilenet_bench2.log` with 1001 scores and a `classes: 1001` line; say
  which in the test docstring. Old 1000-class logs must still decode exactly as before (the existing tests
  cover that).

### 4. Byte-exact reference on the host

Before the board, make the host produce the scores the board should print:
- `uv run check_model.py --ref models/<v2>.tflite -i <image>`. `--ref` uses the TFLite reference kernels,
  the same int8 arithmetic as TFLM.
- Compare **input crc32** first. `check_model.py` prints it; the board prints `input crc32`, and so do
  `bazel run //fpga:mobilenet_prep -- prep`. The host Pillow comes from uv, the board's from Bazel's
  pinned Pillow 12.1.0, so the bytes can differ. If they do, feed the same bytes to both: let `check_model.py`
  accept a prepared `.bin` (150,528 bytes, used as-is), like `mobilenet_lib.read_input`.
- Optionally let `check_model.py` save the raw int8 output (`--save out.npy`), which
  `mobilenet_run --reference` / `mobilenet_prep decode --reference` then compare byte for byte. That
  needs `read_reference` to accept 1001 scores (step 3).

### 5. Board runs (user)

```bash
# one image first: load ~6 min + inference (unknown, likely minutes)
bazelisk run //fpga:mobilenet_v2_run -- fpga/mobilenet_images/jpg/owl.jpg \
  --monitor 1800 --tag mnv2-rvvdw --json mnv2.json --log mnv2.log --layers
bazelisk run //fpga:mobilenet_v2_run_scalar -- fpga/mobilenet_images/jpg/owl.jpg \
  --monitor 3600 --tag mnv2-scalar --json mnv2_scalar.json
python3 fpga/mobilenet_prep.py compare mnv2_scalar.json mnv2.json
# then the whole set
bazelisk run //fpga:mobilenet_v2_run -- fpga/mobilenet_images/jpg --monitor <from the first run> --log mnv2_all.log
```

Check, in order:
1. `arena used bytes` is below the reservation, with no `AllocateTensors` failure.
2. `input crc32` matches the host's (or the `.bin`'s).
3. The scores match the host `--ref` scores byte for byte, and the top-1 table matches the host check above.
4. The RVV build and the scalar build give the **same output CRC** (the kernels must be exact).
5. Per-layer cycles/MAC on 1×1 convs vs v1's (the DDR-weights question).

### 6. Notes

- `notes2/fpga/vcu118_mobilenet.md`: the model table, a v2 section (commands, results, benchmark,
  arena, load time), and updated open items. Note there that the `0x24B801FE` CRC in the kernel plan is v1's.
- `fpga/mobilenet_images/README.md`: the "expected class" column can now be filled from measured v2 results.
- `notes2/fpga/vcu118_mobilenet_commands.md`: the v2 commands.
- This file: a short "Done" section with what was measured.

## Decisions

Made by the user on 2026-10-27:
- **Keep v1 0.25 next to v2**, selected at build time. The v1 runs and JSONs stay comparable, and v1
  loads in ~70 s for quick board checks.
- **Load time:** no CRC-skip (every run sends the full model), and 921600 baud doesn't work; stay at
  115200 and accept ~6 min per load.

Still open (ask, don't assume):
- **Arena reservation** after the first measurement.

## Key files

| File | What |
|---|---|
| `fpga/sw/mobilenet_vcu118.cc` | Board program: model, resolver, arena, classes, output |
| `fpga/BUILD`, `MODULE.bazel` | Model fetch, C array in `.ddr_data`, program and runner targets |
| `rules/utils.bzl` | `generate_cc_arrays(section = …)` |
| `toolchain/coralnpu_tcm.ld.tpl` | Memory map: `.ddr_data` at `0x80000000`, `EXTMEM` 4 MB, `.extbss` |
| `fpga/mobilenet_lib.py`, `fpga/mobilenet_run.py`, `fpga/mobilenet_prep.py` | Host: classes, labels, monitor, decode |
| `fpga/uart_loader_lib.py`, `fpga/loader_fakes.py` | Loader client and its test fake (unchanged for v2) |
| `sw/opt/litert-micro/conv.cc`, `depthwise_conv.cc` | Why the RVV conv is left out (scratch, fallback, copies) |
| `demos/model_check/` | Host check, byte-exact reference (`--ref`), model fetch |
| `notes2/kernels/conv1x1_rvv_plan.md` | The kernel that makes v2 fast |

## Done (2026-10-27)

- **Code:** one board program, model picked at build time (`-DMODEL_MOBILENET_V2`), v1 kept.
  - `MODULE.bazel`: `http_file` `mobilenet_v2_int8_model`, pinned commit and sha256.
  - `fpga/BUILD`: the C array in `.ddr_data` (`mobilenet_v2_1_0_224_int8_lib`), `mobilenet_v2_vcu118`
    and `mobilenet_v2_vcu118_scalar` with `enable_vmem = False`, and the `mobilenet_v2_run[_scalar]` runners
    (`--seconds-per-image=450`).
  - `fpga/sw/mobilenet_vcu118.cc`: the model block, a 6-op resolver, `model:` and `classes:` banner lines,
    the profiler raised to 128 events (v2 has 66 ops).
  - `fpga/mobilenet_lib.py`: classes from the log, label offset `len(labels) − classes`, `model` in the
    benchmark JSON, and `compare` warns about different models.
- **Not done, by decision:** CRC-skip (rejected) and 921600 baud (doesn't work). Every run sends the whole model.
- **Build gotcha:** a segment at `0x80000000` makes the flat `.bin` 2 GB. `srec_cat` fails on it, hence
  `enable_vmem = False`. The plain targets still write the 2 GB `.bin`, so build the `.elf` targets.
- **ELF:** ITCM 158 KB, DTCM 112 bytes, arena 3.5 MB NOLOAD, DDR segment 4,020,936 bytes at `0x80000000`.
- **First board run (RVV depthwise, parrot):** macaw 109 (≈ 93 %), input CRC `0xD47D6F74` = host,
  output CRC `0x2DD47C90`, arena used 2,939,820, **301 s per image**. Conv is 99.4 % of the time.
  1×1 convs run at ~33 cycles/MAC with weights in DDR vs v1's ~17 in ITCM. Details:
  `notes2/fpga/vcu118_mobilenet.md`, "MobileNet v2 board results". The log is the test fixture
  `fpga/testdata/mobilenet_v2_parrot.log`.
- **Arena:** 3.5 MB reserved, 2.8 MB used. Left as is: SRAM holds nothing else and the arena is NOLOAD.
- **Still to do:** scalar build (same output CRC), all images, `check_model.py --ref` and the pinned URL in
  `fetch_models.py` (step 4), the README's expected-class column.
