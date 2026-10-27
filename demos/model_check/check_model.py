#!/usr/bin/env python3
# Licensed under the Apache License, Version 2.0, see LICENSE for details.
# SPDX-License-Identifier: Apache-2.0
"""Runs .tflite image classifiers on the host, fed the way the board feeds them.

For each model: what TFLite Micro would need to run it (input/output types and
quantization, ops, any old-style uint8 tensors), then top-5 for every image,
and a table of top-1 per image and model at the end.

  uv run check_model.py models/mobilenet_v2_1.0_224_INT8.tflite \\
      ../npu_image_classification/models/mobilenet_v1_0.25_224_int8.tflite

Input: by default the bytes the board program sends, i.e. the image resized
to the model's input size (bilinear stretch, like fpga/mobilenet_lib.py) and
int8 = pixel - 128. The report shows which real-valued range that gives the
model. --range LO,HI instead maps pixels 0..255 linearly to LO..HI and
quantizes with the model's own scale and zero point.

Kernels: the full TFLite interpreter applies its XNNPACK delegate by default
(shown as DELEGATE ops), which can round int8 results slightly differently.
--ref uses the reference kernels instead, the same code TFLite Micro runs
on the board without RVV kernels, so the raw scores can be compared with the
board's. Each image's input CRC32 is printed for the same comparison
(the board prints "input crc32").

Labels: imagenet_labels.txt has 1001 lines (line 0 "background"). Models with
1001 outputs use them as they are; models with 1000 outputs (Keras) skip the
background line.
"""

import argparse
import pathlib
import re
import time
import zlib

import numpy as np
from ai_edge_litert.interpreter import Interpreter, OpResolverType
from PIL import Image

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent
DEFAULT_IMAGES = REPO / "fpga" / "mobilenet_images" / "jpg"
DEFAULT_LABELS = REPO / "demos" / "npu_image_classification" / "models" / "imagenet_labels.txt"
IMAGES_README = REPO / "fpga" / "mobilenet_images" / "README.md"
TOP_K = 5


def expand(paths):
    out = []
    for p in map(pathlib.Path, paths):
        if p.is_dir():
            out.extend(
                sorted(
                    f for f in p.iterdir()
                    if f.is_file() and not f.name.startswith(".") and f.suffix.lower() != ".md"
                )
            )
        else:
            out.append(p)
    return out


def expected_classes():
    """name -> expected class, from the table in fpga/mobilenet_images/README.md."""
    if not IMAGES_README.exists():
        return {}
    rows = re.findall(r"^\| (\w+) \| ([^|]+?) \|", IMAGES_README.read_text(), re.M)
    return {name: cls for name, cls in rows if name != "Name"}


def quant(detail):
    scale, zp = detail["quantization"]
    return float(scale), int(zp)


def describe(interp, path):
    """Prints what the model needs; returns (input detail, output detail)."""
    inp = interp.get_input_details()[0]
    out = interp.get_output_details()[0]
    print("=" * 72)
    print("%s (%.2f MB)" % (path, path.stat().st_size / 1e6))
    for kind, d in (("input ", inp), ("output", out)):
        scale, zp = quant(d)
        print(
            "  %s %s %s scale=%.6g zero_point=%d" %
            (kind, [int(n) for n in d["shape"]], np.dtype(d["dtype"]).name, scale, zp)
        )
    try:
        ops = [op["op_name"] for op in interp._get_ops_details()]  # pylint: disable=protected-access
        counts = {}
        for op in ops:
            counts[op] = counts.get(op, 0) + 1
        print("  ops: " + ", ".join("%s x%d" % kv for kv in counts.items()))
    except (AttributeError, KeyError):
        print("  ops: (this interpreter version can't list them)")
    uint8 = sum(1 for t in interp.get_tensor_details() if t["dtype"] == np.uint8)
    int8 = sum(1 for t in interp.get_tensor_details() if t["dtype"] == np.int8)
    print("  tensors: %d int8, %d uint8" % (int8, uint8))
    if uint8:
        print("  NOTE: uint8 tensors -> old quantization; TFLite Micro won't run this model")
    elif inp["dtype"] == np.int8:
        scale, zp = quant(inp)
        lo, hi = (-128 - zp) * scale, (127 - zp) * scale
        print("  board input (pixel - 128) means pixels %.3f .. %.3f to this model" % (lo, hi))
    return inp, out


def preprocess(path, inp, value_range):
    height, width = int(inp["shape"][1]), int(inp["shape"][2])
    img = Image.open(path).convert("RGB").resize((width, height), Image.BILINEAR)
    pixels = np.asarray(img, dtype=np.float32)
    dtype = inp["dtype"]
    if value_range is None and dtype == np.int8:
        data = (pixels - 128).astype(np.int8)  # What the board sends.
    else:
        lo, hi = value_range or (-1.0, 1.0)
        real = lo + pixels / 255.0 * (hi - lo)
        if dtype == np.float32:
            data = real
        else:
            scale, zp = quant(inp)
            info = np.iinfo(dtype)
            data = np.clip(np.round(real / scale) + zp, info.min, info.max).astype(dtype)
    return data[None]


def run_model(path, images, labels, value_range, ref):
    if ref:
        interp = Interpreter(
            model_path=str(path), experimental_op_resolver_type=OpResolverType.BUILTIN_REF
        )
    else:
        interp = Interpreter(model_path=str(path))
    interp.allocate_tensors()
    inp, out = describe(interp, path)
    classes = int(out["shape"][-1])
    if classes == len(labels):
        offset = 0
    elif classes == len(labels) - 1:
        offset = 1
    else:
        raise SystemExit(
            "%s: %d outputs but %d labels; pass the model's own --labels" %
            (path, classes, len(labels))
        )
    scale, zp = quant(out)
    results = {}
    for image in images:
        data = preprocess(image, inp, value_range)
        interp.set_tensor(inp["index"], data)
        start = time.perf_counter()
        interp.invoke()
        ms = (time.perf_counter() - start) * 1000
        raw = interp.get_tensor(out["index"]).flatten()
        prob = (raw.astype(np.float32) - zp) * scale if scale else raw.astype(np.float32)
        top = np.argsort(-prob, kind="stable")[:TOP_K]
        print(
            "\n  %s  (%.1f ms on the host, input crc32 0x%08X)" %
            (image.name, ms, zlib.crc32(data.tobytes()))
        )
        for rank, idx in enumerate(top, 1):
            print(
                "    %d. %-30s %5.1f %%  (index %d, raw %d)" %
                (rank, labels[idx + offset], 100 * prob[idx], idx, raw[idx])
            )
        results[image.stem] = (labels[top[0] + offset], 100 * prob[top[0]])
    return results


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("models", nargs="+", type=pathlib.Path, help=".tflite files")
    parser.add_argument(
        "-i", "--images", nargs="+", default=[str(DEFAULT_IMAGES)],
        help="image files or directories (default: %(default)s)"
    )
    parser.add_argument("--labels", type=pathlib.Path, default=DEFAULT_LABELS)
    parser.add_argument(
        "--range", help="LO,HI: map pixels 0..255 to this range and quantize "
        "with the model's scale/zero point, instead of the board's pixel - 128"
    )
    parser.add_argument(
        "--ref", action="store_true",
        help="reference kernels (as TFLite Micro on the board) instead of XNNPACK"
    )
    args = parser.parse_args()

    images = expand(args.images)
    if not images:
        raise SystemExit(
            "no images in %s (bazel run //fpga:fetch_mobilenet_images)" % args.images
        )
    labels = args.labels.read_text().strip().splitlines()
    value_range = tuple(float(v) for v in args.range.split(",")) if args.range else None

    table = {
        path: run_model(path, images, labels, value_range, args.ref) for path in args.models
    }

    expected = expected_classes()
    width = 30
    print("\n" + "=" * 72)
    print("top-1 per image" + (" (input range %s)" % args.range if args.range else ""))
    header = "%-16s %-26s" % ("image", "expected (guess)")
    header += "".join(" %-*s" % (width, p.stem[:width]) for p in args.models)
    print(header)
    for image in images:
        row = "%-16s %-26s" % (image.stem, expected.get(image.stem, "")[:26])
        for path in args.models:
            label, pct = table[path][image.stem]
            row += " %-*s" % (width, ("%s %.0f%%" % (label, pct))[:width])
        print(row)


if __name__ == "__main__":
    main()
