# Licensed under the Apache License, Version 2.0, see LICENSE for details.
# SPDX-License-Identifier: Apache-2.0
"""Tests for uart_loader_lib that don't need a board."""

import contextlib
import io
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import uart_loader_lib as ul  # pylint: disable=wrong-import-position
from loader_fakes import RecordingLoader, ScriptedPort, make_elf  # pylint: disable=wrong-import-position


class RegionTest(unittest.TestCase):

    def test_regions(self):
        self.assertEqual(ul.region_of(0x0, 4), "ITCM")
        self.assertEqual(ul.region_of(0x00100000, 16), "DTCM")
        self.assertEqual(ul.region_of(0x20000000, 16), "SRAM")
        self.assertEqual(ul.region_of(0xBFFFFFF0, 16 + 150528), "DDR")

    def test_loader_ram_is_refused(self):
        with self.assertRaisesRegex(ul.LoaderError, "loader's RAM"):
            ul.region_of(0x001EFFF0, 0x20)

    def test_outside_every_region(self):
        with self.assertRaisesRegex(ul.LoaderError, "not inside"):
            ul.region_of(0x40000000, 4)

    def test_check_regions(self):
        ul.check_regions([(0x0, b"\0" * 8), (0x80000000, b"x")])
        with self.assertRaises(ul.LoaderError):
            ul.check_regions([(0x0, b"\0" * 8), (0x40000000, b"x")])


class UserPathTest(unittest.TestCase):

    def test_relative_to_bazel_working_directory(self):
        os.environ["BUILD_WORKING_DIRECTORY"] = "/work/repo"
        try:
            self.assertEqual(ul.user_path("a.elf"), "/work/repo/a.elf")
            self.assertEqual(ul.user_path("/abs/a.elf"), "/abs/a.elf")
        finally:
            del os.environ["BUILD_WORKING_DIRECTORY"]

    def test_plain_run(self):
        os.environ.pop("BUILD_WORKING_DIRECTORY", None)
        self.assertEqual(ul.user_path("a.elf"), "a.elf")


class DescribeProgramTest(unittest.TestCase):

    def test_name_time_and_age(self):
        with tempfile.NamedTemporaryFile(suffix=".elf") as f:
            mtime = os.path.getmtime(f.name)
            when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime))
            name = os.path.basename(f.name)
            for age, ago in ((5, "5 s ago"), (720, "12 min ago"),
                             (5400, "1.5 h ago"), (3 * 86400, "3 days ago")):
                self.assertEqual(
                    ul.describe_program(f.name, now=mtime + age),
                    "%s, built %s (%s)" % (name, when, ago)
                )


class PortTest(unittest.TestCase):

    def test_default_port(self):
        port = ul.default_port()
        self.assertTrue(
            port == ul.BOARD_PORT_FALLBACK or "-if01-port0" in port, port
        )

    def test_missing_port_is_a_loader_error(self):
        with self.assertRaisesRegex(ul.LoaderError,
                                    "can't open /nonexistent/tty: .*"
                                    "Serial ports here: "):
            ul.Port("/nonexistent/tty", ul.DEFAULT_BAUD)


class ElfTest(unittest.TestCase):

    def test_segments(self):
        segs = [(0x0, b"\x13\x00\x00\x00" * 3), (0x00100000, b"data")]
        with tempfile.NamedTemporaryFile(suffix=".elf") as f:
            f.write(make_elf(0x0, segs))
            f.flush()
            entry, got = ul.elf_segments(f.name)
        self.assertEqual(entry, 0x0)
        self.assertEqual(got, segs)

    def test_not_elf(self):
        with tempfile.NamedTemporaryFile() as f:
            f.write(b"not an elf at all")
            f.flush()
            with self.assertRaisesRegex(ul.LoaderError,
                                        "not a little-endian ELF32"):
                ul.elf_segments(f.name)


class LoadTest(unittest.TestCase):

    def test_writes_in_order(self):
        loader = RecordingLoader()
        loads = [(0x0, b"code"), (0xBFFFFFF0, b"batch")]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ul.load(loader, loads)
        self.assertEqual(
            loader.calls, [("connect", ), ("set_baud", ul.DEFAULT_BAUD),
                           ("write", 0x0, b"code"),
                           ("write", 0xBFFFFFF0, b"batch")]
        )
        self.assertIn("DDR calibrated", out.getvalue())

    def test_nothing_to_load(self):
        loader = RecordingLoader(ping_value=0x00010000)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ul.load(loader, [])
        self.assertIn("NOT calibrated", out.getvalue())
        self.assertEqual(loader.calls, [("connect", )])


class MonitorTest(unittest.TestCase):

    def test_expect_split_across_reads(self):
        port = ScriptedPort([b"IMAGE 0\r\nMOBILENET D", b"ONE\r\n", b"late"])
        out = io.StringIO()
        ok, console = ul.monitor(port, 5.0, "MOBILENET DONE", out)
        self.assertTrue(ok)
        self.assertEqual(console, b"IMAGE 0\r\nMOBILENET DONE\r\n")
        self.assertIn("found 'MOBILENET DONE'", out.getvalue())

    def test_returns_whole_console(self):
        # Longer than the old 4096-byte window, to show nothing is dropped.
        chunks = [b"%05d\n" % i for i in range(2000)]
        ok, console = ul.monitor(
            ScriptedPort(chunks), 0.5, "MOBILENET DONE", io.StringIO()
        )
        self.assertFalse(ok)
        self.assertEqual(console, b"".join(chunks))

    def test_no_expect(self):
        ok, console = ul.monitor(
            ScriptedPort([b"hello"]), 0.3, None, io.StringIO()
        )
        self.assertTrue(ok)
        self.assertEqual(console, b"hello")


if __name__ == "__main__":
    unittest.main()
