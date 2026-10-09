#!/usr/bin/env python3
# Licensed under the Apache License, Version 2.0, see LICENSE for details.
# SPDX-License-Identifier: Apache-2.0
"""Copies the sample MobileNet images into the checkout.

Bazel downloads them (http_file in MODULE.bazel, checked by sha256); this puts
them where mobilenet_run can take the whole directory:

  bazel run //fpga:fetch_mobilenet_images      # -> fpga/mobilenet_images/jpg/
  bazel run //fpga:mobilenet_run -- fpga/mobilenet_images/jpg
"""

import argparse
import os
import shutil
import sys

# Bazel runs Python with PYTHONSAFEPATH, so put this file's directory (where
# uart_loader_lib.py is) on the path.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import uart_loader_lib as ul  # pylint: disable=wrong-import-position


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    # Set by the BUILD target: $(rlocationpaths) of the images.
    parser.add_argument("images", nargs="+", help=argparse.SUPPRESS)
    parser.add_argument(
        "--out",
        help="directory to copy to (default: fpga/mobilenet_images/jpg)"
    )
    args = parser.parse_args()

    if args.out:
        out = ul.user_path(args.out)
    else:
        out = os.path.join(
            os.environ.get("BUILD_WORKSPACE_DIRECTORY", "."), "fpga",
            "mobilenet_images", "jpg"
        )
    os.makedirs(out, exist_ok=True)
    for image in args.images:
        src = ul.bundled(image)
        shutil.copyfile(src, os.path.join(out, os.path.basename(src)))
        print("  %s" % os.path.basename(src))
    print("copied %d images to %s" % (len(args.images), out))


if __name__ == "__main__":
    main()
