# Licensed under the Apache License, Version 2.0, see LICENSE for details.
# SPDX-License-Identifier: Apache-2.0
"""Tests mobilenet_run's board sequence against a recording fake loader."""

import argparse
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import mobilenet_lib as mn  # pylint: disable=wrong-import-position
import mobilenet_run  # pylint: disable=wrong-import-position
import uart_loader_lib as ul  # pylint: disable=wrong-import-position
from loader_fakes import RecordingLoader, make_elf  # pylint: disable=wrong-import-position

with open(os.path.join(HERE, "testdata", "mobilenet_batch2.log"), "rb") as log:
    BATCH_LOG = log.read()
with open(os.path.join(HERE, "testdata", "mobilenet_bench2.log"), "rb") as log:
    BENCH_LOG = log.read().decode("ascii")

CODE = b"\x13\x00\x00\x00" * 4  # nops
DATA = b"dtcm data"
ENTRY = 0x0


class RunOnBoardTest(unittest.TestCase):

    def setUp(self):
        fd, self.elf = tempfile.mkstemp(suffix=".elf")
        with os.fdopen(fd, "wb") as f:
            f.write(make_elf(ENTRY, [(0x0, CODE), (0x00100000, DATA)]))
        self.blobs = [bytes([n]) * mn.IMAGE_BYTES for n in range(2)]

    def tearDown(self):
        os.unlink(self.elf)

    def run_with(self, loader, seconds=5.0):
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            return mobilenet_run.run_on_board(
                loader, self.elf, self.blobs, seconds
            )

    def test_sequence(self):
        loader = RecordingLoader(console=BATCH_LOG)
        text, error = self.run_with(loader)
        self.assertIsNone(error)
        self.assertEqual(
            loader.calls, [
                ("connect", ),
                ("set_baud", ul.DEFAULT_BAUD),
                ("write", 0x0, CODE),
                ("write", 0x00100000, DATA),
                ("write", 0xBFFFFFF0, mn.build_batch(self.blobs)),
                ("go", ENTRY),
            ]
        )
        # The whole console comes back, ready for decode().
        self.assertEqual(text, BATCH_LOG.decode("ascii"))

    def test_no_done(self):
        cut = BATCH_LOG[:BATCH_LOG.index(b"IMAGE 1")]
        text, error = self.run_with(RecordingLoader(console=cut), seconds=0.5)
        self.assertIn("no MOBILENET DONE", error)
        self.assertEqual(text, cut.decode("ascii"))

    def test_loader_error(self):
        loader = RecordingLoader(
            fail_write=ul.LoaderError("W 0x00000000 failed after 3 attempts")
        )
        text, error = self.run_with(loader)
        self.assertEqual(error, "W 0x00000000 failed after 3 attempts")
        self.assertEqual(text, "")
        self.assertNotIn(("go", ENTRY), loader.calls)

    def test_bad_address_fails_before_the_board(self):
        with open(self.elf, "wb") as f:
            f.write(make_elf(ENTRY, [(0x40000000, CODE)]))
        loader = RecordingLoader()
        with self.assertRaises(ul.LoaderError):
            self.run_with(loader)
        self.assertEqual(loader.calls, [])


class SaveJsonTest(unittest.TestCase):

    def test_writes_benchmark(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "run.json")
            args = argparse.Namespace(json=path, tag=None)
            with contextlib.redirect_stdout(io.StringIO()):
                mobilenet_run.save_json(
                    args, BENCH_LOG, write_elf(d), ["bird", "cat"],
                    [0xF6FBA3F0, 0x117BCF40]
                )
            with open(path, encoding="utf-8") as f:
                record = json.load(f)
        self.assertEqual(record["tag"], "prog.elf")  # Default: the program.
        self.assertEqual(record["program"]["name"], "prog.elf")
        self.assertEqual(len(record["program"]["sha256"]), 64)
        self.assertEqual(record["images"][0]["input_crc32"], "0xF6FBA3F0")
        self.assertEqual(
            record["benchmark"]["cycles_per_inference"]["min"], 859373201
        )

    def test_no_cycles_no_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "run.json")
            args = argparse.Namespace(json=path, tag="x")
            with contextlib.redirect_stdout(io.StringIO()):
                mobilenet_run.save_json(
                    args, "MOBILENET FAIL: Invoke", write_elf(d), [], []
                )
            self.assertFalse(os.path.exists(path))


def write_elf(d):
    path = os.path.join(d, "prog.elf")
    with open(path, "wb") as f:
        f.write(make_elf(ENTRY, [(0x0, CODE)]))
    return path


if __name__ == "__main__":
    unittest.main()
