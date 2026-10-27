# Model check (host)

Runs candidate `.tflite` image classifiers on the PC before anyone ports them to the board. For each
model it reports what TFLite Micro needs (input/output types and quantization, ops, any old uint8
tensors), then the top-5 for each image and a top-1 table across all models.

The input is the same as on the board: the image stretched to the model's input size (bilinear),
then `int8 = pixel − 128`. The report says what pixel range those bytes mean to each model. That is
the accuracy problem with the current model: it reads them as [0, 1] instead of [−1, 1].

## Commands

```bash
# inside the FHS shell (nix develop): flake.nix already provides uv and python311
cd demos/model_check
uv sync                                  # .venv with Python 3.11 (.python-version), ai-edge-litert, numpy, Pillow; writes uv.lock
uv run fetch_models.py                   # downloads into models/, checks sha256

# the sample images: fpga/mobilenet_images/jpg/ (bazel run //fpga:fetch_mobilenet_images)
uv run check_model.py models/mobilenet_v2_1.0_224_INT8.tflite \
    ../npu_image_classification/models/mobilenet_v1_0.25_224_int8.tflite

# other images, or one image
uv run check_model.py models/mobilenet_v2_1.0_224_INT8.tflite -i ~/photo.jpg
```

## Models

| File | Source | Notes |
|---|---|---|
| `models/mobilenet_v2_1.0_224_INT8.tflite` | Arm ML-Zoo (`fetch_models.py`) | Full int8, per-channel, calibrated on ImageNet val, 1001 classes, 69.7 % top-1 (Arm's figure). 4.0 MB. Ops: CONV_2D, DEPTHWISE_CONV_2D, ADD, AVERAGE_POOL_2D, RESHAPE, SOFTMAX |
| `../npu_image_classification/models/mobilenet_v1_0.25_224_int8.tflite` | Converted from Keras (see `../npu_image_classification/doc/model-preparation.md`) | What the board runs now. Calibrated on noise, so poor accuracy |

The labels are `../npu_image_classification/models/imagenet_labels.txt` (1001 lines, line 0
"background"). They're identical to Google's and Arm's ImageNet label file. A model with 1000
outputs skips the background line.

Google's 2018 TF-hosted `*_quant.tflite` models (MobileNet v1/v2, Inception v4) use the old uint8
quantization. The full TFLite interpreter here runs them, but TFLite Micro doesn't, and the report
marks them.

`models/` and `.venv/` aren't in git. Commit `uv.lock` after the first `uv sync`.
