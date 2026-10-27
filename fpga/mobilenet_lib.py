# Licensed under the Apache License, Version 2.0, see LICENSE for details.
# SPDX-License-Identifier: Apache-2.0
"""Host side of the VCU118 MobileNet run (fpga/sw/mobilenet_vcu118.cc).

Shared by mobilenet_run.py and mobilenet_prep.py: the input format, the batch
layout in DDR, and decoding of the board's console log. Only
preprocess_image() needs Pillow and numpy, and it imports them itself, so
decoding works with a plain python3.

Imported as a top-level module: the scripts put their own directory (fpga/)
on sys.path, so this works the same with and without Bazel.
"""

import ast
import hashlib
import json
import os
import re
import struct
import sys
import time
import zlib

from uart_loader_lib import bundled, user_path  # pylint: disable=unused-import

INPUT_SIZE = 224
# Logs without a "classes:" line come from v1 builds, which had 1000.
NUM_CLASSES = 1000
TOP_K = 5
IMAGE_ADDR = 0xC0000000  # kImageAddr in fpga/sw/mobilenet_vcu118.cc
IMAGE_BYTES = INPUT_SIZE * INPUT_SIZE * 3
# Batch header (mobilenet_vcu118.cc): magic "MNBT", count, image size, 0.
BATCH_HEADER_ADDR = IMAGE_ADDR - 16
BATCH_MAGIC = 0x54424E4D
MAX_IMAGES = 1024

# The labels in a checkout, for plain python3 runs. Under Bazel the binaries
# get them from runfiles instead (--bundled-labels, see bundled()).
REPO_LABELS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "demos",
    "npu_image_classification", "models", "imagenet_labels.txt"
)


def labels_path(args):
    """--labels if given, else the bundled labels, else the checkout's."""
    if args.labels:
        return user_path(args.labels)
    if args.bundled_labels:
        return bundled(args.bundled_labels)
    return REPO_LABELS


def crc32(data):
    # Python 2's zlib.crc32 returned a signed int; the mask forces an unsigned
    # 32-bit value. Python 3 already returns unsigned, so this is a no-op there
    # and is kept only as a harmless guard.
    return zlib.crc32(data) & 0xFFFFFFFF


def preprocess_image(image_path):
    """Same as preprocess_image() in demos/npu_image_classification/run_on_npusim.py."""
    import numpy as np  # pylint: disable=import-outside-toplevel
    from PIL import Image  # pylint: disable=import-outside-toplevel
    img = Image.open(image_path).convert("RGB")
    img = img.resize((INPUT_SIZE, INPUT_SIZE), Image.BILINEAR)
    pixels = np.array(img, dtype=np.int16) - 128
    data = pixels.astype(np.int8).tobytes()
    assert len(data) == IMAGE_BYTES
    return data


def is_prepared(path):
    """True for a .bin file that is already the board's raw input."""
    return path.endswith(".bin") and os.path.getsize(path) == IMAGE_BYTES


def read_input(path):
    """Returns the board input for path: a prepared .bin, or any image."""
    if is_prepared(path):
        with open(path, "rb") as f:
            return f.read()
    return preprocess_image(path)


def expand_images(paths):
    """Directories expand to their files (.bin preferred over images)."""
    out = []
    for path in paths:
        if not os.path.isdir(path):
            out.append(path)
            continue
        files = sorted(
            os.path.join(path, f)
            for f in os.listdir(path)
            if not f.startswith(".") and f != "README.md"
        )
        bins = [f for f in files if f.endswith(".bin")]
        out.extend(bins or files)
    return out


def image_name(path):
    return os.path.splitext(os.path.basename(path))[0]


def batch_header(count):
    return struct.pack("<4I", BATCH_MAGIC, count, IMAGE_BYTES, 0)


def build_batch(blobs):
    """One region for BATCH_HEADER_ADDR: header, then the images back to back."""
    if not 1 <= len(blobs) <= MAX_IMAGES:
        raise ValueError(
            "1 to %d images per run, got %d" % (MAX_IMAGES, len(blobs))
        )
    for n, blob in enumerate(blobs):
        if len(blob) != IMAGE_BYTES:
            raise ValueError(
                "image %d: %d bytes, expected %d" %
                (n, len(blob), IMAGE_BYTES)
            )
    return batch_header(len(blobs)) + b"".join(blobs)


def to_int8(b):
    return b - 256 if b >= 128 else b


FIELD_KEYS = (
    "model", "classes", "main clk MHz", "arena used bytes", "allocate cycles", "vlenb", "images",
    "input crc32", "copy cycles", "invoke cycles", "invoke ms",
    "invoke instret", "output crc32", "total invoke cycles", "total invoke ms"
)


def parse_fields(text):
    fields = {}
    for key in FIELD_KEYS:
        m = re.search(r"^%s: (\S+)" % key, text, re.M)
        if m:
            fields[key] = m.group(1)
    return fields


def num_classes(text):
    """The class count from the log's "classes:" line, else NUM_CLASSES."""
    m = re.search(r"^classes: (\d+)", text, re.M)
    return int(m.group(1)) if m else NUM_CLASSES


def label_offset(labels, classes):
    """Index of class 0 in labels: 1 if the model has no background class.

  The label file has 1001 lines, "background" first. A 1000-class model
  (v1) skips it, a 1001-class model (v2) includes it.
  """
    offset = len(labels) - classes
    if offset not in (0, 1):
        raise ValueError(
            "%d labels don't fit a model with %d classes" %
            (len(labels), classes)
        )
    return offset


def parse_scores(text, classes=NUM_CLASSES):
    """Returns the `classes` scores in text, or None if any are missing."""
    scores = [None] * classes
    for m in re.finditer(r"^OUT ([0-9A-F]{4}) ([0-9A-F]+)\s*$", text, re.M):
        first = int(m.group(1), 16)
        row = bytes.fromhex(m.group(2))
        for i, b in enumerate(row):
            if first + i < classes:
                scores[first + i] = to_int8(b)
    return None if None in scores else scores


def parse_layers(text):
    """Returns the LAYER lines in text as [(index, op, cycles, instret)]."""
    return [(int(m.group(1)), m.group(2), int(m.group(3)), int(m.group(4)))
            for m in re.finditer(
                r"^LAYER (\d+) (\S+) (\d+) (\d+)\s*$", text, re.M
            )]


def split_log(text):
    """Returns (text outside the images, [text of each image])."""
    marks = list(re.finditer(r"^IMAGE (\d+) OF (\d+)\s*$", text, re.M))
    if not marks:  # Log from a single-image build without IMAGE lines.
        return text, [text]
    parts = []
    for n, m in enumerate(marks):
        end = marks[n + 1].start() if n + 1 < len(marks) else len(text)
        parts.append(text[m.end():end])
    # The last image's part also holds the totals; the trailing fields are
    # read from it too (FIELD_KEYS names don't overlap between the two).
    return text[:marks[0].start()] + text[marks[-1].end():], parts


def parse_log(text):
    """Returns (global fields, [(fields, scores or None)] per image, failure)."""
    fail = re.search(r"MOBILENET FAIL: [^\r\n]*", text)
    classes = num_classes(text)
    head, parts = split_log(text)
    sections = [(parse_fields(part), parse_scores(part, classes))
                for part in parts]
    return parse_fields(head), sections, fail


def read_reference(path, classes=NUM_CLASSES):
    with open(path, "rb") as f:
        data = f.read()
    if data.startswith(b"\x93NUMPY"):
        hlen_bytes = 2 if data[6] == 1 else 4
        hlen = int.from_bytes(data[8:8 + hlen_bytes], "little")
        header = ast.literal_eval(
            data[8 + hlen_bytes:8 + hlen_bytes + hlen].decode("latin1")
        )
        if header["descr"] not in ("|i1", "i1"):
            sys.exit("%s: dtype %s, expected int8" % (path, header["descr"]))
        data = data[8 + hlen_bytes + hlen:]
    if len(data) != classes:
        sys.exit("%s: %d scores, expected %d" % (path, len(data), classes))
    return [to_int8(b) for b in data]


def top_k(scores):
    # Same order as the board: highest score first, ties to the lower index.
    return sorted(range(len(scores)), key=lambda i: (-scores[i], i))[:TOP_K]


def compare(scores, reference, labels, offset):
    ref = read_reference(reference, len(scores))
    diffs = [abs(a - b) for a, b in zip(scores, ref)]
    differing = sum(1 for d in diffs if d)
    same_top = set(top_k(scores)) == set(top_k(ref))
    print("  vs reference %s:" % reference)
    print("    byte-exact:      %s" % ("YES" if differing == 0 else "NO"))
    print(
        "    differing:       %d / %d (max abs diff %d)" %
        (differing, len(scores), max(diffs))
    )
    print("    top-%d same set: %s" % (TOP_K, "YES" if same_top else "NO"))
    if not same_top:
        print(
            "    reference top-%d: %s" %
            (TOP_K, ", ".join(labels[i + offset] for i in top_k(ref)))
        )


def decode(
    text, labels_file, reference, names=None, expected_crcs=None, layers=False
):
    """Prints per-image results, a summary and the benchmark.

    Returns False on any problem. layers adds the per-layer table.
    """
    overall, sections, fail = parse_log(text)
    with open(labels_file, encoding="utf-8") as f:
        labels = f.read().strip().splitlines()
    try:
        offset = label_offset(labels, num_classes(text))
    except ValueError as e:
        print("error: %s (%s)" % (e, labels_file))
        return False
    ok = True
    for key in ("model", "classes", "main clk MHz", "arena used bytes",
                "images", "total invoke ms"):
        if key in overall:
            print("%-17s %s" % (key + ":", overall[key]))
    summary = []
    for n, (fields, scores) in enumerate(sections):
        name = names[n] if names and n < len(names) else "image %d" % n
        print("\n--- %d: %s ---" % (n, name))
        if scores is None:
            print("  scores incomplete (cut off?)")
            summary.append(
                (name, "-", "-", fields.get("invoke ms", "-"), "INCOMPLETE")
            )
            ok = False
            continue
        notes = []
        out_crc = crc32(bytes(s & 0xFF for s in scores))
        if "output crc32" in fields and int(fields["output crc32"],
                                            16) != out_crc:
            notes.append("output CRC mismatch (log corrupted?)")
        if expected_crcs and n < len(expected_crcs):
            board = int(fields.get("input crc32", "0"), 16)
            if board != expected_crcs[n]:
                notes.append(
                    "input crc32 0x%08X != expected 0x%08X" %
                    (board, expected_crcs[n])
                )
        print(
            "  invoke cycles: %s (%s ms), input crc32: %s" % (
                fields.get("invoke cycles", "?"), fields.get("invoke ms", "?"),
                fields.get("input crc32", "?")
            )
        )
        for rank, idx in enumerate(top_k(scores), 1):
            print(
                "  %d. %-30s (index %d, score %d)" %
                (rank, labels[idx + offset], idx, scores[idx])
            )
        for note in notes:
            print("  WARNING: " + note)
        if notes:
            ok = False
        if reference and len(sections) == 1:
            compare(scores, reference, labels, offset)
        best = top_k(scores)[0]
        summary.append((
            name, labels[best + offset], str(scores[best]),
            fields.get("invoke ms", "-"), "WARN" if notes else "ok"
        ))
    planned = len(expected_crcs) if expected_crcs else int(
        overall.get("images", len(sections))
    )
    for n in range(len(sections), planned):
        summary.append((
            names[n] if names and n < len(names) else "image %d" % n, "-", "-",
            "-", "NOT RUN"
        ))
        ok = False
    if fail:
        print("\nboard reported: " + fail.group(0))
        ok = False
    elif "MOBILENET DONE" not in text:
        print("\nWARNING: log ends before MOBILENET DONE (timeout or hang?)")
        ok = False
    if len(summary) > 1:
        print(
            "\n%-3s %-16s %-30s %5s %8s  %s" %
            ("#", "image", "top-1", "score", "ms", "check")
        )
        for n, row in enumerate(summary):
            print("%-3d %-16s %-30s %5s %8s  %s" % ((n, ) + row))
    bench = benchmark(text)
    if bench:
        print_benchmark(bench, layers)
    return ok


# Benchmark: the board's mcycle/minstret figures, summarised per inference.
# Cycles per inference doesn't depend on the clock, so it is the number to
# compare between core versions; inferences/s is at the clock the run used.


def _mean(values):
    return float(sum(values)) / len(values)


def _int(fields, key):
    return int(fields[key]) if key in fields else None


def benchmark(text):
    """Returns the benchmark figures of a board log as a dict, or None.

    None if no image has an "invoke cycles" line. Fields the log doesn't have
    (older programs, or LAYER lines in a --config=opt build) are None or empty.
    """
    head, parts = split_log(text)
    overall = parse_fields(head)
    images = []
    for part in parts:
        fields = parse_fields(part)
        if "invoke cycles" in fields:
            images.append((fields, parse_layers(part)))
    if not images:
        return None
    banner = re.search(r"^MOBILENET VCU118 \((.*)\)\s*$", text, re.M)
    mhz = _int(overall, "main clk MHz")
    cycles = [int(f["invoke cycles"]) for f, _ in images]
    instret = [_int(f, "invoke instret") for f, _ in images]
    copies = [_int(f, "copy cycles") for f, _ in images]
    mean_cycles = _mean(cycles)
    bench = {
        "model": overall.get("model"),
        "kernels": banner.group(1) if banner else None,
        "clock_mhz": mhz,
        "images": len(images),
        "arena_bytes": _int(overall, "arena used bytes"),
        "allocate_cycles": _int(overall, "allocate cycles"),
        "vlenb": _int(overall, "vlenb"),
        "cycles_per_inference": {
            "mean": mean_cycles,
            "min": min(cycles),
            "max": max(cycles),
        },
        "instret_per_inference": None,
        "ipc": None,
        "ms_per_inference": None,
        "inferences_per_s": None,
        "copy_cycles": None,
        "copy_bytes_per_cycle": None,
        "per_op": [],
        "layers": [],
        "profiler_overhead_cycles": None,
    }
    if mhz:
        bench["ms_per_inference"] = mean_cycles / (mhz * 1000.0)
        bench["inferences_per_s"] = mhz * 1e6 / mean_cycles
    if None not in instret:
        bench["instret_per_inference"] = _mean(instret)
        bench["ipc"] = _mean(instret) / mean_cycles
    if None not in copies:
        bench["copy_cycles"] = _mean(copies)
        bench["copy_bytes_per_cycle"] = IMAGE_BYTES / _mean(copies)
    # Per-layer means need the same operators in every image.
    shapes = set(tuple((i, op) for i, op, _, _ in l) for _, l in images)
    if len(shapes) == 1 and images[0][1]:
        layers = []
        for n, (index, op, _, _) in enumerate(images[0][1]):
            layers.append({
                "index": index,
                "op": op,
                "cycles": _mean([l[n][2] for _, l in images]),
                "instret": _mean([l[n][3] for _, l in images]),
            })
        bench["layers"] = layers
        per_op = {}
        for layer in layers:
            entry = per_op.setdefault(
                layer["op"], {
                    "op": layer["op"],
                    "count": 0,
                    "cycles": 0.0,
                    "instret": 0.0
                }
            )
            entry["count"] += 1
            entry["cycles"] += layer["cycles"]
            entry["instret"] += layer["instret"]
        for entry in per_op.values():
            entry["percent"] = 100.0 * entry["cycles"] / mean_cycles
        bench["per_op"] = sorted(per_op.values(), key=lambda e: -e["cycles"])
        bench["profiler_overhead_cycles"] = mean_cycles - sum(
            l["cycles"] for l in layers
        )
    return bench


def _num(x):
    return "-" if x is None else "{:,}".format(int(round(x)))


def print_benchmark(bench, layers=False):
    mhz = bench["clock_mhz"]
    print(
        "\n=== benchmark (%s, %s MHz, %d image%s) ===" % (
            bench["kernels"] or "?", mhz or "?", bench["images"],
            "" if bench["images"] == 1 else "s"
        )
    )
    c = bench["cycles_per_inference"]
    print(
        "cycles/inference    %s  (min %s, max %s)" %
        (_num(c["mean"]), _num(c["min"]), _num(c["max"]))
    )
    if bench["inferences_per_s"] is not None:
        print(
            "ms/inference        %.1f  inferences/s %.4f  (at %d MHz)" %
            (bench["ms_per_inference"], bench["inferences_per_s"], mhz)
        )
    if bench["ipc"] is not None:
        print(
            "instret/inference   %s  IPC %.3f" %
            (_num(bench["instret_per_inference"]), bench["ipc"])
        )
    if bench["copy_cycles"] is not None:
        print(
            "input copy (DDR)    %s cycles  (%.3f bytes/cycle)" %
            (_num(bench["copy_cycles"]), bench["copy_bytes_per_cycle"])
        )
    if bench["allocate_cycles"] is not None:
        print("AllocateTensors     %s cycles" % _num(bench["allocate_cycles"]))
    if bench["vlenb"] is not None:
        print("vlenb               %d" % bench["vlenb"])
    if not bench["per_op"]:
        print("(no LAYER lines: no per-operator breakdown)")
        return
    print(
        "\n%-20s %3s %15s %6s %15s %6s" %
        ("op", "n", "cycles", "%", "instret", "IPC")
    )
    for e in bench["per_op"]:
        print(
            "%-20s %3d %15s %6.2f %15s %6.3f" % (
                e["op"], e["count"], _num(e["cycles"]), e["percent"],
                _num(e["instret"]), e["instret"] / e["cycles"]
                if e["cycles"] else 0.0
            )
        )
    print(
        "%-20s %3s %15s  (invoke cycles - sum of layers)" %
        ("profiler overhead", "", _num(bench["profiler_overhead_cycles"]))
    )
    if layers:
        total = c["mean"]
        print(
            "\n%-5s %-20s %15s %6s %15s %6s" %
            ("layer", "op", "cycles", "%", "instret", "IPC")
        )
        for l in bench["layers"]:
            print(
                "%-5d %-20s %15s %6.2f %15s %6.3f" % (
                    l["index"], l["op"], _num(l["cycles"]),
                    100.0 * l["cycles"] / total, _num(l["instret"]),
                    l["instret"] / l["cycles"] if l["cycles"] else 0.0
                )
            )


def program_info(path):
    """Name, build time and sha256 of a program, for the JSON record."""
    with open(path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    return {
        "name": os.path.basename(path),
        "built": time.strftime(
            "%Y-%m-%d %H:%M:%S", time.localtime(os.path.getmtime(path))
        ),
        "sha256": digest,
    }


def write_json(path, bench, tag, program=None, names=None, crcs=None):
    """Saves a run's benchmark for `compare`. Returns the record."""
    record = {
        "tag": tag,
        "date": time.strftime("%Y-%m-%d %H:%M:%S"),
        "program": program,
        "images": [{
            "name": names[n] if names and n < len(names) else None,
            "input_crc32": "0x%08X" % crcs[n] if crcs and n < len(crcs) else
                           None,
        } for n in range(max(len(names or []), len(crcs or [])))],
        "benchmark": bench,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=2)
        f.write("\n")
    return record


def compare_runs(records):
    """Prints runs side by side, the first one being the baseline."""
    tags = [r.get("tag") or "run %d" % n for n, r in enumerate(records)]
    benches = [r["benchmark"] for r in records]
    width = max(16, max(len(t) for t in tags) + 2)

    def row(label, values):
        print(
            "%-22s" % label + "".join(
                ("%" + str(width) + "s") % v for v in values
            )
        )

    def ratio(base, other):
        # Speed-up of `other` over the baseline: >1 is faster.
        if not base or not other:
            return "-"
        return "%.2fx" % (base / other)

    row("", tags)
    # JSONs from before the "model:" line have no model; those were all v1.
    models = [b.get("model") or "?" for b in benches]
    row("model", models)
    row("kernels", [b["kernels"] or "?" for b in benches])
    row("clock MHz", [b["clock_mhz"] or "?" for b in benches])
    row("images", [b["images"] for b in benches])
    row(
        "cycles/inference",
        [_num(b["cycles_per_inference"]["mean"]) for b in benches]
    )
    row(
        "inferences/s", [
            "-" if b["inferences_per_s"] is None else "%.4f" %
            b["inferences_per_s"] for b in benches
        ]
    )
    row(
        "instret/inference",
        [_num(b["instret_per_inference"]) for b in benches]
    )
    row(
        "IPC",
        ["-" if b["ipc"] is None else "%.3f" % b["ipc"] for b in benches]
    )
    row("input copy cycles", [_num(b["copy_cycles"]) for b in benches])
    ops = []
    for b in benches:
        for e in b["per_op"]:
            if e["op"] not in ops:
                ops.append(e["op"])
    per_op = [dict((e["op"], e) for e in b["per_op"]) for b in benches]

    def op_cycles(n, op):
        return per_op[n][op]["cycles"] if op in per_op[n] else None

    for op in ops:
        row(op, [_num(op_cycles(n, op)) for n in range(len(benches))])

    base = benches[0]
    print("\nspeed-up vs %s (cycles; >1 is faster):" % tags[0])
    row("", tags)
    row(
        "invoke", [
            ratio(
                base["cycles_per_inference"]["mean"],
                b["cycles_per_inference"]["mean"]
            ) for b in benches
        ]
    )
    row(
        "wall clock (inf/s)", [
            ratio(b["inferences_per_s"], base["inferences_per_s"])
            for b in benches
        ]
    )
    row(
        "input copy",
        [ratio(base["copy_cycles"], b["copy_cycles"]) for b in benches]
    )
    for op in ops:
        row(
            op, [
                ratio(op_cycles(0, op), op_cycles(n, op))
                for n in range(len(benches))
            ]
        )

    notes = []
    if len(set(models)) > 1:
        notes.append("the runs used different models")
    crcs = [
        tuple(i.get("input_crc32") for i in r.get("images", []))
        for r in records
    ]
    if len(set(crcs)) > 1:
        notes.append("the runs used different images")
    programs = [(r.get("program") or {}).get("sha256") for r in records]
    if len(set(programs)) > 1:
        notes.append("the runs used different programs (ELF sha256)")
    for note in notes:
        print("note: " + note)
    return notes
