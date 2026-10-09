#!/usr/bin/env python3
# Licensed under the Apache License, Version 2.0, see LICENSE for details.
# SPDX-License-Identifier: Apache-2.0
"""Runs MobileNet on the VCU118 and decodes the results.

Preprocesses the images (any size or format Pillow reads; resized to
224x224), loads mobilenet_vcu118.elf and all images in one upload (batch
header + images back to back in DDR) through the ROM UART loader, shows the
console, then decodes each image's result and prints a summary.

  bazel run //fpga:mobilenet_run -- path/to/cat.jpg [--log run.log]
  bazel run //fpga:mobilenet_run -- fpga/mobilenet_images/jpg   # a directory
  bazel run //fpga:mobilenet_run_scalar -- owl.jpg   # reference kernels

Bazel builds the ELF before running and bundles it with the labels; --elf
runs another build instead (e.g. an archived one).
"""

import argparse
import os
import sys

# Bazel runs Python with PYTHONSAFEPATH, so put this file's directory (where
# the libraries are) on the path, as the other scripts here do.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import mobilenet_lib as mn  # pylint: disable=wrong-import-position
import uart_loader_lib as ul  # pylint: disable=wrong-import-position

DONE = "MOBILENET DONE"


def run_on_board(loader, elf, blobs, seconds):
    """Loads elf and the batch, starts it, returns (console text, error).

    error is None if the board reached MOBILENET DONE, else what went wrong.
    """
    entry, segments = ul.elf_segments(elf)
    loads = segments + [(mn.BATCH_HEADER_ADDR, mn.build_batch(blobs))]
    ul.check_regions(loads)  # Fail before touching the board.
    console = b""
    try:
        ul.load(loader, loads)
        print("starting at 0x%08x" % entry)
        loader.go(entry)
        found, console = ul.monitor(loader.port, seconds, DONE)
        error = None if found else "no %s within %.0f s" % (DONE, seconds)
    except ul.LoaderError as e:
        print("\nerror: %s" % e, file=sys.stderr)
        error = str(e)
    return console.decode("ascii", "replace"), error


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "images",
        nargs="+",
        help="images Pillow reads and/or prepared .bin files, or "
        "directories of them; all run in one load"
    )
    parser.add_argument(
        "--elf", help="program to load instead of the bundled one"
    )
    # Set by the BUILD target: $(rlocationpath) of the ELF and the labels.
    parser.add_argument("--bundled-elf", help=argparse.SUPPRESS)
    parser.add_argument("--bundled-labels", help=argparse.SUPPRESS)
    parser.add_argument("--port", default="/dev/ttyUSB4")
    parser.add_argument(
        "--monitor",
        type=float,
        help="seconds to wait for MOBILENET DONE after GO "
        "(default 120 + 30 per image)"
    )
    parser.add_argument("--log", help="also save the console output here")
    parser.add_argument(
        "--labels", help="default: the bundled ImageNet labels"
    )
    parser.add_argument(
        "--reference", help="last_output.npy from classify.py, or raw int8"
    )
    args = parser.parse_args()

    if args.elf:
        elf = mn.user_path(args.elf)
    elif args.bundled_elf:
        elf = mn.bundled(args.bundled_elf)
    else:
        sys.exit(
            "no --elf given (run this through bazel run //fpga:mobilenet_run)"
        )
    labels = mn.labels_path(args)
    reference = mn.user_path(args.reference) if args.reference else None
    images = mn.expand_images([mn.user_path(p) for p in args.images])
    if reference and len(images) != 1:
        sys.exit("--reference needs exactly one image")
    if len(images) > mn.MAX_IMAGES:
        sys.exit("at most %d images per run" % mn.MAX_IMAGES)
    names = [mn.image_name(i) for i in images]
    seconds = args.monitor or 120.0 + 30.0 * len(images)

    print("program: %s" % ul.describe_program(elf), flush=True)
    blobs = [mn.read_input(i) for i in images]
    expected = [mn.crc32(b) for b in blobs]
    for n, name in enumerate(names):
        print("image %d: %-16s input crc32 0x%08X" % (n, name, expected[n]))

    port = ul.Port(args.port, ul.DEFAULT_BAUD)
    try:
        loader = ul.Loader(port, verbose=False, time_scale=1.0)
        text, error = run_on_board(loader, elf, blobs, seconds)
    except ul.LoaderError as e:
        sys.exit("error: %s" % e)
    finally:
        port.close()

    if args.log:
        with open(mn.user_path(args.log), "w", encoding="ascii") as f:
            f.write(text)
    print("\n" + "=" * 60)
    ok = mn.decode(text, labels, reference, names, expected)
    if error:
        sys.exit("run failed: %s" % error)
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
