# Licensed under the Apache License, Version 2.0, see LICENSE for details.
# SPDX-License-Identifier: Apache-2.0
"""Tests for mobilenet_lib: decoding board logs, the batch layout, inputs.

The logs in testdata/ are cut from real board runs; the broken variants are
made from them here.
"""

import contextlib
import io
import os
import struct
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import mobilenet_lib as mn  # pylint: disable=wrong-import-position


def testdata(name):
    with open(os.path.join(HERE, "testdata", name), "rb") as f:
        return f.read().decode("ascii")


def touch(path):
    with open(path, "wb"):
        pass


def labels():
    """The labels from runfiles (py_test env), or the checkout's."""
    if "MOBILENET_LABELS" in os.environ:
        return mn.bundled(os.environ["MOBILENET_LABELS"])
    return mn.REPO_LABELS


BATCH = testdata("mobilenet_batch2.log")  # Images bird and cat, all ok.
SINGLE = testdata("mobilenet_single.log")  # Before batches: no IMAGE lines.
BIRD_CRC, CAT_CRC = 0xF6FBA3F0, 0x117BCF40


def decode(text, names=None, expected_crcs=None):
    """Returns (ok, printed text)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        ok = mn.decode(text, labels(), None, names, expected_crcs)
    return ok, out.getvalue()


def summary_rows(printed):
    """The summary table's rows, as lists of columns."""
    lines = printed.splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith("#   image"))
    return [l.split() for l in lines[start + 1:] if l.strip()]


class DecodeTest(unittest.TestCase):

    def test_normal_batch(self):
        ok, out = decode(BATCH, ["bird", "cat"], [BIRD_CRC, CAT_CRC])
        self.assertTrue(ok, out)
        self.assertEqual(
            summary_rows(out), [
                ["0", "bird", "brambling", "-124", "24553", "ok"],
                ["1", "cat", "wallaby", "-116", "24554", "ok"],
            ]
        )
        self.assertIn("arena used bytes: 1139692", out)
        self.assertNotIn("WARNING", out)

    def test_cut_off_mid_image(self):
        # Ends inside image 1's scores, as when the console stops early.
        text = BATCH[:BATCH.index("OUT 0200", BATCH.index("IMAGE 1"))]
        ok, out = decode(text, ["bird", "cat", "dog"])
        self.assertFalse(ok)
        rows = summary_rows(out)
        self.assertEqual(rows[0][-1], "ok")
        self.assertEqual(rows[1][-1], "INCOMPLETE")
        self.assertIn("ends before MOBILENET DONE", out)

    def test_planned_images_not_run(self):
        # The host sent three images; the log only has two.
        ok, out = decode(
            BATCH, ["bird", "cat", "dog"], [BIRD_CRC, CAT_CRC, 0x12345678]
        )
        self.assertFalse(ok)
        self.assertEqual(
            summary_rows(out)[2], ["2", "dog", "-", "-", "-", "NOT", "RUN"]
        )

    def test_wrong_input_crc(self):
        ok, out = decode(BATCH, ["bird", "cat"], [BIRD_CRC, 0xDEADBEEF])
        self.assertFalse(ok)
        self.assertIn("input crc32 0x117BCF40 != expected 0xDEADBEEF", out)
        self.assertEqual(summary_rows(out)[1][-1], "WARN")

    def test_garbled_scores(self):
        # One changed digit in image 0's scores: the board's CRC no longer fits.
        i = BATCH.index("OUT 0000 ") + len("OUT 0000 ")
        text = BATCH[:i] + ("7" if BATCH[i] != "7" else "6") + BATCH[i + 1:]
        ok, out = decode(text)
        self.assertFalse(ok)
        self.assertIn("output CRC mismatch", out)
        self.assertEqual(summary_rows(out)[0][-1], "WARN")

    def test_board_failure(self):
        text = BATCH.replace(
            "MOBILENET DONE", "MOBILENET FAIL: Invoke\r\nMOBILENET DONE"
        )
        ok, out = decode(text)
        self.assertFalse(ok)
        self.assertIn("board reported: MOBILENET FAIL: Invoke", out)

    def test_single_image_log(self):
        ok, out = decode(SINGLE)
        self.assertTrue(ok, out)
        self.assertIn("1. academic gown", out)
        self.assertIn("input crc32: 0xED6091D1", out)
        self.assertNotIn("#   image", out)  # No table for one image.

    def test_parse_scores(self):
        _, sections, fail = mn.parse_log(BATCH)
        self.assertIsNone(fail)
        self.assertEqual(len(sections), 2)
        fields, scores = sections[0]
        self.assertEqual(len(scores), mn.NUM_CLASSES)
        self.assertEqual(
            mn.crc32(bytes(s & 0xFF for s in scores)),
            int(fields["output crc32"], 16)
        )
        self.assertEqual(mn.top_k(scores), [10, 11, 12, 13, 14])


class BatchTest(unittest.TestCase):

    def test_layout(self):
        blobs = [bytes([n]) * mn.IMAGE_BYTES for n in range(3)]
        batch = mn.build_batch(blobs)
        self.assertEqual(
            struct.unpack_from("<4I", batch),
            (mn.BATCH_MAGIC, 3, mn.IMAGE_BYTES, 0)
        )
        self.assertEqual(batch[:4], b"MNBT")
        self.assertEqual(len(batch), 16 + 3 * mn.IMAGE_BYTES)
        for n in range(3):
            # Written at BATCH_HEADER_ADDR, so image n starts here:
            addr = mn.IMAGE_ADDR + n * mn.IMAGE_BYTES
            off = addr - mn.BATCH_HEADER_ADDR
            self.assertEqual(batch[off:off + mn.IMAGE_BYTES], blobs[n])
        self.assertEqual(mn.BATCH_HEADER_ADDR, 0xBFFFFFF0)

    def test_refuses_bad_batches(self):
        with self.assertRaises(ValueError):
            mn.build_batch([])
        with self.assertRaises(ValueError):
            mn.build_batch([b"\0" * (mn.IMAGE_BYTES - 1)])
        with self.assertRaises(ValueError):
            mn.build_batch([b"\0" * mn.IMAGE_BYTES] * (mn.MAX_IMAGES + 1))


class InputTest(unittest.TestCase):

    def test_expand_images(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("b.jpg", "a.jpg", ".hidden.jpg", "README.md"):
                touch(os.path.join(d, name))
            self.assertEqual(
                mn.expand_images([d, "x.png"]),
                [os.path.join(d, "a.jpg"),
                 os.path.join(d, "b.jpg"), "x.png"]
            )
            touch(os.path.join(d, "c.bin"))
            self.assertEqual(mn.expand_images([d]), [os.path.join(d, "c.bin")])

    def test_prepared_bin_is_used_as_is(self):
        data = bytes(range(256)) * (mn.IMAGE_BYTES // 256)
        with tempfile.NamedTemporaryFile(suffix=".bin") as f:
            f.write(data)
            f.flush()
            self.assertTrue(mn.is_prepared(f.name))
            self.assertEqual(mn.read_input(f.name), data)

    def test_image_name(self):
        self.assertEqual(mn.image_name("/x/jpg/owl.jpg"), "owl")


if __name__ == "__main__":
    unittest.main()
