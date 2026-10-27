#!/usr/bin/env python3
# Licensed under the Apache License, Version 2.0, see LICENSE for details.
# SPDX-License-Identifier: Apache-2.0
"""Downloads the candidate models into models/ and checks their sha256.

  uv run fetch_models.py

Files already present with the right hash are skipped. models/ isn't in git.
"""

import hashlib
import pathlib
import sys
import urllib.request

MODELS_DIR = pathlib.Path(__file__).parent / "models"

# name -> (url, sha256)
MODELS = {
    # Arm ML-Zoo, full int8, calibrated on ImageNet val, 1001 classes,
    # top-1 69.7 % (their README). SHA-1 8de7996d... as listed there.
    "mobilenet_v2_1.0_224_INT8.tflite": (
        "https://github.com/ARM-software/ML-zoo/raw/master/models/"
        "image_classification/mobilenet_v2_1.0_224/tflite_int8/"
        "mobilenet_v2_1.0_224_INT8.tflite",
        "bd8d56b80557a5fca7acf14f61e5339285c02810f7d7afa714b9763fc4b86e95",
    ),
}


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    MODELS_DIR.mkdir(exist_ok=True)
    ok = True
    for name, (url, digest) in MODELS.items():
        path = MODELS_DIR / name
        if path.exists() and sha256(path) == digest:
            print("have  %s" % path)
            continue
        print("fetch %s" % url)
        with urllib.request.urlopen(url, timeout=120) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != digest:
            print("  sha256 mismatch, not saved (got %d bytes)" % len(data))
            ok = False
            continue
        path.write_bytes(data)
        print("  saved %s (%d bytes)" % (path, len(data)))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
