# VCU118 — MobileNet Image Classification

Written 2026-10-09, host tools repackaged with Bazel the same day. How to classify an image with MobileNet v1 on the VCU118: what runs where,
the commands, the output, and the open items. The plan this came from is
`vcu118_image_test_plan.md`; the loader it relies on is `vcu118_uart_loader.md`.

Working rules as in `vcu118_uart_ila_debug.md`: the user runs Bazel, Vivado and the board.

## Status (2026-10-09)

| | |
|---|---|
| Board run | **Works** (user, 2026-10-09): all 12 images in one batch with the RVV build, every check `ok` (input CRCs, output CRCs, all images ran). grace_hopper matches the npusim result recorded in `demos/npu_image_classification/doc/overview.md` (academic gown, −103). With the repackaged Bazel tools the user ran some board tests on 2026-10-09 (which ones and their results not recorded here yet) |
| Accuracy | **Poor, and it's the model, not the board.** Top-1 is wrong for most images and the scores are nearly flat (top-1 around −103 to −125, i.e. ≤ 10 % probability). See "Board results" below |
| Bitstream | `fpga/bitstreams/vcu118_highmem_rom_2026-10-07_183310/` (ROM UART loader). No rebuild needed: everything below is software loaded over UART |
| Model | MobileNet v1 0.25 224 int8 (597 KB), compiled into the program (ITCM) |
| Arena | `arena_used_bytes()` = **1139692** (1.09 MB), in SRAM (`.extbss`); the program reserves 2 MB |
| ELF | ITCM segment `0xc2070` = 795 KB, DTCM 112 bytes, SRAM 0 bytes to send (arena is NOLOAD) |
| Inference time | **24.55 s per image** measured on the board (≈ 860 M cycles at 35 MHz), about 1.9× npusim's ~446 M cycles. See "Board results" |
| Host tools | Bazel targets (`//fpga:mobilenet_run`, `:mobilenet_prep`, `:fetch_mobilenet_images`), hermetic Python 3.11.6 with pinned Pillow 12.1.0 / numpy 2.3.4; `py_test`s for decode, batch layout, the runner and the sample inputs. How it was done: `vcu118_mobilenet_packaging_plan.md` |
| Time per run | ~70 s to load the ELF once, then per image ~14 s to load at 115200 baud (estimated) and 24.5 s of inference (measured). All 12 images: about 70 s + 12 × 39 s ≈ 9 min |
| MobileNet v2 (2026-10-27) | **Works**: `//fpga:mobilenet_v2_run` (model in DDR), parrot → macaw (109). 301 s per image, ~6 min to load. See "MobileNet v2 board results" |

## The flow

```
 host (synthesia)                                      board (VCU118, core at 35 MHz)
 ─────────────────                                     ───────────────────────────────
 bazel run //fpga:mobilenet_run -- image1.jpg … imageN.jpg (any size/format, or a directory)
   │  Bazel builds mobilenet_vcu118.elf first
   │  preprocess (mobilenet_lib)   resize 224×224 bilinear,
   ▼                               uint8 − 128 → int8 HWC
 N × 150528 bytes, in memory
   │  batch = 16-byte header + images back to back
   │  uart_loader_lib.Loader ── UART1 /dev/ttyUSB2, 115200 ──▶ ROM loader
   │    ELF PT_LOAD segments                                 → ITCM (code + model, by DMA)
   │                                                         → DTCM (.data)
   │    batch @ 0xBFFFFFF0                                   → DDR (after calibration)
   │    each region: read-back CRC by the core
   │    GO 0x0 ─────────────────────────────────────────▶ mobilenet_vcu118.elf
   │                                                         wait for DDR calibration
   │                                                         read header (count), clear magic
   │                                                         AllocateTensors once (arena in SRAM)
   │                                                         for each image:
   │                                                           copy DDR → input tensor
   │                                                           Invoke (RVV conv kernels)
   │  ◀──────────────── console text ──────────────────────    scores, top-5
   │                                                         MOBILENET DONE, core halts
   ▼
 decode (mobilenet_lib), on the console read from the same port
   per image: top-5 with labels and checks; summary table
```

`mobilenet_run` does all three host steps (preprocess, load, decode) in one process; there is no
separate loader process and no temporary files.

## Files

| File | What |
|---|---|
| `fpga/sw/mobilenet_vcu118.cc` | Board program, based on `demos/npu_image_classification/classify_npu.cc` |
| `fpga/BUILD` | `//fpga:mobilenet_vcu118` (RVV kernels) and `//fpga:mobilenet_vcu118_scalar` (`-DSCALAR_ONLY`, TFLM reference kernels); both 1 MB ITCM / 1 MB DTCM |
| `fpga/mobilenet_run.py` | `//fpga:mobilenet_run` and `:mobilenet_run_scalar`: preprocess, load, run, decode. Bundles its ELF and the labels |
| `fpga/mobilenet_prep.py` | `//fpga:mobilenet_prep`: `prep` (image → `.bin`) and `decode` (log → results). `decode` also runs with a plain `python3` |
| `fpga/mobilenet_lib.py` | Shared: constants, `preprocess_image()`, batch building, log parsing, `decode()`. Imports Pillow/numpy only inside `preprocess_image()` |
| `fpga/uart_loader_lib.py`, `fpga/uart_loader.py` | The generic loader client (library + command line), see `vcu118_uart_loader.md` |
| `fpga/fetch_mobilenet_images.py` | `//fpga:fetch_mobilenet_images`: copies the sample images into the checkout |
| `fpga/mobilenet_images/README.md` | The sample images: sources, expected classes, input CRC32s. The images themselves aren't in git |
| `fpga/*_test.py`, `fpga/loader_fakes.py`, `fpga/testdata/` | Tests (see "Tests") |
| `demos/npu_image_classification/models/imagenet_labels.txt` | Labels (1001 lines, line 0 is `background`) |

## Running it

Once per session: program the FPGA (`fpga/program_vcu118.tcl`) and close any `screen` on
the board's UART (only one program can hold it). That's CP2105 interface 1:
`/dev/serial/by-id/*CP2105*-if01-port0`, currently `/dev/ttyUSB2` (it was `ttyUSB4` until 2026-10-13; the number changes when the
USB devices are re-created, the by-id name doesn't).

All commands run inside the FHS shell; `bazel run` rebuilds the ELF if needed.

```bash
# Once: get the sample images into fpga/mobilenet_images/jpg/ (git ignores them)
bazelisk run //fpga:fetch_mobilenet_images

# Run: images in any format Pillow reads, prepared .bin files, or directories of them.
# Everything given is classified in one load. Paths are relative to where you run bazel.
bazelisk run //fpga:mobilenet_run -- fpga/mobilenet_images/jpg/parrot.jpg
bazelisk run //fpga:mobilenet_run -- fpga/mobilenet_images/jpg --log all.log   # the whole folder
bazelisk run //fpga:mobilenet_run -- ~/a.jpg ~/b.png photo.bin
bazelisk run //fpga:mobilenet_run_scalar -- fpga/mobilenet_images/jpg/owl.jpg  # reference kernels
```

The run prints which program it loads and when it was built, e.g.
`program: mobilenet_vcu118.elf, built 2026-10-09 14:41:24 (12 min ago)`.

Press **CPU_RESET** between runs: the program halts the core when it finishes, and the reset brings
the ROM loader back.

`mobilenet_run` options:

| Option | Default | What |
|---|---|---|
| `--elf` | the ELF the target bundles | another program to load, e.g. an archived build |
| `--port` | the CP2105 `-if01-port0` by-id link, else `/dev/ttyUSB2` | UART1 of the board. If the port can't be opened, the error lists the serial ports found |
| `--monitor` | 120 + 30 per image | seconds to wait for `MOBILENET DONE` after GO |
| `--log` | none | also save the console output |
| `--reference` | none | compare all 1000 scores (see Checking results); one image only |
| `--json` | none | save the benchmark (see Benchmarking) for `mobilenet_prep.py compare` |
| `--tag` | the ELF's name | name of the run in the JSON and in `compare`, e.g. the core version or bitstream |
| `--layers` | off | also print the cycles of every layer, not only per operator type |

A directory expands to its `.bin` files if it has any, otherwise to all its files (except
dotfiles and `README.md`), sorted by name. The batch header gets however many there are, up to
1024 per run (the board's limit, ~147 MB of DDR).

The steps can also run separately, for one image:

```bash
bazelisk run //fpga:mobilenet_prep -- prep photo.jpg -o photo.bin
bazelisk run //fpga:uart_loader -- --elf <mobilenet_vcu118.elf> \
  --data photo.bin@0xC0000000 --expect "MOBILENET DONE" --monitor 300 | tee run.log
python3.11 fpga/mobilenet_prep.py decode run.log [--reference ref.npy]   # no Bazel needed
```

Without a batch header the program runs one image from `0xC0000000`, so a plain `--data` still
works. For several images by hand, build the header yourself (see Batch layout) or use
`mobilenet_run`.

### Batch layout

| DDR address | Contents |
|---|---|
| `0x80000000`–`0xBFFFFFEF` | free for the program's own DDR sections (`.ddr_data`, `.ddr_bss` start at `0x80000000`) |
| `0xBFFFFFF0` | header, 4 × u32 little-endian: magic `0x54424E4D` ("MNBT"), count, image size (150528), 0 |
| `0xC0000000 + i × 150528` | image `i`, for `i` in 0 … count − 1 (1024 images reach `0xC9300000`) |

`mobilenet_run` sends header and images as one region, so the loader checks the whole batch with
one read-back CRC. The program clears the magic after reading it: DDR keeps its contents across
CPU_RESET, and a stale header from an earlier batch would otherwise make a later single-image
load run the old count. Images are kept at the same addresses as the single-image case, so image 0
is always at `0xC0000000`.

**Address history.** Until 2026-10-09 the images started at `0x80100000` (header `0x800FFFF0`),
which left only 1 MB of DDR below them for the program. They moved to `0xC0000000` on 2026-10-09 to
free 1 GB for program code or data in DDR. The address is a contract between `IMAGE_ADDR` in
`fpga/mobilenet_lib.py` and `kImageAddr` in `fpga/sw/mobilenet_vcu118.cc`: change both together.
The ROM loader isn't involved; it accepts any address in `0x80000000`–`0xFFFFFFFF`. Before the
move, test T1 checked that the upper DDR is reachable on the current bitstream: 256 KB of random
data at `0xA0000000`, `0xC0000000` and `0xFFFC0000`, all with read-back CRC ok (user,
2026-10-09). After the move, the 12-image batch gave the same results as the run in "Board
results" (user, 2026-10-09).

### Preprocessing and Pillow

Preprocessing runs only under Bazel, with its hermetic Python 3.11.6 and the Pillow 12.1.0 /
numpy 2.3.4 wheels from the lock file. That pins the JPEG decoder and the resize, which are what
decide the input bytes; the Python version doesn't. `//fpga:mobilenet_samples_test` checks the
samples' input CRC32s, so an upgrade that changes them fails there. (Until 2026-10-09 a Nix Python
from the unpinned registry did this; Pillow 12.1.0 gives byte-identical inputs for all images
made that way.)

What doesn't need Pillow uses only the standard library and also runs with a plain `python3`
(tested with `/usr/bin/python3.11` and `python3.12`): `uart_loader.py` and `mobilenet_prep.py decode`.
Host Python 3.6 support was dropped.

### Input images

- **Any size, aspect ratio and format** Pillow reads (JPEG, PNG, BMP, ...), color or grayscale.
  The image is converted to RGB and resized to 224×224 on the host. Only the model's input is
  fixed: 224×224×3 int8, 150528 bytes.
- The resize **stretches** instead of cropping, like the host reference and npusim, so results
  stay comparable. Very wide or tall images get distorted; one centred subject works best.
- The model only knows the 1000 ImageNet classes, and 0.25 is the smallest MobileNet v1, so the
  top-1 is often wrong even on clean photos. There is no sunflower class, for example ("daisy" is
  the closest).
- **Sample images:** `bazel run //fpga:fetch_mobilenet_images` puts 7 JPEGs in
  `fpga/mobilenet_images/jpg/` (4 TensorFlow example images, 3 from Google Coral `test_data`,
  downloaded by Bazel and checked by sha256). Any other image can go in the same folder. To make
  one a permanent sample: add an `http_file` to `MODULE.bazel`, its name to
  `:mobilenet_sample_images` in `fpga/BUILD`, and a row to the README. `mobilenet_samples_test`
  then insists on the row's CRC32.

## What the board prints

```
MOBILENET VCU118 (RVV kernels)          or "(scalar reference kernels)"
main clk MHz: 35
waiting for DDR calibration ... done
arena used bytes: 1139692
allocate cycles: N                      mcycle around AllocateTensors()
vlenb: 16                               RVV build only
images: N                               1 without a batch header
IMAGE 0 OF N                            ┐
input crc32: 0x........                 │ CRC32 (zlib) of the input tensor after the copy
copy cycles: N                          │ the DDR → input tensor copy (150528 bytes)
invoking ...                            │
invoke cycles: N                        │ 64-bit mcycle around Invoke()
invoke ms: N                            │
invoke instret: N                       │ 64-bit minstret around Invoke()
LAYER <i> <OP> <cycles> <instret>       │ one per operator, from a TFLM profiler (not in --config=opt builds)
top5 (index score; label is labels[index + 1]):
  TOP <index> <int8 score>              │ ×5, highest first, ties to the lower index
OUT 0000 <64 hex digits>                │ all 1000 int8 scores, 32 per line
...                                     │
output crc32: 0x........                ┘ repeated for each image
total invoke cycles: N
total invoke ms: N
MOBILENET DONE
```

On an error it prints `MOBILENET FAIL: <reason>` and then `MOBILENET DONE`, so the host stops
waiting at once. Reasons: `DDR calibration timeout` (5 s), `bad image count`, `bad image size` (batch header),
`RegisterOps`, `AllocateTensors`,
`unexpected input tensor`, `Invoke`, `unexpected output tensor`, `trap`. A trap first prints
`*** TRAP *** mcause … mepc … mtval …` (the program replaces the crt's weak
`coralnpu_exception_handler`).

`decode` splits the log at the `IMAGE` lines, prints each image's labelled top-5, and with more
than one image a summary table (top-1, score, ms, check). It checks:
- each `output crc32` against the parsed `OUT` lines (catches a garbled console);
- in `mobilenet_run`, each board `input crc32` against the image that was sent;
- that every image ran (`INCOMPLETE` / `NOT RUN` rows) and that the log reaches `MOBILENET DONE`.

Any failed check prints a `WARNING` and makes the command exit with status 1. `decode` also reads
logs from before batches (no `IMAGE` lines).

## Benchmarking

Added 2026-10-27 so the MobileNet run can compare core versions (RVV vs scalar kernels, a new
bitstream, another clock). Not run on the board yet; the figures below are what to look at, not
results.

Every run's decoded output ends with a benchmark block (from `mobilenet_lib.benchmark()`):

| Figure | From | Meaning |
|---|---|---|
| cycles/inference | `invoke cycles` (mean, min, max over the images) | **The main number.** Doesn't depend on the clock, so it compares core designs directly |
| ms/inference, inferences/s | cycles and `main clk MHz`, as floats on the host | At the clock the run used (35 MHz now). Compares whole systems, clock included |
| instret/inference, IPC | `invoke instret` | Instructions retired. The same program on two cores retires the same instructions, so a change in cycles shows up as a change in IPC. Different kernels (RVV vs scalar) change instret too |
| input copy | `copy cycles` | Cycles to copy one image from DDR into the arena (SRAM): a rough DDR read bandwidth in bytes/cycle |
| AllocateTensors | `allocate cycles` | One-off setup, not part of the inference |
| per operator type | `LAYER` lines | Cycles, % of the inference and IPC summed per op (CONV_2D, DEPTHWISE_CONV_2D, …). `--layers` prints every layer |
| profiler overhead | invoke cycles − sum of the layers | The profiler's own CSR reads plus the interpreter's work between ops. Should be a few thousand cycles |

Notes:
- The counters are `mcycle` and `minstret` (64-bit), the only ones the core has (`Csr.scala`; no
  `mhpmcounter`s). Stall or cache-miss counts would need RTL changes.
- The per-layer figures come from a `tflite::MicroProfilerInterface` passed to the interpreter.
  TFLM only calls it in builds without `TF_LITE_STRIP_ERROR_STRINGS`, so a `--config=opt` build
  prints no `LAYER` lines and the breakdown is left out.
- Everything is printed after the measured region, so UART time never counts.
- Run to run, the invoke cycles of one image barely change (bird and cat differ by 0.002 % in
  "Board results"), so **one image is enough** for a benchmark. Use the same image when comparing.
- Logs from before this change still decode: the block then shows cycles, ms and inferences/s only.

Comparing core versions:

```bash
# one run per core version / program, each with a tag
bazelisk run //fpga:mobilenet_run -- fpga/mobilenet_images/jpg/owl.jpg \
  --tag rvv-2026-10-07 --json rvv.json --log rvv.log
bazelisk run //fpga:mobilenet_run_scalar -- fpga/mobilenet_images/jpg/owl.jpg \
  --tag scalar --json scalar.json
# side by side; the first file is the baseline
python3 fpga/mobilenet_prep.py compare rvv.json scalar.json
# a saved log can be turned into a JSON later
python3 fpga/mobilenet_prep.py decode rvv.log --tag rvv --json rvv.json --layers
```

`compare` prints each run's figures, then the speed-up against the first one (cycles, wall clock
and each op type; > 1 is faster). It notes when the runs used different images or different ELFs
(sha256). A different ELF is expected for RVV vs scalar but not when only the bitstream changed.
The JSON keeps the tag, the date, the ELF's name, build time and sha256, the images and their
input CRCs, and the benchmark. The bitstream isn't readable from the board, so put it in `--tag`.

## Program details

- **Memory:** the model and code are in ITCM (`.rodata`); `.data` is in DTCM; the 2 MB arena is in
  `.extbss` at `0x20000000` (SRAM, NOLOAD, not cleared, TFLM doesn't need it zeroed); the image is
  read from DDR `0xC0000000` onwards (batch header just below). Nothing goes in the top 64 KB of DTCM (`0x001F0000`+), which is the
  loader's RAM while loading; the stack grows down from there after GO, which is fine because the
  loader is done.
- **DDR:** the program polls `gpio_read() & 1` (calibration done) before touching DDR, since an
  early access hangs the crossbar. The loader refuses DDR writes until then as well.
- **Console:** `printf` doesn't reach the board UART, so output uses `uart_puts`/`uart_puthex*` from
  `fpga/sw/uart.h`. TFLM's own error messages (`MicroPrintf`) are lost; the `FAIL` reasons above
  say which step failed.
- **Kernels:** RVV-optimised Conv2D and DepthwiseConv2D from `sw/opt/litert-micro`; the other ops
  (reshape, softmax, strided slice, pad, mean, shape, pack) are TFLM reference kernels. The scalar
  build uses reference kernels for everything.

## Board results (2026-10-09)

RVV build, all 12 images in one batch (user's run, before the repackaging). Every row's check was
`ok`. The current sample set is the 7 JPEG sources (grace_hopper, labrador, red_sunflower,
cat_on_snow, parrot, hot_dog, owl); their inputs are unchanged, so their rows still apply. The other
5 came from BMP files converted to JPEG and are no longer fetched.

| # | Image | Board top-1 | Score | Invoke ms |
|---|---|---|---|---|
| 0 | bird | brambling | −124 | 24553 |
| 1 | cat | wallaby | −116 | 24554 |
| 2 | cat_on_snow | wallaby | −122 | 24553 |
| 3 | dragonfly | fly | −104 | 24553 |
| 4 | grace_hopper | academic gown | −103 | 24554 |
| 5 | hot_dog | tench | −116 | 24553 |
| 6 | labrador | Chihuahua | −125 | 24553 |
| 7 | owl | hen | −121 | 24553 |
| 8 | parrot | cock | −115 | 24554 |
| 9 | potato_chips | apron | −123 | 24554 |
| 10 | red_sunflower | hummingbird | −118 | 24554 |
| 11 | sunflower | goldfish | −122 | 24554 |

**The board computes the same as npusim.** For grace_hopper, `demos/npu_image_classification/doc/overview.md`
records npusim's top-5 as academic gown, bow tie, mortarboard, military uniform, suit, all at −103;
the board gives academic gown at −103. The input CRCs match and the errors are "close but wrong"
(bird → brambling, owl → hen, dragonfly → fly) rather than random, which isn't what DDR
corruption or a broken kernel would look like. Still to do: a byte-exact `--reference` check
against npusim for one image, and the scalar build for one image.

**Reading the scores:** the output is softmax, int8 with scale 1/256 and zero point −128, so
probability ≈ (score + 128) / 256. −103 is about 10 %; −125 about 1 %. With five classes tied at
−103 for grace_hopper, the distribution is nearly flat. A healthy model gives a clear winner.

**Why the model is weak** (from `demos/npu_image_classification/doc/model-preparation.md`, which
documents how the int8 model was made from the Keras weights):
1. **Wrong input range, likely the main cause.** Keras MobileNet weights expect pixels scaled to
   **[−1, 1]** (`tf.keras.applications.mobilenet.preprocess_input`, i.e. `x / 127.5 − 1`). The
   conversion calibrated with `np.random.uniform(0, 1)`, so the model's input quantization came
   out as scale 1/255, zero point −128. Our `pixel − 128` therefore means **[0, 1]** to the network:
   every image arrives with the wrong brightness and contrast. Preprocessing can't fix this, since
   [−1, 1] can't be expressed with that input scale.
2. **Calibration on random noise.** The int8 activation ranges were fitted to noise, not to real
   images, which costs more accuracy.

The host reference `demos/image_classification/classify.py` uses the original uint8 model
(`mobilenet_v1_0.25_224_quant.tflite`), which doesn't have this problem. So it isn't a fair check
of this int8 model.

**Fix (later, not started):** re-convert with a representative dataset in the right range: real
photos through `preprocess_input` (best), or at least `np.random.uniform(-1, 1)`. Check the new
model's input quantization is about scale 2/255 (0.00784), zero point 0 or −1, so `pixel − 128`
maps to [−1, 1]. Then replace `demos/npu_image_classification/models/mobilenet_v1_0.25_224_int8.tflite`
and rebuild the ELF. Nothing on the board side changes; npusim results and the overview doc change
with it. Even then, 0.25 is the smallest MobileNet v1 (about 40–50 % ImageNet top-1 for the float
model), so expect misses.

**Why inference is ~1.9× slower than npusim (not investigated):** 24.55 s ≈ 860 M cycles at 35 MHz,
against npusim's ~446 M. npusim probably doesn't model memory latency. On the board the 1.1 MB arena,
which holds all activations, is in SRAM behind the crossbar, not in a TCM. Ideas for later: profile
with `mcycle` per layer, keep small activations in DTCM, or check how much of the time is conv kernels
falling back to reference code ("Fallback kernel" in `model-preparation.md`).

## MobileNet v2 board results (2026-10-27)

First run of MobileNet v2 1.0 224 int8 (Arm ML-Zoo, 4.02 MB, in DDR). Plan and design:
`notes2/model_porting/mobilenet_v2_vcu118.md`. Same bitstream; the RVV build (`//fpga:mobilenet_v2_run`:
RVV depthwise, reference conv), one image, user's run. Log: `fpga/testdata/mobilenet_v2_parrot.log`.

| | |
|---|---|
| Result | parrot → **macaw, score 109** (≈ 93 %); then lorikeet and bee eater at −127. Host check (XNNPACK) said macaw 91 % |
| Input CRC | `0xD47D6F74`, board = host (Bazel's pinned Pillow) |
| Output CRC | `0x2DD47C90` (RVV depthwise build) |
| Arena | `arena used bytes` = **2,939,820** (2.80 MB) of 3.5 MB reserved; the estimate was ~2.8 MB |
| Inference | **301.0 s** per image = 10.54 G cycles at 35 MHz; 3.04 G instructions, IPC 0.29 |
| AllocateTensors | 33.2 M cycles (~1 s) |
| Load | ~6 min (4.02 MB model + 158 KB code at 11.1 KB/s), every run |
| DDR read rate | `copy cycles` = 223,971 for 150,528 bytes: **0.672 bytes/cycle ≈ 23.5 MB/s** (RVV `Memcpy`, DDR → SRAM) |

**Where the time goes:**

| Op | n | Cycles | % | MACs | Cycles/MAC |
|---|---|---|---|---|---|
| CONV_2D 1×1 | 34 | 9.76 G | 92.6 | 267.9 M | **36.4** |
| CONV_2D 3×3 (layer 0) | 1 | 672 M | 6.4 | 10.8 M | 62.0 |
| CONV_2D classifier 1280 → 1001 | 1 | 41.5 M | 0.4 | 1.28 M | 32.4 |
| DEPTHWISE_CONV_2D (RVV) | 17 | 27.9 M | 0.26 | 20.7 M | **1.35** |
| ADD, AVERAGE_POOL_2D, SOFTMAX, RESHAPE | 13 | 38.4 M | 0.4 | | |

MACs are from the standard v2 architecture; they line up one-to-one with the `LAYER` lines.

**Weights in DDR cost ~15 cycles per MAC.** The reference conv reads one weight byte per MAC. With
large Cin (where per-pixel overhead stops mattering) v2's 1×1 layers settle at **32.5–33 cycles/MAC**,
v1's at **17–18** with weights in ITCM (`notes2/kernels/conv1x1_rvv_plan.md`). The classifiers agree:
v1 18, v2 32.4. Small Cin adds per-pixel overhead in both (v2 16 → 96 at 112×112: 50 cycles/MAC).
So DDR weights make the reference conv **~1.9× slower** than v1's path; the rest of the 35× over v1
is v2's 7× more MACs and the conv being 99.4 % of the time.

What this means for speed-ups:
- The **1×1 RVV conv** (`notes2/kernels/conv1x1_rvv_plan.md`) is the whole game: depthwise is already
  1.35 cycles/MAC and 0.26 % of the time.
- That kernel should copy each layer's filter out of DDR into DTCM or SRAM once per layer (its Prepare
  repack can do it). The weights are reused for every output pixel, so the copy is cheap, and the
  per-MAC DDR penalty goes away. Every v2 filter but the classifier (1.28 MB) fits in the 1 MB DTCM heap;
  the largest others are 320 × 1280 (410 KB) and 960 × 320 (307 KB).
- Not yet run: the scalar build (output CRC must match `0x2DD47C90`) and the full image set.

## Tests

```bash
bazelisk test //fpga:uart_loader_lib_test //fpga:mobilenet_lib_test \
  //fpga:mobilenet_run_test //fpga:mobilenet_samples_test
```

| Target | Checks |
|---|---|
| `:uart_loader_lib_test` | Memory regions, ELF parsing, `load()` order, console capture (`expect` split across reads, nothing dropped), paths under `bazel run`, the `program:` line |
| `:mobilenet_lib_test` | `decode` on a 2-image board log and on broken copies of it (cut off, image not run, wrong input CRC, garbled scores, `MOBILENET FAIL`), an old single-image log; batch layout; directory expansion; benchmark figures (with and without the new lines, no `LAYER` lines), the JSON and `compare` |
| `:mobilenet_run_test` | The runner against a recording fake loader: ELF segments, then the batch at `0xBFFFFFF0`, then GO; no `MOBILENET DONE`; loader errors; a bad address is refused before anything is sent; `--json` |
| `:mobilenet_samples_test` | The 7 samples' input CRC32s (pinned Pillow) against the README. Needs the downloads (network or Bazel's cache) |

The logs in `fpga/testdata/` are cut from the 2026-10-09 board runs, except `mobilenet_bench2.log`:
that is `mobilenet_batch2.log` with the benchmark lines added by hand (layer figures made up). Replace it
with a real log once the new program has run on the board. None of the tests needs the
board, the RISC-V build or a serial port.

## Checking results

- **Image arrived intact:** board `input crc32` = the CRC32 column in
  `fpga/mobilenet_images/README.md` (or what `mobilenet_run` / `prep` printed). Note that the loader has already
  checked the DDR region with a read-back CRC before GO.
- **Exact scores:** the board should match npusim byte for byte (same kernels, same int8 input).
  Make a reference with
  `bazelisk run //demos/npu_image_classification:run_on_npusim -- --image $PWD/<image.jpg> --output $PWD/ref.npy`
  and pass `--reference ref.npy`. `run_on_npusim.py` preprocesses with its own Pillow, so check its
  input matches the `.bin` first. `demos/image_classification/classify.py` (tflite-runtime, writes
  `last_output.npy`) is the host CPU reference; its scores may differ slightly but the top-5 should
  agree.
- **If the scores look wrong:**
  1. Run the scalar build on the same image. If it matches the reference and the RVV build doesn't,
     the problem is in the RVV kernels or the vector unit.
  2. If both are wrong, suspect memory: the DDR side doesn't meet timing (group B in
     `vcu118_timing_fixes.md`). Rerun the 256 KB DDR CRC test from `vcu118_uart_loader.md`.

## Open items

- **Accuracy:** re-convert the int8 model with correct calibration (see "Board results"). Plan:
  `vcu118_mobilenet_accuracy_plan.md`. Then
  update the "expected class" column in `fpga/mobilenet_images/README.md` with measured results.
- **Speed:** find where the extra ~410 M cycles over npusim go (see "Board results"). The per-layer
  benchmark (see Benchmarking) is the first step.
- **First benchmark run:** run the new program on the board (RVV and scalar, one image), record the
  breakdown here and replace the hand-made `fpga/testdata/mobilenet_bench2.log` with the real log.
- **Exact-match check:** one image against npusim with `--reference`, and one image with the scalar
  build. Not done yet.
- **MobileNet v2:** scalar build run (output CRC must equal the RVV build's `0x2DD47C90` for parrot),
  the full image set, and the host `--ref` reference (`demos/model_check`). The output CRC `0x24B801FE` in
  `notes2/kernels/conv1x1_rvv_plan.md` is v1's, not v2's.
- **Faster batches:** each image still costs ~14 s of UART time for 24.5 s of inference. Loading
  `.jpg` files and decoding on the core would cut the transfer ~10× but needs a JPEG decoder on the
  board; not planned.
- **SRAM size (timing group B).** With the arena at 1.09 MB, a 2 MB SRAM would still leave ~0.9 MB
  of margin. The places that must change together are listed in `vcu118_image_test_plan.md`,
  Step 3.1. Not decided yet.
- **Arena reservation:** the program reserves 2 MB; ~1.25 MB would be enough. Not changed yet.
- **Faster loading:** not by baud rate. `--baud 921600` was tried on the board on 2026-10-27 and
  doesn't work, so the UART is limited to 115200 (~11.1 KB/s). Load time can only shrink by
  sending less. Skipping DDR segments already loaded was rejected (2026-10-27).
