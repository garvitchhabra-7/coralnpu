# MobileNet test images for the VCU118

- `jpg/`: the images, viewable.
- `bin/`: the same images as the board's input, 224×224×3 int8 HWC (150528 bytes), made with
  `python3 fpga/mobilenet_prep.py prep jpg/<name>.jpg -o bin/<name>.bin`. Run any of them, or
  the whole directory in one load, with `fpga/mobilenet_prep.py run` (see
  `notes2/fpga/vcu118_mobilenet.md`).

The board prints `input crc32`; it should match the CRC32 column.

| Name | Expected class | Source | CRC32 of `.bin` |
|---|---|---|---|
| grace_hopper | military uniform | TF `grace_hopper.jpg` | `0xED6091D1` |
| labrador | Labrador retriever | TF `YellowLabradorLooking_new.jpg` | `0xCCA39B3F` |
| red_sunflower | daisy (no sunflower class) | TF `592px-Red_sunflower.jpg` | `0xFF0C122D` |
| cat_on_snow | tabby / Egyptian cat | TF `320px-Felis_catus-cat_on_snow.jpg` | `0xD39A9945` |
| parrot | macaw | Coral `parrot.jpg` | `0xD47D6F74` |
| cat | tabby / Egyptian cat | Coral `cat.bmp` | `0x117BCF40` |
| bird | (a bird species) | Coral `bird.bmp` | `0xF6FBA3F0` |
| dragonfly | dragonfly | Coral `dragonfly.bmp` | `0x5301FB43` |
| hot_dog | hotdog | Coral `hot_dog.jpg` | `0x4AD46750` |
| owl | great grey owl | Coral `owl.jpg` | `0x32C62A3D` |
| potato_chips | (a snack / packet) | Coral `missvickie_potato_chips.bmp` | `0xFD1A3EF1` |
| sunflower | daisy (no sunflower class) | Coral `sunflower.bmp` | `0x06FB09F0` |

Sources, fetched 2026-10-09:
- TF: TensorFlow's example images, `https://storage.googleapis.com/download.tensorflow.org/example_images/<file>`
  (the same `grace_hopper.jpg` as `demos/image_classification/test_images/`).
- Coral: the Google Coral `test_data` repository, `https://github.com/google-coral/test_data`.

JPEG sources are stored byte-for-byte. BMP sources were converted to JPEG (Pillow, quality 95),
and the `.bin` files were made from the stored JPEGs, so each `jpg`/`bin` pair matches. The
"expected class" column is a guess at the ImageNet label, not a measured result.
