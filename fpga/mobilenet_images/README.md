# MobileNet test images for the VCU118

The images aren't in git. Get the samples with:

```bash
bazel run //fpga:fetch_mobilenet_images        # -> fpga/mobilenet_images/jpg/
bazel run //fpga:mobilenet_run -- fpga/mobilenet_images/jpg   # all of them, one load
```

Bazel downloads them (`http_file` in `MODULE.bazel`, checked by sha256) and the target copies them
into `jpg/`, which git ignores. Any other image Pillow reads works too: put it in `jpg/` (or any
directory) and run that. `mobilenet_run` preprocesses everything itself; to make a raw input file
on its own, `bazel run //fpga:mobilenet_prep -- prep jpg/<name>.jpg -o bin/<name>.bin` (`bin/` is
ignored too).

The board prints `input crc32` for each image; for the samples it should match the CRC32 column
(the 224×224×3 int8 input made by Bazel's pinned Pillow, not the JPEG file).

| Name | Expected class | Source | Input CRC32 |
|---|---|---|---|
| grace_hopper | military uniform | TF `grace_hopper.jpg` | `0xED6091D1` |
| labrador | Labrador retriever | TF `YellowLabradorLooking_new.jpg` | `0xCCA39B3F` |
| red_sunflower | daisy (no sunflower class) | TF `592px-Red_sunflower.jpg` | `0xFF0C122D` |
| cat_on_snow | tabby / Egyptian cat | TF `320px-Felis_catus-cat_on_snow.jpg` | `0xD39A9945` |
| parrot | macaw | Coral `parrot.jpg` | `0xD47D6F74` |
| hot_dog | hotdog | Coral `hot_dog.jpg` | `0x4AD46750` |
| owl | great grey owl | Coral `owl.jpg` | `0x32C62A3D` |

Sources:
- TF: TensorFlow's example images, `https://storage.googleapis.com/download.tensorflow.org/example_images/<file>`.
- Coral: the Google Coral `test_data` repository at commit `104342d2`,
  `https://github.com/google-coral/test_data`.

Only JPEG sources are used, stored byte-for-byte. The "expected class" column is a guess at the
ImageNet label, not a measured result.
