# VCU118 — MobileNet Image Classification

Written 2026-10-09. How to classify an image with MobileNet v1 on the VCU118: what runs where,
the commands, the output, and the open items. The plan this came from is
`vcu118_image_test_plan.md`; the loader it relies on is `vcu118_uart_loader.md`.

Working rules as in `vcu118_uart_ila_debug.md`: the user runs Bazel, Vivado and the board.

## Status (2026-10-09)

| | |
|---|---|
| Board run | **Works** (user, 2026-10-09): all 12 images in one batch with the RVV build, every check `ok` (input CRCs, output CRCs, all images ran). grace_hopper matches the npusim result recorded in `demos/npu_image_classification/doc/overview.md` (academic gown, −103) |
| Accuracy | **Poor, and it's the model, not the board.** Top-1 is wrong for most images and the scores are nearly flat (top-1 around −103 to −125, i.e. ≤ 10 % probability). See "Board results" below |
| Bitstream | `fpga/bitstreams/vcu118_highmem_rom_2026-10-07_183310/` (ROM UART loader). No rebuild needed: everything below is software loaded over UART |
| Model | MobileNet v1 0.25 224 int8 (597 KB), compiled into the program (ITCM) |
| Arena | `arena_used_bytes()` = **1139692** (1.09 MB), in SRAM (`.extbss`); the program reserves 2 MB |
| ELF | ITCM segment `0xc2070` = 795 KB, DTCM 112 bytes, SRAM 0 bytes to send (arena is NOLOAD) |
| Inference time | **24.55 s per image** measured on the board (≈ 860 M cycles at 35 MHz), about 1.9× npusim's ~446 M cycles. See "Board results" |
| Time per run | ~70 s to load the ELF once, then per image ~14 s to load at 115200 baud (estimated) and 24.5 s of inference (measured). All 12 images: about 70 s + 12 × 39 s ≈ 9 min |

## The flow

```
 host (synthesia)                                      board (VCU118, core at 35 MHz)
 ─────────────────                                     ───────────────────────────────
 image1.jpg … imageN.jpg (any size/format)
   │  mobilenet_prep.py prep   resize 224×224 bilinear,
   ▼                           uint8 − 128 → int8 HWC
 N × .bin (150528 bytes each)
   │  run: batch.bin = 16-byte header + images back to back
   │  uart_loader.py ──── UART1 /dev/ttyUSB4, 115200 ────▶ ROM loader
   │    ELF PT_LOAD segments                                 → ITCM (code + model, by DMA)
   │                                                         → DTCM (.data)
   │    --data batch.bin@0xBFFFFFF0                          → DDR (after calibration)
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
 mobilenet_prep.py decode
   per image: top-5 with labels and checks; summary table
```

`mobilenet_prep.py run` does all three host steps (prep, load, decode) in one command.

## Files

| File | What |
|---|---|
| `fpga/sw/mobilenet_vcu118.cc` | Board program, based on `demos/npu_image_classification/classify_npu.cc` |
| `fpga/BUILD` | `//fpga:mobilenet_vcu118` (RVV kernels) and `//fpga:mobilenet_vcu118_scalar` (`-DSCALAR_ONLY`, TFLM reference kernels); both 1 MB ITCM / 1 MB DTCM |
| `fpga/mobilenet_prep.py` | Host side: `prep`, `decode`, `run`. `decode`/`run` are stdlib-only (host Python 3.6); `prep` needs Pillow + numpy |
| `fpga/uart_loader.py` | The generic loader client; shows a progress bar per region |
| `fpga/mobilenet_images/` | 12 test images: `jpg/` viewable, `bin/` ready-made board input, `README.md` with sources, expected classes and CRC32s |
| `demos/image_classification/models/imagenet_labels.txt` | Labels (1001 lines, line 0 is `background`) |

## Running it

Once per session: program the FPGA (`fpga/program_vcu118.tcl`) and close any `screen` on
`/dev/ttyUSB4` (only one program can hold it).

```bash
# Build (inside the FHS shell)
bazelisk build //fpga:mobilenet_vcu118 //fpga:mobilenet_vcu118_scalar

# Run: images in any format Pillow reads, prepared .bin files, or directories of them.
# Everything given is classified in one load.
python3 fpga/mobilenet_prep.py run fpga/mobilenet_images/bin/parrot.bin
python3 fpga/mobilenet_prep.py run fpga/mobilenet_images/bin --log all.log    # all 12
python3 fpga/mobilenet_prep.py run ~/a.jpg ~/b.png fpga/mobilenet_images/bin/owl.bin
python3 fpga/mobilenet_prep.py run fpga/mobilenet_images/bin/owl.bin --scalar
```

Press **CPU_RESET** between runs: the program halts the core when it finishes, and the reset brings
the ROM loader back.

`run` options:

| Option | Default | What |
|---|---|---|
| `--elf` | newest `bazel-out/*/bin/fpga/mobilenet_vcu118.elf` | program to load |
| `--scalar` | off | use `mobilenet_vcu118_scalar.elf` instead |
| `--port` | `/dev/ttyUSB4` | UART1 of the board |
| `--monitor` | 120 + 30 per image | seconds to wait for `MOBILENET DONE` after GO |
| `--log` | none | also save the console output |
| `--reference` | none | compare all 1000 scores (see Checking results); one image only |

A directory expands to its `.bin` files if it has any, otherwise to all its files, sorted by name.
Up to 1024 images per run (the board's limit, ~147 MB of DDR).

The steps can also run separately, for one image:

```bash
python3 fpga/mobilenet_prep.py prep photo.jpg -o photo.bin         # needs Pillow + numpy
python3 fpga/uart_loader.py --elf <mobilenet_vcu118.elf> \
  --data photo.bin@0xC0000000 --expect "MOBILENET DONE" --monitor 300 | tee run.log
python3 fpga/mobilenet_prep.py decode run.log [--reference ref.npy]
```

Without a batch header the program runs one image from `0xC0000000`, so a plain `--data` still
works. For several images by hand, build the header yourself (see Batch layout) or use `run`.

### Batch layout

| DDR address | Contents |
|---|---|
| `0x80000000`–`0xBFFFFFEF` | free for the program's own DDR sections (`.ddr_data`, `.ddr_bss` start at `0x80000000`) |
| `0xBFFFFFF0` | header, 4 × u32 little-endian: magic `0x54424E4D` ("MNBT"), count, image size (150528), 0 |
| `0xC0000000 + i × 150528` | image `i`, for `i` in 0 … count − 1 (1024 images reach `0xC9300000`) |

`run` sends header and images as one `--data` region, so the loader checks the whole batch with
one read-back CRC. The program clears the magic after reading it: DDR keeps its contents across
CPU_RESET, and a stale header from an earlier batch would otherwise make a later single-image
load run the old count. Images are kept at the same addresses as the single-image case, so image 0
is always at `0xC0000000`.

**Address history.** Until 2026-10-09 the images started at `0x80100000` (header `0x800FFFF0`),
which left only 1 MB of DDR below them for the program. They moved to `0xC0000000` on 2026-10-09 to
free 1 GB for program code or data in DDR. The address is a contract between `IMAGE_ADDR` in
`fpga/mobilenet_prep.py` and `kImageAddr` in `fpga/sw/mobilenet_vcu118.cc`: change both together.
The ROM loader isn't involved; it accepts any address in `0x80000000`–`0xFFFFFFFF`. Before the
move, test T1 checked that the upper DDR is reachable on the current bitstream: 256 KB of random
data at `0xA0000000`, `0xC0000000` and `0xFFFC0000`, all with read-back CRC ok (user,
2026-10-09). After the move, the 12-image batch gave the same results as the run in "Board
results" (user, 2026-10-09).

### Preprocessing and Pillow

The host's `/usr/bin/python3` (3.6) has no Pillow or numpy. When `run` gets an image instead of a
`.bin`, it preprocesses it in a Nix Python
(`nix shell --impure --expr 'with import (builtins.getFlake "nixpkgs") {}; python3.withPackages (p: [p.pillow p.numpy])'`).
The first call fetches that environment from the Nix cache; later calls start quickly.

### Input images

- **Any size, aspect ratio and format** Pillow reads (JPEG, PNG, BMP, ...), color or grayscale.
  The image is converted to RGB and resized to 224×224 on the host. Only the model's input is
  fixed: 224×224×3 int8, 150528 bytes.
- The resize **stretches** instead of cropping, like the host reference and npusim, so results
  stay comparable. Very wide or tall images get distorted; one centred subject works best.
- The model only knows the 1000 ImageNet classes, and 0.25 is the smallest MobileNet v1, so the
  top-1 is often wrong even on clean photos. There is no sunflower class, for example ("daisy" is
  the closest).
- To add an image to the set: put the JPEG in `fpga/mobilenet_images/jpg/`, make the `.bin` with
  `prep`, and add a row to its `README.md`.

## What the board prints

```
MOBILENET VCU118 (RVV kernels)          or "(scalar reference kernels)"
main clk MHz: 35
waiting for DDR calibration ... done
arena used bytes: 1139692
images: N                               1 without a batch header
IMAGE 0 OF N                            ┐
input crc32: 0x........                 │ CRC32 (zlib) of the input tensor after the copy
invoking ...                            │
invoke cycles: N                        │ 64-bit mcycle around Invoke()
invoke ms: N                            │
top5 (index score; label is labels[index + 1]):
  TOP <index> <int8 score>              │ ×5, highest first, ties to the lower index
OUT 0000 <64 hex digits>                │ all 1000 int8 scores, 32 per line
...                                     │
output crc32: 0x........                ┘ repeated for each image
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
- in `run`, each board `input crc32` against the file that was sent;
- that every image ran (`INCOMPLETE` / `NOT RUN` rows) and that the log reaches `MOBILENET DONE`.

Any failed check prints a `WARNING` and makes the command exit with status 1. `decode` also reads
logs from before batches (no `IMAGE` lines).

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

RVV build, all 12 images in one batch (user's run). Every row's check was `ok`.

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

## Checking results

- **Image arrived intact:** board `input crc32` = the CRC32 column in
  `fpga/mobilenet_images/README.md` (or what `prep` printed). Note that the loader has already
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

- **Packaging the host tools with Bazel** (no subprocess call to `uart_loader.py`, ELF and Pillow
  from Bazel, tests): planned in `vcu118_mobilenet_packaging_plan.md`, not started.
- **Accuracy:** re-convert the int8 model with correct calibration (see "Board results"). Then
  update the "expected class" column in `fpga/mobilenet_images/README.md` with measured results.
- **Speed:** find where the extra ~410 M cycles over npusim go (see "Board results").
- **Exact-match check:** one image against npusim with `--reference`, and one image with the scalar
  build. Not done yet.
- **Faster batches:** each image still costs ~14 s of UART time for 24.5 s of inference. Loading
  `.jpg` files and decoding on the core would cut the transfer ~10× but needs a JPEG decoder on the
  board; not planned.
- **SRAM size (timing group B).** With the arena at 1.09 MB, a 2 MB SRAM would still leave ~0.9 MB
  of margin. The places that must change together are listed in `vcu118_image_test_plan.md`,
  Step 3.1. Not decided yet.
- **Arena reservation:** the program reserves 2 MB; ~1.25 MB would be enough. Not changed yet.
- **Faster loading:** `--baud 921600` exists in the loader but is untested on the board; the user
  prefers 115200 for now.
