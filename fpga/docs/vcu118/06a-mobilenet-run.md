# MobileNet: One Run, Step by Step

Appendix to [`06-mobilenet.md`](06-mobilenet.md). What happens between
`bazelisk run //fpga:mobilenet_v2_run -- <images>` and the printed result.

## Host: before the run

`fpga/mobilenet_run.py`, with helpers from `fpga/mobilenet_lib.py`:

1. **Expand the arguments:** a directory becomes its files. Prepared `.bin` files are preferred
   over images when both are there.
2. **Prepare each image:** RGB, resized to 224 × 224 (bilinear, no crop), each byte minus 128 to
   make int8. A 150,528-byte `.bin` is used as is.

   `fpga/mobilenet_lib.py`:
   ```python
   img = Image.open(image_path).convert("RGB")
   img = img.resize((INPUT_SIZE, INPUT_SIZE), Image.BILINEAR)
   pixels = np.array(img, dtype=np.int16) - 128
   ```
   - Same as `preprocess_image()` in `demos/npu_image_classification/run_on_npusim.py`, so board
     and npusim see the same input.
   - Pillow is pinned in Bazel, so the input CRCs are reproducible.
3. **Build one batch:** the 16-byte header, then the images back to back. It is loaded at
   `0xBFFFFFF0`, so the first image lands at `0xC0000000`.
4. **Load and start:** the program's ELF segments plus the batch go through the UART loader in one
   upload, each region checked by CRC (`04-boot-and-loader.md`). Then `GO` at the ELF entry.
5. **Watch the console** until `MOBILENET DONE`, or until the timeout: 120 s plus 30 s per image by
   default (the v2 targets set a longer per-image time).

## Board

`fpga/sw/mobilenet_vcu118.cc`:

1. Print the banner, model, class count and clock.
2. Wait for DDR4 calibration (GPIO bit 0), up to 5 s.
3. Read the batch header: image count, then clear the magic.
4. Register the operators, `AllocateTensors()`, print the arena size.
5. For each image:
   - copy it from DDR to the input tensor and print its CRC32;
   - `Invoke()`, timed with `mcycle` / `minstret` (the only counters the core has);
   - print the cycles, one `LAYER` line per operator, the top 5 and all scores.
6. Print the totals and `MOBILENET DONE`, then return to the loader.

- On any failure it prints `MOBILENET FAIL: <reason>` and then `MOBILENET DONE`, so the host always
  stops waiting. A trap prints `mcause`, `mepc` and `mtval` first.
- Everything is printed after the measured region, so UART output doesn't count in the cycles.

## Board output

From `fpga/testdata/mobilenet_v2_parrot.log`, shortened:
```
MOBILENET VCU118 (RVV depthwise, reference conv)
model: mobilenet_v2_1.0_224_int8
classes: 1001
main clk MHz: 35
waiting for DDR calibration ... done
arena used bytes: 2939820
allocate cycles: 33168866
vlenb: 16
images: 1
IMAGE 0 OF 1
input crc32: 0xD47D6F74
copy cycles: 223971
invoking ...
invoke cycles: 10535304951
invoke ms: 301008
invoke instret: 3043719807
LAYER 0 CONV_2D 672116274 251287969
...
LAYER 65 SOFTMAX 1074783 1193143
top5 (index score):
  TOP 89 109
...
OUT 0000 8080808080808080808080808080808080808080808080808080808080808080
...
output crc32: 0x...
total invoke cycles: 10535304951
total invoke ms: 301008
MOBILENET DONE
```

| Line | Meaning |
|---|---|
| `input crc32` | CRC32 of the tensor the model sees. Must match `mobilenet_prep.py prep` and `fpga/mobilenet_images/README.md` |
| `copy cycles` | DDR → input tensor copy |
| `invoke cycles` / `instret` | One inference |
| `LAYER <i> <op> <cycles> <instret>` | Per operator, from a TFLM profiler. Missing in `--config=opt` builds, which strip the profiler calls |
| `TOP <index> <score>` | Top 5, raw int8 scores |
| `OUT <first index> <hex bytes>` | All scores, 32 per line, for decoding and comparing |

## Host: after the run

`decode` (inside `mobilenet_run.py`, or `mobilenet_prep.py decode <log>` on a saved log):

- Splits the log per image and parses the `OUT` lines back into all scores.
- Maps indices to labels from `demos/npu_image_classification/models/imagenet_labels.txt` (1001
  lines, "background" first). v1 has 1000 classes, so it skips that line; v2 uses it.
- Prints the top 5 with labels, then a benchmark: cycles and instructions per inference, IPC,
  cycles per operator type.
- Probability for a score: (score + 128) / 256. E.g. parrot's 109 → 93 %.
- `--log FILE` saves the console. `--json FILE --tag NAME` saves the benchmark, and
  `mobilenet_prep.py compare a.json b.json` puts runs side by side.
- `decode --reference <file>` compares all scores against npusim's output.
