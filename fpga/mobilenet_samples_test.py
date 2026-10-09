# Licensed under the Apache License, Version 2.0, see LICENSE for details.
# SPDX-License-Identifier: Apache-2.0
"""Checks the sample images' inputs against fpga/mobilenet_images/README.md.

Preprocesses each downloaded sample with Bazel's pinned Pillow and numpy and
compares the input CRC32 with the README's table. A Pillow, numpy or libjpeg
change that alters the board's input fails here.

Run outside Bazel with MOBILENET_SAMPLES set to image paths (space separated).
"""

import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import mobilenet_lib as mn  # pylint: disable=wrong-import-position


def readme_crcs():
    """{name: crc32} from the README's table."""
    with open(os.path.join(HERE, "mobilenet_images", "README.md"),
              encoding="utf-8") as f:
        text = f.read()
    return {
        name: int(crc, 16)
        for name, crc in
        re.findall(r"^\| (\w+) \|.*\| `(0x[0-9A-F]{8})` \|$", text, re.M)
    }


def samples():
    """{name: path} of the sample images (py_test env, from runfiles)."""
    paths = os.environ["MOBILENET_SAMPLES"].split()
    if "RUNFILES_DIR" in os.environ or "RUNFILES_MANIFEST_FILE" in os.environ:
        paths = [mn.bundled(p) for p in paths]
    return {mn.image_name(p): p for p in paths}


class SamplesTest(unittest.TestCase):

    def test_readme_lists_every_sample(self):
        self.assertEqual(sorted(samples()), sorted(readme_crcs()))

    def test_input_crcs(self):
        want = readme_crcs()
        for name, path in sorted(samples().items()):
            with self.subTest(name=name):
                data = mn.preprocess_image(path)
                self.assertEqual(len(data), mn.IMAGE_BYTES)
                self.assertEqual(
                    "0x%08X" % mn.crc32(data), "0x%08X" % want[name]
                )


if __name__ == "__main__":
    unittest.main()
