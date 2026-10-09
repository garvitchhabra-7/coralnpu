#!/usr/bin/env python3
# Copyright 2026 Google LLC
# Licensed under the Apache License, Version 2.0, see LICENSE for details.
# SPDX-License-Identifier: Apache-2.0
"""Host side of the VCU118 MobileNet run (fpga/sw/mobilenet_vcu118.cc).

run: everything in one go. Preprocesses the images (any size or format
Pillow reads; resized to 224x224), loads the newest mobilenet_vcu118.elf and
all images in one upload (batch header + images back to back in DDR), shows
the console, then decodes each image's result and prints a summary. If this
python3 has no Pillow/numpy, preprocessing runs in Nix's python3.

  python3 fpga/mobilenet_prep.py run path/to/cat.jpg [--log run.log]
  python3 fpga/mobilenet_prep.py run fpga/mobilenet_images/bin   # all 12

prep: turns an image into the raw int8 input the board program reads from
DDR, and prints its CRC32 (the program prints the same value as
"input crc32"). Needs Pillow and numpy, e.g. from the demos' environment:

  python3 fpga/mobilenet_prep.py prep \\
      demos/image_classification/test_images/grace_hopper.jpg \\
      -o grace_hopper.bin

decode: reads a console log of the run and prints the top-5 with labels.
With --reference (last_output.npy from demos/image_classification/classify.py,
or a raw 1000-byte int8 file), compares all 1000 scores. Stdlib only, so the
host's python3 can run it:

  python3 fpga/uart_loader.py --elf .../mobilenet_vcu118.elf \\
      --data grace_hopper.bin@0xC0000000 --expect "MOBILENET DONE" \\
      --monitor 120 | tee mobilenet.log
  python3 fpga/mobilenet_prep.py decode mobilenet.log \\
      --reference last_output.npy
"""

import argparse
import ast
import glob
import os
import re
import struct
import subprocess
import sys
import tempfile
import zlib

INPUT_SIZE = 224
NUM_CLASSES = 1000
TOP_K = 5
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_LABELS = os.path.join(REPO, "demos", "image_classification", "models",
                              "imagenet_labels.txt")
IMAGE_ADDR = 0xC0000000  # kImageAddr in fpga/sw/mobilenet_vcu118.cc
IMAGE_BYTES = INPUT_SIZE * INPUT_SIZE * 3
# Batch header (mobilenet_vcu118.cc): magic "MNBT", count, image size, 0.
BATCH_HEADER_ADDR = IMAGE_ADDR - 16
BATCH_MAGIC = 0x54424E4D
MAX_IMAGES = 1024
# Python with Pillow and numpy from Nix, for hosts whose python3 has neither.
NIX_PYTHON_EXPR = ('with import (builtins.getFlake "nixpkgs") {}; '
                   'python3.withPackages (p: [p.pillow p.numpy])')


def preprocess_image(image_path):
  """Same as preprocess_image() in demos/npu_image_classification/run_on_npusim.py."""
  import numpy as np  # pylint: disable=import-outside-toplevel
  from PIL import Image  # pylint: disable=import-outside-toplevel
  img = Image.open(image_path).convert("RGB")
  img = img.resize((INPUT_SIZE, INPUT_SIZE), Image.BILINEAR)
  pixels = np.array(img, dtype=np.int16) - 128
  return pixels.astype(np.int8).flatten()


def cmd_prep(args):
  data = preprocess_image(args.image).tobytes()
  assert len(data) == IMAGE_BYTES
  with open(args.output, "wb") as f:
    f.write(data)
  print("wrote %s: %d bytes, crc32 0x%08X" %
        (args.output, len(data), zlib.crc32(data) & 0xFFFFFFFF))


def prep_to_file(image, output):
  """Runs prep in this Python if it has Pillow, otherwise in Nix's."""
  try:
    import numpy  # pylint: disable=import-outside-toplevel,unused-import
    import PIL  # pylint: disable=import-outside-toplevel,unused-import
    python = [sys.executable]
  except ImportError:
    print("no Pillow/numpy here, preprocessing with Nix's python3", flush=True)
    python = ["nix", "shell", "--impure", "--expr", NIX_PYTHON_EXPR, "-c",
              "python3"]
  subprocess.check_call(python +
                        [os.path.abspath(__file__), "prep", image, "-o", output])


def find_elf(name):
  elfs = glob.glob(os.path.join(REPO, "bazel-out", "*", "bin", "fpga",
                                name + ".elf"))
  if not elfs:
    sys.exit("no %s.elf under bazel-out; build //fpga:%s or pass --elf" %
             (name, name))
  return max(elfs, key=os.path.getmtime)


def expand_images(paths):
  """Directories expand to their files (.bin preferred over images)."""
  out = []
  for path in paths:
    if not os.path.isdir(path):
      out.append(path)
      continue
    files = sorted(os.path.join(path, f) for f in os.listdir(path)
                   if not f.startswith(".") and f != "README.md")
    bins = [f for f in files if f.endswith(".bin")]
    out.extend(bins or files)
  return out


def batch_header(count):
  return struct.pack("<4I", BATCH_MAGIC, count, IMAGE_BYTES, 0)


def cmd_run(args):
  elf = args.elf or find_elf("mobilenet_vcu118_scalar"
                             if args.scalar else "mobilenet_vcu118")
  images = expand_images(args.images)
  if args.reference and len(images) != 1:
    sys.exit("--reference needs exactly one image")
  if len(images) > MAX_IMAGES:
    sys.exit("at most %d images per run" % MAX_IMAGES)
  names = [os.path.splitext(os.path.basename(i))[0] for i in images]
  monitor = args.monitor or 120.0 + 30.0 * len(images)
  print("program: %s" % elf, flush=True)
  with tempfile.TemporaryDirectory() as tmp:
    blobs = []
    for n, image in enumerate(images):
      if os.path.getsize(image) != IMAGE_BYTES or not image.endswith(".bin"):
        prepped = os.path.join(tmp, "%d.bin" % n)
        prep_to_file(image, prepped)
        image = prepped
      with open(image, "rb") as f:
        blobs.append(f.read())
    expected = [zlib.crc32(b) & 0xFFFFFFFF for b in blobs]
    for n, name in enumerate(names):
      print("image %d: %-16s input crc32 0x%08X" % (n, name, expected[n]))
    # One region: header just below IMAGE_ADDR, images back to back after it.
    batch = os.path.join(tmp, "batch.bin")
    with open(batch, "wb") as f:
      f.write(batch_header(len(blobs)) + b"".join(blobs))
    sys.stdout.flush()
    cmd = [sys.executable, "-u", os.path.join(REPO, "fpga", "uart_loader.py"),
           "--port", args.port, "--elf", elf,
           "--data", "%s@0x%08x" % (batch, BATCH_HEADER_ADDR),
           "--expect", "MOBILENET DONE", "--monitor", str(monitor)]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    chunks = []
    # Pass output through as it arrives: the loader's progress counter
    # rewrites one line with "\r" and would be held back by readline().
    while True:
      chunk = os.read(proc.stdout.fileno(), 4096)
      if not chunk:
        break
      sys.stdout.write(chunk.decode("ascii", "replace"))
      sys.stdout.flush()
      chunks.append(chunk)
    rc = proc.wait()
  text = b"".join(chunks).decode("ascii", "replace")
  if args.log:
    with open(args.log, "w") as f:
      f.write(text)
  print("\n" + "=" * 60)
  ok = decode(text, args.labels, args.reference, names, expected)
  if rc != 0:
    sys.exit("uart_loader.py exited with %d" % rc)
  if not ok:
    sys.exit(1)


def to_int8(b):
  return b - 256 if b >= 128 else b


FIELD_KEYS = ("main clk MHz", "arena used bytes", "images", "input crc32",
              "invoke cycles", "invoke ms", "output crc32", "total invoke ms")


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
    return parse_fields(text), [(parse_fields(text), parse_scores(text))], fail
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
    header = ast.literal_eval(data[8 + hlen_bytes:8 + hlen_bytes +
                                   hlen].decode("latin1"))
    if header["descr"] not in ("|i1", "i1"):
      sys.exit("%s: dtype %s, expected int8" % (path, header["descr"]))
    data = data[8 + hlen_bytes + hlen:]
  if len(data) != NUM_CLASSES:
    sys.exit("%s: %d scores, expected %d" % (path, len(data), NUM_CLASSES))
  return [to_int8(b) for b in data]


def top_k(scores):
  # Same order as the board: highest score first, ties to the lower index.
  return sorted(range(NUM_CLASSES), key=lambda i: (-scores[i], i))[:TOP_K]


def cmd_decode(args):
  with open(args.log, "rb") as f:
    ok = decode(f.read().decode("ascii", "replace"), args.labels,
                args.reference)
  sys.exit(0 if ok else 1)


def compare(scores, reference, labels):
  ref = read_reference(reference)
  diffs = [abs(a - b) for a, b in zip(scores, ref)]
  differing = sum(1 for d in diffs if d)
  same_top = set(top_k(scores)) == set(top_k(ref))
  print("  vs reference %s:" % reference)
  print("    byte-exact:      %s" % ("YES" if differing == 0 else "NO"))
  print("    differing:       %d / %d (max abs diff %d)" %
        (differing, NUM_CLASSES, max(diffs)))
  print("    top-%d same set: %s" % (TOP_K, "YES" if same_top else "NO"))
  if not same_top:
    print("    reference top-%d: %s" %
          (TOP_K, ", ".join(labels[i + 1] for i in top_k(ref))))


def decode(text, labels_path, reference, names=None, expected_crcs=None):
  """Prints per-image results and a summary; returns False on any problem."""
  overall, sections, fail = parse_log(text)
  with open(labels_path) as f:
    labels = f.read().strip().splitlines()
  ok = True
  for key in ("main clk MHz", "arena used bytes", "images", "total invoke ms"):
    if key in overall:
      print("%-17s %s" % (key + ":", overall[key]))
  summary = []
  for n, (fields, scores) in enumerate(sections):
    name = names[n] if names and n < len(names) else "image %d" % n
    print("\n--- %d: %s ---" % (n, name))
    if scores is None:
      print("  scores incomplete (cut off?)")
      summary.append((name, "-", "-", fields.get("invoke ms", "-"), "INCOMPLETE"))
      ok = False
      continue
    notes = []
    out_crc = zlib.crc32(bytes(s & 0xFF for s in scores)) & 0xFFFFFFFF
    if "output crc32" in fields and int(fields["output crc32"], 16) != out_crc:
      notes.append("output CRC mismatch (log corrupted?)")
    if expected_crcs and n < len(expected_crcs):
      board = int(fields.get("input crc32", "0"), 16)
      if board != expected_crcs[n]:
        notes.append("input crc32 0x%08X != expected 0x%08X" %
                     (board, expected_crcs[n]))
    print("  invoke ms: %s, input crc32: %s" %
          (fields.get("invoke ms", "?"), fields.get("input crc32", "?")))
    for rank, idx in enumerate(top_k(scores), 1):
      # labels[0] is "background": the model's classes are offset by one.
      print("  %d. %-30s (index %d, score %d)" %
            (rank, labels[idx + 1], idx, scores[idx]))
    for note in notes:
      print("  WARNING: " + note)
    if notes:
      ok = False
    if reference and len(sections) == 1:
      compare(scores, reference, labels)
    best = top_k(scores)[0]
    summary.append((name, labels[best + 1], str(scores[best]),
                    fields.get("invoke ms", "-"),
                    "WARN" if notes else "ok"))
  planned = len(expected_crcs) if expected_crcs else int(
      overall.get("images", len(sections)))
  for n in range(len(sections), planned):
    summary.append((names[n] if names and n < len(names) else "image %d" % n,
                    "-", "-", "-", "NOT RUN"))
    ok = False
  if fail:
    print("\nboard reported: " + fail.group(0))
    ok = False
  elif "MOBILENET DONE" not in text:
    print("\nWARNING: log ends before MOBILENET DONE (timeout or hang?)")
    ok = False
  if len(summary) > 1:
    print("\n%-3s %-16s %-30s %5s %8s  %s" %
          ("#", "image", "top-1", "score", "ms", "check"))
    for n, row in enumerate(summary):
      print("%-3d %-16s %-30s %5s %8s  %s" % ((n,) + row))
  return ok


def main():
  parser = argparse.ArgumentParser(
      description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  sub = parser.add_subparsers(dest="cmd")
  prep = sub.add_parser("prep", help="image -> raw int8 input file")
  prep.add_argument("image")
  prep.add_argument("-o", "--output", required=True)
  decode = sub.add_parser("decode", help="console log -> top-5 and comparison")
  decode.add_argument("log")
  decode.add_argument("--labels", default=DEFAULT_LABELS)
  decode.add_argument("--reference",
                      help="last_output.npy from classify.py, or raw int8")
  run = sub.add_parser("run",
                       help="prep (if needed), load, run on the board, decode")
  run.add_argument("images", nargs="+",
                   help="images Pillow reads and/or prepared .bin files, or "
                   "directories of them; all run in one load")
  run.add_argument("--elf", help="default: newest mobilenet_vcu118.elf "
                   "under bazel-out")
  run.add_argument("--scalar", action="store_true",
                   help="use mobilenet_vcu118_scalar.elf")
  run.add_argument("--port", default="/dev/ttyUSB4")
  run.add_argument("--monitor", type=float,
                   help="seconds to wait for MOBILENET DONE after GO "
                   "(default 120 + 30 per image)")
  run.add_argument("--log", help="also save the console output here")
  run.add_argument("--labels", default=DEFAULT_LABELS)
  run.add_argument("--reference",
                   help="last_output.npy from classify.py, or raw int8")
  args = parser.parse_args()
  if args.cmd == "prep":
    cmd_prep(args)
  elif args.cmd == "run":
    cmd_run(args)
  elif args.cmd == "decode":
    cmd_decode(args)
  else:
    parser.print_help()
    sys.exit(2)


if __name__ == "__main__":
  main()
