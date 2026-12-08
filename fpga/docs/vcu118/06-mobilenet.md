# MobileNet on the VCU118

How the MobileNet demo is built: the two models, where everything sits in memory, which kernels
use RVV, and what limits speed and accuracy.

- Commands: [Running](#running) below; full options in `02-running.md`, section 5.
- What one run does, step by step: [`06a-mobilenet-run.md`](06a-mobilenet-run.md).
- Results per image and benchmarks: [`06b-mobilenet-results.md`](06b-mobilenet-results.md).

## Files

| File | What |
|---|---|
| `fpga/sw/mobilenet_vcu118.cc` | Board program, both models (`-DMODEL_MOBILENET_V2` picks v2) |
| `fpga/mobilenet_run.py` | Host: prepares the images, loads program + images, decodes the results |
| `fpga/mobilenet_lib.py` | Host: input format, batch layout, log parsing, benchmarks |
| `fpga/mobilenet_prep.py` | Host, offline: `prep` (image → input), `decode` (log → top-5), `compare` (benchmarks) |
| `fpga/fetch_mobilenet_images.py` | Copies the sample images to `fpga/mobilenet_images/jpg/` |
| `fpga/mobilenet_images/README.md` | Sample images, expected classes and input CRCs |
| `fpga/testdata/mobilenet_*.log` | Board logs used by the host tests |
| `fpga/BUILD` | Targets below |

| Target | What |
|---|---|
| `//fpga:mobilenet_run`, `mobilenet_run_scalar` | v1, RVV or reference kernels |
| `//fpga:mobilenet_v2_run`, `mobilenet_v2_run_scalar` | v2, RVV or reference kernels |
| `//fpga:mobilenet_prep`, `fetch_mobilenet_images` | Host tools |
| `//fpga:mobilenet_lib_test`, `mobilenet_run_test`, `mobilenet_samples_test` | Host tests (no board) |

## Running

Inside FHS, with the loader bitstream on the board (`02-running.md`, steps 1–3).

```bash
# Once: sample images into fpga/mobilenet_images/jpg/
bazelisk run //fpga:fetch_mobilenet_images

# v1: one image, or a folder in one load
bazelisk run //fpga:mobilenet_run -- fpga/mobilenet_images/jpg/owl.jpg
bazelisk run //fpga:mobilenet_run -- fpga/mobilenet_images/jpg --log all.log

# v2: ~6 min to load the model, ~5 min per image
bazelisk run //fpga:mobilenet_v2_run -- fpga/mobilenet_images/jpg/parrot.jpg

# Reference kernels instead of RVV
bazelisk run //fpga:mobilenet_v2_run_scalar -- fpga/mobilenet_images/jpg/parrot.jpg

# Save and compare benchmarks
bazelisk run //fpga:mobilenet_run -- fpga/mobilenet_images/jpg/owl.jpg --tag rvv --json rvv.json
bazelisk run //fpga:mobilenet_run_scalar -- fpga/mobilenet_images/jpg/owl.jpg --tag scalar --json scalar.json
python3 fpga/mobilenet_prep.py compare rvv.json scalar.json

# Decode a saved log again
python3 fpga/mobilenet_prep.py decode all.log
```

- Each image's `check` column should read `ok`. A failed check prints a `WARNING` and the command
  exits with status 1.

## Models

| | v1 | v2 |
|---|---|---|
| Model | MobileNet v1 0.25 224, int8 | MobileNet v2 1.0 224, int8 (Arm ML-Zoo) |
| Source | `//demos/npu_image_classification` (repo) | `@mobilenet_v2_int8_model` (`http_file`) |
| Size | 597 KB | 4.02 MB |
| Stored in | ITCM (`.rodata`) | DDR (`.ddr_data` at `0x80000000`) |
| Classes | 1000 | 1001 (index 0 is "background") |

- **v1:**
  - **What:** the model already in the repo, compiled into the program.
  - **Why:** small enough for the 1 MB ITCM, and it's the model upstream's npusim demo uses.
- **v2:**
  - **What:** a published int8 model, placed in DDR with a linker section.
  - **Why:** v1's int8 conversion is poor (see Known issues); v2 is a properly quantized model. At
    4 MB it doesn't fit the TCMs.
  - The loader sends `.ddr_data` as an ELF segment like any other, so nothing special is needed on
    the host.

`fpga/BUILD`:
```python
generate_cc_arrays(
    name = "mobilenet_v2_1_0_224_int8_cc",
    src = "@mobilenet_v2_int8_model//file",
    out = "mobilenet_v2_1_0_224_int8.cc",
    section = "ddr_data",
)
```
- The v2 targets set `enable_vmem = False`: with data at `0x80000000` the flat `.bin` would be
  2 GB. Only the `.elf` is used.

## Memory layout

| What | Where | Size |
|---|---|---|
| Program code | ITCM | – |
| v1 model | ITCM | 597 KB |
| v2 model | DDR, `0x80000000` | 4.02 MB |
| Tensor arena | SRAM, `0x20000000` (`.extbss`) | v1: 2 MB reserved, 1.09 MB used; v2: 3.5 MB reserved, 2.80 MB used |
| Batch header | DDR, `0xBFFFFFF0` | 16 bytes |
| Images | DDR, from `0xC0000000` | 150,528 bytes each, up to 1024 |

- **Arena in SRAM:**
  - **What:** `.extbss` is `NOLOAD`, so the loader sends nothing for it, and nothing clears it.
  - **Why:** the arena doesn't fit the 1 MB DTCM, and TFLite Micro doesn't need it zeroed.
- **Images at `0xC0000000`:** 1 GB into DDR, which leaves `0x80000000`–`0xBFFFFFEF` for the
  program's own DDR sections.
- **Batch header:** magic `MNBT`, image count, image size, 0. Without it the program runs one image.
  The program clears the magic after reading it, because DDR keeps its contents across CPU_RESET.

`fpga/sw/mobilenet_vcu118.cc`:
```cpp
constexpr uint32_t kImageAddr = 0xC0000000u;
constexpr size_t kImageBytes = 224 * 224 * 3;
constexpr uint32_t kBatchHeaderAddr = kImageAddr - 16;
constexpr uint32_t kBatchMagic = 0x54424E4Du;  // "MNBT"
```

## Kernels

| Operator | v1 | v2 |
|---|---|---|
| DEPTHWISE_CONV_2D | RVV kernel | RVV kernel |
| CONV_2D | RVV kernel registered, but it falls back to the reference code | Reference |
| Everything else | Reference | Reference |

- **What:** only the depthwise convolutions are accelerated, in both models.
- **Why CONV_2D isn't:**
  - The RVV conv kernel (`sw/opt/litert-micro/conv.cc`) only speeds up 4×4 filters. MobileNet's
    convolutions are 3×3 and 1×1, so v1 takes the fallback, and CONV_2D costs the same cycles in
    the RVV and scalar builds.
  - v2 doesn't register it at all: its `Prepare` asks for an H × W × Cout int32 scratch buffer per
    conv, up to 4.8 MB here, more than the SRAM.
- **Correction:** older notes say v1 uses an "RVV-optimised Conv2D". It doesn't, in effect.
- **Scalar builds** (`-DSCALAR_ONLY`) use reference kernels throughout, to tell kernel problems from
  memory problems and to measure the RVV speed-up.

## Performance

| | v1 | v2 |
|---|---|---|
| Cycles per image | 859 M | 10.535 G |
| Time at 35 MHz | 24.55 s | 301 s |
| IPC | 0.515 | 0.289 |
| RVV over scalar, whole model | 1.48× | 1.22× |
| RVV over scalar, depthwise | 55.6× | 84.4× |
| Share of time in CONV_2D | 98.6 % | 99.4 % |

- **CONV_2D is the whole story.** With depthwise accelerated, the reference convolution is nearly
  all the time left.
- **v2 is slower per MAC than v1:** about 36 cycles per MAC in its 1×1 convs, against about 17–18
  for v1. The likely reason is that v2 reads its weights from DDR, while v1's are in ITCM.
- **Next speed-up:** an RVV kernel for 1×1 convs. 
- Copying an image from DDR to the input tensor takes 224 K cycles (0.67 bytes/cycle), negligible.

## Known issues

- **v1 accuracy is poor:**
  - Most top-1 results are wrong, and the scores are nearly flat, with ties at the top (see 06b).
  - It isn't the board: npusim gives the same result for `grace_hopper`, and the input CRCs match.
  - Cause: the int8 model was calibrated on `uniform(0, 1)` noise, but the Keras weights expect
    inputs in [−1, 1]. Fix: re-convert the model with real images. 
