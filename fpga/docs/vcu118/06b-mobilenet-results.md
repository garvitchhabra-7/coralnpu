# MobileNet: Results

Appendix to [`06-mobilenet.md`](06-mobilenet.md). The 12 sample images on the board, RVV builds,
`clk_main` 35 MHz.

- Runs: v1 on 2026-11-20, v2 on 2026-11-27.
- To reproduce: `fetch_mobilenet_images`, then `mobilenet_run` / `mobilenet_v2_run` on
  `fpga/mobilenet_images/jpg --log <file>` (`02-running.md`, section 5). The logs aren't kept in
  the repo.

## Top-1 per image

| Image | Expected | v2 top-1 (probability) | v1 top-1 |
|---|---|---|---|
| bird | – | chickadee (80 %) | brambling |
| cat | – | Egyptian cat (62 %) | wallaby |
| cat_on_snow | tabby / Egyptian cat | lynx (36 %) | wallaby |
| dragonfly | – | dragonfly (88 %) | fly |
| grace_hopper | military uniform | military uniform (69 %) | academic gown |
| hot_dog | hotdog | hotdog (44 %) | tench |
| labrador | Labrador retriever | Labrador retriever (26 %) | Chihuahua |
| owl | great grey owl | ruffed grouse (30 %) | hen |
| parrot | macaw | macaw (93 %) | cock |
| potato_chips | – | packet (82 %) | apron |
| red_sunflower | daisy | daisy (93 %) | hummingbird |
| sunflower | – | daisy (94 %) | goldfish |

- **Expected:** from `fpga/mobilenet_images/README.md`, which lists 7 of the 12 images. It's a
  guess at the ImageNet label, not a measured result.
- **v2:** 5 of the 7 with an expected class are right. The other two are close: a lynx for a cat
  in snow, a ruffed grouse for an owl. ImageNet has no sunflower class, so daisy is the best answer
  for both sunflowers.
- **v1:** 0 of 7. The scores are nearly flat: the top-1 probability is 1–10 %, and the top 5 are
  usually tied, so the "top-1" is just the lowest index in the tie. E.g. grace_hopper: academic
  gown, bow tie, military uniform, mortarboard and suit all score −103. This is the model
  conversion problem in 06, not the board.

## Benchmarks

| | v1 RVV | v1 scalar | v2 RVV | v2 scalar |
|---|---|---|---|---|
| Image | owl | owl | 12-image mean | parrot |
| Cycles per inference | 858.4 M | 1269.7 M | 10,535 M | 12,860 M |
| Time per inference | 24.5 s | 36.3 s | 301 s | 367 s |
| Instructions | 442.8 M | 649.9 M | 3,044 M | 4,035 M |
| IPC | 0.516 | 0.512 | 0.289 | 0.314 |
| CONV_2D cycles | 846.5 M | 847.4 M | 10,469 M | 10,469 M |
| DEPTHWISE_CONV_2D cycles | 7.5 M | 418.0 M | 27.9 M | 2,352.9 M |
| Arena used | 1.09 MB | – | 2.80 MB | – |

- **Speed-ups, RVV over scalar:** v1 1.48× overall, 55.6× on depthwise; v2 1.22× overall, 84.4× on
  depthwise.
- **CONV_2D** costs the same in the RVV and scalar builds of each model: no RVV conv kernel is in
  use (06, "Kernels").
- **Run to run,** cycles per image vary by less than 0.01 % (v2: 10,534.8 M to 10,535.3 M over 12
  images).
- Made with `--json` and `mobilenet_prep.py compare`. The JSON files aren't kept in the repo.
