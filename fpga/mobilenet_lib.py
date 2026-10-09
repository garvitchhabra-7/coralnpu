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
import os
import re
import struct
import sys
import zlib

from uart_loader_lib import bundled, user_path  # pylint: disable=unused-import

INPUT_SIZE = 224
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
    "main clk MHz", "arena used bytes", "images", "input crc32",
    "invoke cycles", "invoke ms", "output crc32", "total invoke ms"
)


def parse_fields(text):
    fields = {}
    for key in FIELD_KEYS:
        m = re.search(r"^%s: (\S+)" % key, text, re.M)
        if m:
            fields[key] = m.group(1)
    return fields


def parse_scores(text):
    """Returns the 1000 scores in text, or None if any are missing."""
    scores = [None] * NUM_CLASSES
    for m in re.finditer(r"^OUT ([0-9A-F]{4}) ([0-9A-F]+)\s*$", text, re.M):
        first = int(m.group(1), 16)
        row = bytes.fromhex(m.group(2))
        for i, b in enumerate(row):
            if first + i < NUM_CLASSES:
                scores[first + i] = to_int8(b)
    return None if None in scores else scores


def parse_log(text):
    """Returns (global fields, [(fields, scores or None)] per image, failure)."""
    fail = re.search(r"MOBILENET FAIL: [^\r\n]*", text)
    marks = list(re.finditer(r"^IMAGE (\d+) OF (\d+)\s*$", text, re.M))
    if not marks:  # Log from a single-image build without IMAGE lines.
        return parse_fields(text), [(parse_fields(text), parse_scores(text))
                                    ], fail
    sections = []
    for n, m in enumerate(marks):
        end = marks[n + 1].start() if n + 1 < len(marks) else len(text)
        part = text[m.end():end]
        sections.append((parse_fields(part), parse_scores(part)))
    return parse_fields(text[:marks[0].start()] + text[marks[-1].end():]), \
        sections, fail


def read_reference(path):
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
    if len(data) != NUM_CLASSES:
        sys.exit("%s: %d scores, expected %d" % (path, len(data), NUM_CLASSES))
    return [to_int8(b) for b in data]


def top_k(scores):
    # Same order as the board: highest score first, ties to the lower index.
    return sorted(range(NUM_CLASSES), key=lambda i: (-scores[i], i))[:TOP_K]


def compare(scores, reference, labels):
    ref = read_reference(reference)
    diffs = [abs(a - b) for a, b in zip(scores, ref)]
    differing = sum(1 for d in diffs if d)
    same_top = set(top_k(scores)) == set(top_k(ref))
    print("  vs reference %s:" % reference)
    print("    byte-exact:      %s" % ("YES" if differing == 0 else "NO"))
    print(
        "    differing:       %d / %d (max abs diff %d)" %
        (differing, NUM_CLASSES, max(diffs))
    )
    print("    top-%d same set: %s" % (TOP_K, "YES" if same_top else "NO"))
    if not same_top:
        print(
            "    reference top-%d: %s" %
            (TOP_K, ", ".join(labels[i + 1] for i in top_k(ref)))
        )


def decode(text, labels_file, reference, names=None, expected_crcs=None):
    """Prints per-image results and a summary; returns False on any problem."""
    overall, sections, fail = parse_log(text)
    with open(labels_file, encoding="utf-8") as f:
        labels = f.read().strip().splitlines()
    ok = True
    for key in ("main clk MHz", "arena used bytes", "images",
                "total invoke ms"):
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
            "  invoke ms: %s, input crc32: %s" %
            (fields.get("invoke ms", "?"), fields.get("input crc32", "?"))
        )
        for rank, idx in enumerate(top_k(scores), 1):
            # labels[0] is "background": the model's classes are offset by one.
            print(
                "  %d. %-30s (index %d, score %d)" %
                (rank, labels[idx + 1], idx, scores[idx])
            )
        for note in notes:
            print("  WARNING: " + note)
        if notes:
            ok = False
        if reference and len(sections) == 1:
            compare(scores, reference, labels)
        best = top_k(scores)[0]
        summary.append((
            name, labels[best + 1], str(scores[best]),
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
    return ok
