# Licensed under the Apache License, Version 2.0, see LICENSE for details.
# SPDX-License-Identifier: Apache-2.0
"""Tests for mobilenet_lib: decoding board logs, the batch layout, inputs,
the benchmark figures and compare.

mobilenet_batch2.log and mobilenet_single.log are cut from real board runs;
the broken variants are made from them here. mobilenet_bench2.log is
mobilenet_batch2.log with the benchmark lines (allocate/copy cycles, instret,
LAYER) added by hand, in the format the board program prints them; the layer
figures are made up, but add up to each image's invoke cycles minus a few
thousand cycles of profiler overhead.

mobilenet_v2_parrot.log is a real board run of the v2 build (RVV depthwise,
reference conv) on parrot.jpg, 2026-10-27: 1001 scores, top-1 index 89,
"macaw" (no label offset for 1001 classes).
"""

import contextlib
import io
import json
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
BENCH = testdata("mobilenet_bench2.log")  # BATCH plus benchmark lines.
V2 = testdata("mobilenet_v2_parrot.log")  # v2 on the board, 1001 classes.
BIRD_CRC, CAT_CRC = 0xF6FBA3F0, 0x117BCF40
CYCLES = (859373201, 859394224)  # invoke cycles of the two images.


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
    rows = []
    for line in lines[start + 1:]:
        if not line.strip():  # The benchmark follows after a blank line.
            break
        rows.append(line.split())
    return rows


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


class ClassesTest(unittest.TestCase):
    """MobileNet v2: 1001 classes from the log, no label offset."""

    def test_old_logs_have_1000(self):
        self.assertEqual(mn.num_classes(BATCH), 1000)
        self.assertEqual(mn.num_classes(SINGLE), 1000)

    def test_v2_log(self):
        self.assertEqual(mn.num_classes(V2), 1001)
        overall, sections, fail = mn.parse_log(V2)
        self.assertIsNone(fail)
        self.assertEqual(overall["model"], "mobilenet_v2_1.0_224_int8")
        fields, scores = sections[0]
        self.assertEqual(len(scores), 1001)
        self.assertEqual(scores[1000], -128)  # The last, short OUT line.
        self.assertEqual(
            mn.crc32(bytes(s & 0xFF for s in scores)),
            int(fields["output crc32"], 16)
        )
        self.assertEqual(mn.top_k(scores), [89, 91, 93, 0, 1])

    def test_decode_v2(self):
        ok, out = decode(V2)
        self.assertTrue(ok, out)
        self.assertIn("1. macaw ", out)
        self.assertIn("2. lorikeet ", out)
        self.assertIn("classes:          1001", out)

    def test_label_offset(self):
        labels_1001 = ["background"] + ["c%d" % i for i in range(1000)]
        self.assertEqual(mn.label_offset(labels_1001, 1000), 1)
        self.assertEqual(mn.label_offset(labels_1001, 1001), 0)
        with self.assertRaisesRegex(ValueError, "1001 labels"):
            mn.label_offset(labels_1001, 10)

    def test_wrong_labels_fail_decode(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "labels.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write("a\nb\n")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                ok = mn.decode(V2, path, None)
        self.assertFalse(ok)
        self.assertIn(
            "2 labels don't fit a model with 1001 classes", out.getvalue()
        )

    def test_reference_with_1001_scores(self):
        _, sections, _ = mn.parse_log(V2)
        scores = sections[0][1]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "ref.bin")
            with open(path, "wb") as f:
                f.write(bytes(s & 0xFF for s in scores))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                ok = mn.decode(V2, labels(), path)
        self.assertTrue(ok)
        self.assertIn("byte-exact:      YES", out.getvalue())
        self.assertIn("differing:       0 / 1001", out.getvalue())

    def test_benchmark_has_model(self):
        self.assertEqual(
            mn.benchmark(V2)["model"], "mobilenet_v2_1.0_224_int8"
        )
        self.assertEqual(
            mn.benchmark(V2)["kernels"], "RVV depthwise, reference conv"
        )
        self.assertIsNone(mn.benchmark(BENCH)["model"])  # Before the line.

    def test_compare_warns_on_different_models(self):
        v1 = {"tag": "v1", "benchmark": mn.benchmark(BENCH)}
        v2 = {"tag": "v2", "benchmark": mn.benchmark(V2)}
        with contextlib.redirect_stdout(io.StringIO()):
            notes = mn.compare_runs([v1, v2])
        self.assertIn("the runs used different models", notes)


class BenchmarkTest(unittest.TestCase):

    def test_full_log(self):
        b = mn.benchmark(BENCH)
        mean = sum(CYCLES) / 2.0
        self.assertEqual(b["kernels"], "RVV kernels")
        self.assertEqual(b["clock_mhz"], 35)
        self.assertEqual(b["images"], 2)
        self.assertEqual(b["arena_bytes"], 1139692)
        self.assertEqual(b["allocate_cycles"], 1834201)
        self.assertEqual(b["vlenb"], 16)
        self.assertEqual(
            b["cycles_per_inference"], {
                "mean": mean,
                "min": CYCLES[0],
                "max": CYCLES[1]
            }
        )
        self.assertAlmostEqual(b["inferences_per_s"], 35e6 / mean)
        self.assertAlmostEqual(b["ms_per_inference"], mean / 35000.0)
        self.assertAlmostEqual(b["ipc"], b["instret_per_inference"] / mean)
        self.assertAlmostEqual(b["copy_cycles"], 1205319.5)
        self.assertAlmostEqual(
            b["copy_bytes_per_cycle"], mn.IMAGE_BYTES / 1205319.5
        )
        self.assertEqual(len(b["layers"]), 31)
        self.assertEqual(b["layers"][0]["op"], "CONV_2D")
        ops = dict((e["op"], e) for e in b["per_op"])
        self.assertEqual(ops["CONV_2D"]["count"], 15)
        self.assertEqual(ops["DEPTHWISE_CONV_2D"]["count"], 13)
        self.assertEqual(b["per_op"][0]["op"], "CONV_2D")  # Most cycles first.
        self.assertAlmostEqual(b["profiler_overhead_cycles"], 4123.5)
        self.assertAlmostEqual(
            sum(e["percent"] for e in b["per_op"]),
            100.0 * (mean - 4123.5) / mean
        )

    def test_parse_layers(self):
        _, parts = mn.split_log(BENCH)
        layers = mn.parse_layers(parts[1])
        self.assertEqual(len(layers), 31)
        self.assertEqual(layers[-1][:2], (30, "SOFTMAX"))
        self.assertEqual(sum(l[2] for l in layers), CYCLES[1] - 4124)

    def test_old_log(self):
        # Before the benchmark lines: cycles and inferences/s only.
        b = mn.benchmark(BATCH)
        self.assertEqual(b["cycles_per_inference"]["min"], CYCLES[0])
        self.assertIsNotNone(b["inferences_per_s"])
        self.assertIsNone(b["ipc"])
        self.assertIsNone(b["copy_cycles"])
        self.assertEqual(b["per_op"], [])
        ok, out = decode(BATCH, ["bird", "cat"], [BIRD_CRC, CAT_CRC])
        self.assertTrue(ok, out)
        self.assertIn("=== benchmark (RVV kernels, 35 MHz, 2 images) ===", out)
        self.assertIn("no per-operator breakdown", out)

    def test_single_image_log(self):
        b = mn.benchmark(SINGLE)
        self.assertEqual(b["images"], 1)
        self.assertEqual(b["cycles_per_inference"]["mean"], 859393952)

    def test_no_layer_lines(self):
        # A --config=opt build: TFLM doesn't call the profiler.
        text = "\r\n".join(
            l for l in BENCH.split("\r\n") if not l.startswith("LAYER ")
        )
        b = mn.benchmark(text)
        self.assertIsNotNone(b["ipc"])
        self.assertEqual(b["layers"], [])
        self.assertIsNone(b["profiler_overhead_cycles"])

    def test_no_cycles(self):
        self.assertIsNone(mn.benchmark("MOBILENET FAIL: Invoke\r\n"))

    def test_decode_prints_benchmark(self):
        ok, out = decode(BENCH, ["bird", "cat"], [BIRD_CRC, CAT_CRC])
        self.assertTrue(ok, out)
        self.assertEqual(summary_rows(out)[0][-1], "ok")
        self.assertIn("invoke cycles: 859373201 (24553 ms)", out)
        self.assertIn("cycles/inference    859,383,712", out)
        self.assertIn("DEPTHWISE_CONV_2D", out)
        self.assertNotIn("layer op", out)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            mn.decode(BENCH, labels(), None, layers=True)
        self.assertRegex(out.getvalue(), r"\n30 +SOFTMAX +1,062,084 ")

    def test_json_and_compare(self):
        fast = mn.benchmark(BENCH)
        slow = json.loads(json.dumps(fast))
        slow["cycles_per_inference"]["mean"] *= 4
        slow["inferences_per_s"] /= 4
        for e in slow["per_op"]:
            e["cycles"] *= 2
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "fast.json")
            mn.write_json(
                path, fast, "fast", {"sha256": "aa"}, ["bird", "cat"],
                [BIRD_CRC, CAT_CRC]
            )
            with open(path, encoding="utf-8") as f:
                record = json.load(f)
        self.assertEqual(record["tag"], "fast")
        self.assertEqual(record["benchmark"], json.loads(json.dumps(fast)))
        self.assertEqual(
            record["images"][1], {
                "name": "cat",
                "input_crc32": "0x117BCF40"
            }
        )
        other = dict(record, tag="slow", benchmark=slow)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            notes = mn.compare_runs([record, other])
        self.assertEqual(notes, [])
        lines = out.getvalue().splitlines()
        invoke = next(l for l in lines if l.startswith("invoke"))
        self.assertEqual(invoke.split()[1:], ["1.00x", "0.25x"])
        wall = next(l for l in lines if l.startswith("wall clock"))
        self.assertEqual(wall.split()[-1], "0.25x")
        conv = [l for l in lines if l.startswith("CONV_2D")][-1]
        self.assertEqual(conv.split()[1:], ["1.00x", "0.50x"])

        other["program"] = {"sha256": "bb"}
        other["images"] = other["images"][:1]
        with contextlib.redirect_stdout(io.StringIO()):
            notes = mn.compare_runs([record, other])
        self.assertEqual(
            notes, [
                "the runs used different images",
                "the runs used different programs (ELF sha256)"
            ]
        )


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
