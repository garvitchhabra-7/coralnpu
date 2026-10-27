# VCU118 MobileNet — Improving the Classification Results (Plan)

Written 2026-10-09. Nothing in here has been started. Background, board results and the commands:
`vcu118_mobilenet.md`. Working rules as in `vcu118_uart_ila_debug.md`: the user runs Bazel, Vivado
and the board; commit messages carry no links.

## Summary

The board computes correctly but the **int8 model is badly converted**, so most top-1 results are
wrong and the scores are nearly flat. The fix is to **re-convert the model** with a proper
calibration set and swap the `.tflite` file. The board program, the bitstream, the loader and the
host tools stay as they are (unless the new model's input quantization differs, see step 2).

## What we see

All 12 images ran on the board on 2026-10-09 with every check `ok` ("Board results" in
`vcu118_mobilenet.md`):

| Symptom | Example |
|---|---|
| Top-1 wrong for most images, but "close" | owl → hen, bird → brambling, dragonfly → fly, labrador → Chihuahua |
| Scores nearly flat | top-1 between −103 and −125, i.e. about 10 % to 1 % probability (probability ≈ (score + 128) / 256) |
| Ties at the top | grace_hopper: academic gown, bow tie, mortarboard, military uniform, suit all at −103 |

**It isn't the board.** grace_hopper matches npusim's result in
`demos/npu_image_classification/doc/overview.md` (academic gown, −103, same top-5 set); the input
CRCs match; and wrong-but-related classes aren't what DDR corruption or a broken kernel looks like.

## Why: how the model was made

`demos/npu_image_classification/doc/model-preparation.md` records the conversion. No int8
MobileNet v1 0.25 is published (the official one is uint8, which TFLite Micro can't run), so it was
made from the Keras ImageNet weights with post-training quantization:

```python
def representative_dataset():
    for _ in range(100):
        data = np.random.uniform(0, 1, (1, 224, 224, 3)).astype(np.float32)
        yield [data]
```

Two problems, the first probably the bigger one:

1. **Wrong input range.** Keras MobileNet expects pixels scaled to **[−1, 1]**
   (`tf.keras.applications.mobilenet.preprocess_input`: `x / 127.5 − 1`). Calibrating on [0, 1]
   gave the input tensor scale 0.00392 (1/255) and zero point −128, so `int8 = pixel − 128` means
   **[0, 1]** to the network. Every image reaches the first layer with half the contrast and shifted
   brightness compared with what the weights were trained on. No host preprocessing can fix that:
   [−1, 1] can't be represented with that input scale.
2. **Calibration on noise.** Every activation range in the network was fitted to uniform noise,
   not to photos. Real images then clip or waste precision in the inner layers.

The host reference `demos/image_classification/classify.py` uses the official uint8 model, which
doesn't have this problem, so it isn't a fair check of the int8 one.

## Plan

### 1. Re-convert the model (host only)

Same script as `model-preparation.md`, with a real calibration set:

```python
from tensorflow.keras.applications.mobilenet import preprocess_input

def representative_dataset():
    for path in calibration_images:            # ~100-500 varied photos
        img = Image.open(path).convert("RGB").resize((224, 224), Image.BILINEAR)
        x = preprocess_input(np.asarray(img, np.float32))   # -> [-1, 1]
        yield [x[None]]
```

- **Calibration images:** varied real photos, **not** the 7 samples we test with (calibrating on
  the test images would flatter the result). Candidates: a few hundred ImageNet validation images
  if available, or an openly licensed set such as TF Flowers or COCO val. User decision.
- **Environment:** needs TensorFlow, which isn't on the host and isn't in Bazel's pip lock.
  `demos/image_classification/pyproject.toml` lists `tensorflow>=2.21.0` but has no lock file and
  `uv` isn't installed. This is a one-off conversion, not part of the board flow, so a throwaway
  environment is fine (uv venv, or a Nix shell with `python3.withPackages (p: [p.tensorflow
  p.pillow])`). Record the exact TensorFlow version in `model-preparation.md`, plus a hash of the
  calibration set, so the model can be rebuilt.
- Keep the conversion script in the repo (e.g. `demos/npu_image_classification/convert_int8.py`)
  instead of only in the doc.

### 2. Check the new model's quantization

Read the input/output tensors' scale and zero point (`tf.lite.Interpreter.get_input_details()`).

- **Expected input:** scale ≈ 2/255 (0.00784), zero point ≈ 0 or −1. Then `int8 ≈ pixel − 128`
  still holds (within one LSB), and **nothing changes on the host or the board**.
  `mobilenet_samples_test` stays green because the inputs are the same bytes.
- **If it comes out different:** the preprocessing has to change to match
  (`preprocess_image()` in `fpga/mobilenet_lib.py` and in
  `demos/npu_image_classification/run_on_npusim.py`). The samples' input CRC32s then change:
  update `fpga/mobilenet_images/README.md` and the test fails until that's done.
- Output: still `[1, 1000]` int8 softmax; the label offset (`labels[index + 1]`) stays.
- Ops: must still be only the 9 the board program registers (CONV_2D, DEPTHWISE_CONV_2D, RESHAPE,
  SOFTMAX, STRIDED_SLICE, PAD, MEAN, SHAPE, PACK). A new op means a change in
  `fpga/sw/mobilenet_vcu118.cc`.

### 3. Check it on the host before the board

In order, on the 7 samples:

| Check | Tool | Pass when |
|---|---|---|
| Ceiling | Keras float model with `preprocess_input` | gives the best this model can do; record its top-1 |
| Conversion | TF Lite interpreter on the new int8 model | top-1 mostly equals the float model's; scores no longer flat |
| Simulator | `bazel run //demos/npu_image_classification:run_on_npusim` | matches the interpreter (same top-5, small score differences as today) |

The model sizes and arena must still fit: model in ITCM (1 MB, the current one is 597 KB), arena
in SRAM (currently 1.09 MB used, 2 MB reserved). The new model should be about the same size.

### 4. Swap the model and run on the board

1. Replace `demos/npu_image_classification/models/mobilenet_v1_0.25_224_int8.tflite` (the board
   program, npusim and the demos all use it).
2. User: `bazelisk run //fpga:mobilenet_run -- fpga/mobilenet_images/jpg`, plus one image with
   `--reference` against npusim for a byte-exact check (still an open item).
3. Record the new results; fill the "expected class" column in `fpga/mobilenet_images/README.md`
   with measured top-1; update "Board results" in `vcu118_mobilenet.md` and
   `demos/npu_image_classification/doc/overview.md` (its grace_hopper example changes).

Inference time should stay about the same (same network, same kernels): 24.55 s per image.

## What to expect

Even converted properly, MobileNet v1 **0.25** is the smallest v1 (roughly 40-50 % ImageNet top-1
for the float model), so some samples will still miss: for example there's no sunflower class
(daisy is the closest). The goal is plausible results with a clear winner, matching the float
model, not perfect labels.

**Bigger models don't fit as things are.** MobileNet v1 0.5 is about 1.3 M parameters, so roughly
1.3-1.4 MB as int8, which doesn't fit the 1 MB ITCM where the model lives today. That would need
the weights in SRAM or DDR (linker script and program changes, and probably slower), so it's a
separate project.

## Open decisions for the user

- **Calibration images:** which set, and whether it may be downloaded by Bazel like the samples or
  only used locally.
- **Conversion environment:** uv venv (install `uv`) or a Nix shell.
- **Keep the old model?** Overwrite it, or keep it next to the new one for comparison.

## Not part of this

- Speed (24.55 s vs npusim's ~446 M cycles): see "Board results" in `vcu118_mobilenet.md`.
- Arena reservation (2 MB → ~1.25 MB) and SRAM size: separate decisions, unchanged.
