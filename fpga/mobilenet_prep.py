#!/usr/bin/env python3
# Licensed under the Apache License, Version 2.0, see LICENSE for details.
# SPDX-License-Identifier: Apache-2.0
"""Offline helpers for the VCU118 MobileNet run (fpga/sw/mobilenet_vcu118.cc).

To run on the board, use mobilenet_run.py; these are for the steps on their
own.

prep: turns an image into the raw int8 input the board program reads from
DDR, and prints its CRC32 (the program prints the same value as
"input crc32"). Needs Pillow and numpy, so run it through Bazel, which pins
both:

  bazel run //fpga:mobilenet_prep -- prep photo.jpg -o photo.bin

decode: reads a console log of a run and prints the top-5 with labels.
With --reference (last_output.npy from demos/image_classification/classify.py,
or a raw 1000-byte int8 file), compares all 1000 scores. Standard library
only, so a plain python3 can run it too:

  python3 fpga/mobilenet_prep.py decode run.log --reference last_output.npy
"""

import argparse
import os
import sys

# Bazel runs Python with PYTHONSAFEPATH, and a plain run may start anywhere, so
# put this file's directory (where mobilenet_lib.py is) on the path.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import mobilenet_lib as mn  # pylint: disable=wrong-import-position


def cmd_prep(args):
    data = mn.preprocess_image(mn.user_path(args.image))
    output = mn.user_path(args.output)
    with open(output, "wb") as f:
        f.write(data)
    print(
        "wrote %s: %d bytes, crc32 0x%08X" %
        (args.output, len(data), mn.crc32(data))
    )


def cmd_decode(args):
    with open(mn.user_path(args.log), "rb") as f:
        text = f.read().decode("ascii", "replace")
    labels = mn.labels_path(args)
    reference = mn.user_path(args.reference) if args.reference else None
    sys.exit(0 if mn.decode(text, labels, reference) else 1)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    # Set by the BUILD target: $(rlocationpath) of the labels.
    parser.add_argument("--bundled-labels", help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="cmd")
    prep = sub.add_parser("prep", help="image -> raw int8 input file")
    prep.add_argument("image")
    prep.add_argument("-o", "--output", required=True)
    decode = sub.add_parser(
        "decode", help="console log -> top-5 and comparison"
    )
    decode.add_argument("log")
    decode.add_argument("--labels", help="default: the ImageNet labels")
    decode.add_argument(
        "--reference", help="last_output.npy from classify.py, or raw int8"
    )
    args = parser.parse_args()
    if args.cmd == "prep":
        cmd_prep(args)
    elif args.cmd == "decode":
        cmd_decode(args)
    else:
        parser.print_help()
        sys.exit(2)


if __name__ == "__main__":
    main()
