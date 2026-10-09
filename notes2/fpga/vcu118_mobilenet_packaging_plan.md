# VCU118 MobileNet — Packaging the Host Tools (Handoff)

Written 2026-10-09 for the agent picking this up. The MobileNet flow works on the board; this task
is to repackage its host-side Python so it no longer depends on loose files and path guessing, and
to wrap the work up (tests, tidy-up, docs, commits). Nothing in here has been started.

Read first:
- `notes2/fpga/vcu118_mobilenet.md`: how the flow works today (commands, batch layout, output
  format, checks). **This is the behaviour to keep.**
- `notes2/fpga/vcu118_uart_loader.md`: the UART loader protocol and its board side.
- "Working rules" in `notes2/fpga/vcu118_uart_ila_debug.md`.

## Working rules (short version)

- **Don't run Bazel, Vivado or touch the board yourself.** Prepare the changes and give the user
  the commands. The user runs them and reports back.
- RISC-V/Verilator Bazel builds run **inside the FHS shell** (`nix develop`); Vivado outside it.
  `bazelisk shutdown` when switching.
- **Commit messages: no links of any kind** (no `Claude-Session: https://...`, no URLs).
  `Co-Authored-By:` is fine.
- 115200 baud stays the default for the UART loader (user preference).
- The user prefers Markdown over HTML for notes and reports.
- No bitstream rebuild is needed or wanted for this task. It's all host software plus the
  already-built `mobilenet_vcu118.elf`.

## Decisions (user, 2026-10-09, after the handoff)

These override anything below that says otherwise.

- **Drop Python 3.6.** New rule: `uart_loader_lib`, `uart_loader.py` and the decode code are
  **stdlib-only and run on any current `python3`** (e.g. `/usr/bin/python3.11`), no 3.6 workarounds.
  Anything that needs Pillow/numpy runs **only through Bazel** (hermetic Python 3.11.6, Pillow
  12.1.0, numpy 2.3.4). No uv/Nix environment alongside it, because a second lock
  file would drift and give different `.bin` files. The Nix fallback goes away.
- **Why:** output differences come from Pillow/libjpeg-turbo (JPEG decode, resize), not from the
  Python version. Today's fallback used `getFlake "nixpkgs"` (registry, unpinned), so the committed
  `.bin` files came from an unrecorded Pillow. From now on, CRC32 goldens in a `py_test` catch any
  change.
- **Images out of git, untracked only** (`git rm --cached`, no history rewrite; they stay in
  `ea5af519` / `378d5a66` on `origin/study`). `fpga/mobilenet_images/{jpg,bin}/` are in
  `.gitignore`; `fpga/mobilenet_images/.gitattributes` is gone.
- **Revised (user, later on 2026-10-09): only JPEG samples, no conversion, no genrule, no bundled
  default set.** `MODULE.bazel` has 7 `http_file`s (the 4 TF images and Coral `parrot`, `hot_dog`,
  `owl`, Coral pinned to commit `104342d2`); `bazel run //fpga:fetch_mobilenet_images` copies them
  to `fpga/mobilenet_images/jpg/`, and `mobilenet_run` takes that directory (or any). The 5
  BMP-sourced images are dropped. The 7 downloads are byte-identical to the previously committed
  JPEGs, so their input CRC32s are unchanged (checked with Pillow 12.1.0); the README lists them.
- **Python style:** 4-space indent per the repo's `.style.yapf` (not 2-space as written below).
  Format with `nix shell nixpkgs#python3Packages.yapf -c yapf -i <files>`.
- **Arena shrink: not now.** Skip task 6's first bullet.
- **Binaries:** `mobilenet_run` (+ `_scalar`) and `mobilenet_prep` with `prep`/`decode`.

## Progress

- **Step 1 done** (2026-10-09): `uart_loader_lib.py` + thin `uart_loader.py`, `:uart_loader_lib_test`
  (11 tests). User ran the test and `bazel run //fpga:uart_loader -- --help`: both OK.
- **Step 2 done, pending user's Bazel run** (2026-10-09): `mobilenet_lib.py`, `mobilenet_run.py`,
  `mobilenet_prep.py` (`prep`/`decode`), BUILD targets. Decode output is byte-identical to the
  old code on three real board logs; the whole runner passed against a pty model of the loader
  replaying the 12-image log. Pillow 12.1.0 (Bazel's wheel) gives byte-identical `.bin` for all 12
  stored JPEGs. Batch log (`--log`) now holds only the board console, not the loader's progress.
- **Follow-ups** (2026-10-09): bundled files are found with `$(rlocationpath)` + the runfiles
  library (`uart_loader_lib.bundled()`), not a path computed from `__file__`; the runner prints
  the real `bazel-out` path of the ELF. `uart_loader.py` resolves `--elf`/`--data` against
  `BUILD_WORKING_DIRECTORY`. New `//fpga:uart_loader_hello_run` (bundled hello ELF, `--expect=PASS`).
  All scripts import the libraries as top-level modules after putting `fpga/` on `sys.path`.
- **Step 3 replaced** by the revised image decision above (7 JPEG `http_file`s +
  `//fpga:fetch_mobilenet_images`).
- **Step 4 done, pending user's `bazel test`** (2026-10-09): `:uart_loader_lib_test` (14),
  `:mobilenet_lib_test` (13: decode normal / cut off / not run / wrong input CRC / garbled scores /
  `MOBILENET FAIL` / single-image log, batch layout, inputs), `:mobilenet_run_test` (4: board
  sequence, no DONE, `LoaderError`, bad address before touching the board),
  `:mobilenet_samples_test` (README CRC32s of the 7 samples with the pinned Pillow; fails if a sample
  changes, checked by swapping one). Fakes in `fpga/loader_fakes.py` (testonly); logs in
  `fpga/testdata/` (8 KB, cut from the 2026-10-09 board runs). All pass with python3.11 outside
  Bazel.
- **Step 5:** the user ran some board tests with the new targets (2026-10-09) and said to move on;
  which ones and the results aren't recorded. Still worth confirming: `uart_loader_hello_run`, one
  image, the whole `jpg/` folder (rows as in "Board results"), one image with `_scalar`.
- **Step 6 done:** yapf (repo `.style.yapf`) on all new/changed Python; pylint clean except
  too-many-locals/branches in `decode()` and the runner's `main()` (logic moved unchanged);
  buildifier clean on the new BUILD/MODULE parts (it wants changes only in older code). The
  C/C++ files only lost their copyright line: clang-format warnings are the same as before (never
  formatted, left alone), and cpplint now reports `legal/copyright` on the 5 files in `fpga/sw/`;
  the user chose to let lint flag them. The four `py_test`s are `size = "small"`. Arena shrink skipped.
- **Step 7 done:** `vcu118_mobilenet.md` (flow, files, commands, Pillow section, sample images,
  new "Tests" section, open items), `vcu118_image_test_plan.md`, `vcu118_uart_loader.md`,
  `vcu118_rom_uart_loader_code.md` (pointers to `uart_loader_lib.py`).
- No Google copyright line in any file written from scratch on `study` (user, 2026-10-09): removed from
  this session's 9 files and 19 older ones (incl. 4 near-rewrites of upstream files, user's call); the 7
  files mostly copied from upstream keep it. Apache/SPDX lines stay.

## Current state (2026-10-09)

| File | What it does now |
|---|---|
| `fpga/uart_loader.py` | Stdlib-only command-line client for the ROM UART loader (PING, WRITE, CRC, GO, console monitor). Runs on the host's `/usr/bin/python3` 3.6. Generic: also used for `uart_loader_hello` and raw data loads |
| `fpga/mobilenet_prep.py` | MobileNet-specific host tool with subcommands `prep` (image → 150528-byte int8 `.bin`, needs Pillow + numpy), `decode` (console log → per-image top-5, checks, summary table) and `run` (prep + load + decode) |
| `fpga/sw/mobilenet_vcu118.cc` | Board program; targets `//fpga:mobilenet_vcu118` (RVV) and `//fpga:mobilenet_vcu118_scalar` |
| `fpga/mobilenet_images/{jpg,bin}/` | 12 test images and their prepared `.bin` files; `README.md` lists sources and CRC32s |
| `demos/image_classification/models/imagenet_labels.txt` | Labels (1001 lines, line 0 `background`, so the label is `labels[index + 1]`) |

On the board (user, 2026-10-09): **all 12 images ran in one batch** with the RVV build, every
check `ok`, 24.55 s of inference per image. `arena_used_bytes()` = 1139692. The board output matches
npusim; top-1 is wrong for most images, but that comes from how the int8 model was converted, not
from the board or these tools. Results and causes are in `vcu118_mobilenet.md`, "Board results".
**Accuracy and speed are not part of this task**: keep the board program's behaviour as it is.

### What's wrong with the current packaging

`mobilenet_prep.py run` relies on things outside itself:

1. **It starts `uart_loader.py` as a separate process**, at `<repo>/fpga/uart_loader.py`, found
   from its own location. If the file moves or the script is copied elsewhere, it breaks. It
   also has to parse the loader's console text out of a pipe instead of calling it.
2. **It finds the ELF by searching** `bazel-out/*/bin/fpga/mobilenet_vcu118.elf` and taking the
   newest by modification time. A failed build silently leaves an old ELF in use; a different
   checkout or a cleaned output tree finds nothing.
3. **It finds the labels** at a path relative to the repo.
4. **Pillow/numpy aren't available** on the host's Python 3.6, so `prep_to_file()` falls back to
   running itself again inside a Nix Python:
   `nix shell --impure --expr 'with import (builtins.getFlake "nixpkgs") {}; python3.withPackages (p: [p.pillow p.numpy])'`.
   This is the only use of Nix Python, it's slow the first time, and it's specific to this host.

## Decision: package with Bazel (option A)

Options considered (2026-10-09):

| Option | Verdict |
|---|---|
| **A. Bazel `py_library` + `py_binary`, ELF/labels as `data`, Pillow/numpy from pip via `requirement()`** | **Chosen** (proposed by the previous agent; the user asked for it to be handed off). Bazel rebuilds the ELF before running, so there's no search and no stale ELF; dependencies are found through runfiles; Bazel's Python (3.11.6, `MODULE.bazel:89`) has Pillow, which removes the Nix fallback; tests become `py_test` targets |
| B. pip-installable package (`pyproject.toml`) in a venv | Needs a newer Python and `uv`/pip set up on synthesia; the ELF still has to be found somehow |
| C. `zipapp` / `.pex` single file | Fine for the stdlib-only loader; Pillow is native code and won't go into a zipapp |
| D. Container | Too much: serial-device passthrough on a shared host, and the ELF still comes from Bazel |

The repo already uses the pattern of option A. Follow these examples:
- `//fpga:flash_tool_ftdi` (`fpga/BUILD`, around line 361): a `py_binary` with
  `data = [":flash_tool.elf"]`, `requirement("pyelftools")`, and
  `@bazel_tools//tools/python/runfiles`. `fpga/sw/flash_tool_ftdi.py:67` finds the ELF with
  `runfiles.Create().Rlocation("coralnpu_hw/fpga/flash_tool.elf")`, falling back to
  `com_google_coralnpu_hw/...`.
- `//fpga:flash_tool_lib` + `//fpga:flash_tool_test`: a `py_library` with a `py_test`.
- `//demos/npu_image_classification:run_on_npusim`: a `py_binary` using `requirement("numpy")`
  and `requirement("Pillow")`.
- `fpga/BUILD` already loads `py_binary`, `py_library`, `py_test` and `requirement`.
- `coralnpu_v2_binary(name = "x")` provides the label `:x.elf` (see `rules/coralnpu_v2.bzl:321`).
  It applies the RISC-V platform transition itself, so a host `py_binary` can depend on it as
  `data`.

## Target design

### Modules

| New / changed | Contents |
|---|---|
| `fpga/uart_loader_lib.py` (new `py_library` `:uart_loader_lib`) | Everything in `uart_loader.py` except argument parsing: `Port`, `Loader`, `LoaderError`, `region_of`, `elf_segments`, the region table, and `monitor()`. **Stdlib only**, any current `python3` |
| `fpga/uart_loader.py` | Thin command-line wrapper around `uart_loader_lib`, same flags and behaviour as today. It must still run as `python3 fpga/uart_loader.py ...` with any current host `python3` (e.g. 3.11), without Bazel: loading `uart_loader_hello` or raw data mustn't need a Bazel run. So it imports `uart_loader_lib` from its own directory (works when both files sit together) and is also a `py_binary` for Bazel users |
| `fpga/mobilenet_lib.py` (new `py_library` `:mobilenet_lib`) | Constants (`IMAGE_ADDR`, `IMAGE_BYTES`, `BATCH_HEADER_ADDR`, `BATCH_MAGIC`, `MAX_IMAGES`), `preprocess_image()`, batch building (`batch_header()`, header + images blob), log parsing (`parse_log`, `parse_scores`, `parse_fields`), `top_k`, `read_reference`, `decode()` |
| `fpga/mobilenet_run.py` (new `py_binary` `:mobilenet_run`, plus `:mobilenet_run_scalar`) | The `run` command. **Imports `uart_loader_lib` and calls `Loader` directly**: connect, write the ELF segments and the batch, GO, then read the console from the same `Port`. No separate process. Gets the ELF and labels from runfiles |
| `fpga/mobilenet_prep.py` | Keeps `prep` and `decode` as subcommands (or split them into `mobilenet_prep` / `mobilenet_decode` binaries, whichever reads better), built on `mobilenet_lib` |

`monitor()` currently writes the console to stdout and keeps only the last 4096 bytes to look for
`--expect`. The runner needs the **whole** console text for decoding. Change it to return the
captured bytes (or accept a sink), keeping the printing behaviour for the command-line script.

### BUILD sketch (`fpga/BUILD`)

```python
py_library(
    name = "uart_loader_lib",
    srcs = ["uart_loader_lib.py"],
)

py_binary(
    name = "uart_loader",
    srcs = ["uart_loader.py"],
    deps = [":uart_loader_lib"],
)

py_library(
    name = "mobilenet_lib",
    srcs = ["mobilenet_lib.py"],
    # Pillow/numpy are only needed by preprocess_image(); import them inside it, so decode still
    # works with a plain host python3.
)

[py_binary(
    name = "mobilenet_run" + suffix,
    srcs = ["mobilenet_run.py"],
    main = "mobilenet_run.py",
    args = ["--elf=$(rootpath :mobilenet_vcu118%s.elf)" % suffix],  # or look it up via runfiles
    data = [
        ":mobilenet_vcu118%s.elf" % suffix,
        "//demos/image_classification:models/imagenet_labels.txt",  # needs exports_files there
    ],
    deps = [
        ":mobilenet_lib",
        ":uart_loader_lib",
        "@bazel_tools//tools/python/runfiles",
        requirement("numpy"),
        requirement("Pillow"),
    ],
) for suffix in ["", "_scalar"]]

py_test(
    name = "mobilenet_lib_test",
    srcs = ["mobilenet_lib_test.py"],
    data = glob(["mobilenet_images/bin/*.bin"]) + ["mobilenet_images/README.md"],
    deps = [":mobilenet_lib", ":uart_loader_lib"],
)
```

This is a sketch: check the details. Things to check:
- **Labels file visibility:** `demos/image_classification` has no BUILD file today; the labels
  are only reachable through `demos/npu_image_classification/models/imagenet_labels.txt`, which
  that BUILD file lists as `data` for `run_on_npusim`. The two label files are identical (checked
  2026-10-09). Use `//demos/npu_image_classification:models/imagenet_labels.txt` and add an
  `exports_files` there if needed.
- **Pip repo name:** check `@coralnpu_hw//third_party/python:requirements.bzl` really provides
  `Pillow` and `numpy` for the host Python (it does for `run_on_npusim`).
- **Generated regression tests:** `collect_coralnpu_elfs()` at the end of `fpga/BUILD` creates
  UVM regression tests for `coralnpu_v2_binary` targets that use the default linker script. The
  MobileNet targets use 1 MB TCMs, so they should be skipped (like `uart_loader_hello`); confirm
  with `bazelisk query 'attr(name, ".*mobilenet.*", //fpga:all)'`.

### Running it after the change

```bash
# Inside the FHS shell. Rebuilds the ELF if needed, then runs.
bazelisk run //fpga:mobilenet_run -- fpga/mobilenet_images/jpg            # all 12, from JPEGs
bazelisk run //fpga:mobilenet_run -- fpga/mobilenet_images/bin/owl.bin --log owl.log
bazelisk run //fpga:mobilenet_run_scalar -- fpga/mobilenet_images/bin/owl.bin
bazelisk run //fpga:mobilenet_prep -- prep photo.jpg -o photo.bin
python3 fpga/mobilenet_prep.py decode all.log     # still works with a plain host python3
python3 fpga/uart_loader.py --elf ... --data ...  # unchanged, no Bazel needed
```

Things `bazel run` changes that the code must handle:
- **Working directory:** the program starts in its runfiles directory, so relative paths the
  user types (images, `--log`, `--reference`) must be resolved against
  `os.environ["BUILD_WORKING_DIRECTORY"]` when it's set. The repo already does this in
  `coralnpu_test_utils/dispatch_verifier/monitor.py:179`.
- **Serial port:** `bazel run` doesn't sandbox the program, so `/dev/ttyUSB4` is reachable. Keep
  `--port`.
- **Environment:** see the working rules about FHS. A Bazel server started outside FHS breaks the
  RISC-V build of the ELF. The run itself only needs the serial port.
- **Overriding the ELF:** keep `--elf` to override the bundled one, for example to run an
  archived build.

## Tasks, in order

1. **Split the loader:** `uart_loader_lib.py` + thin `uart_loader.py`. Don't change the protocol or
   the defaults (115200). Check it still runs directly with a plain host `python3` (e.g. `/usr/bin/python3.11`). You can
   check this yourself with `python3 -m py_compile` and the fake-port test in step 4. The user
   confirms on the board with `uart_loader_hello`.
2. **Split the MobileNet tool:** `mobilenet_lib.py` + `mobilenet_run.py` (+ `prep`/`decode`
   entry points). Remove the Nix fallback, the `bazel-out` search and the subprocess call.
   Keep the same console output, summary table, checks and exit status (see
   `vcu118_mobilenet.md`, "What the board prints" and the `decode` checks).
3. **BUILD targets** as sketched above.
4. **Tests** (`py_test`; the previous agent did these by hand with a fake `uart_loader.py`):
   - decode: a normal batch log, a log cut off mid-image (`INCOMPLETE` / `NOT RUN` rows and the
     "ends before MOBILENET DONE" warning), a corrupted input CRC (`WARN`, exit 1), an output
     CRC mismatch, `MOBILENET FAIL: ...`, and a log from before batches (no `IMAGE` lines);
   - batch header: layout, magic, and that image `i` lands at `0xC0000000 + i × 150528`;
   - the `.bin` files in `fpga/mobilenet_images/bin/` match the CRC32s in its `README.md`;
   - optionally the whole runner against a fake loader: a Python model of the ROM loader's
     protocol on a pty or a fake `Port`. `vcu118_uart_loader.md` says a protocol model was used
     to test `uart_loader.py` before; reuse it if it can be found.
   - `preprocess_image()` on a `jpg/` image gives the matching `bin/` file. This needs Pillow from
     pip; check that pip's Pillow version gives byte-identical output to the Nix one used to make
     the files. If it doesn't, decide with the user whether to regenerate the `.bin` files.
5. **Commands for the user to run** (you don't run them): the builds, the tests, then on the board:
   `uart_loader_hello` (loader unchanged), one image, then all 12 with `mobilenet_run`, and one
   image with `mobilenet_run_scalar`.
6. **Tidy-up:**
   - Shrink `kTensorArenaSize` in `fpga/sw/mobilenet_vcu118.cc` from 2 MB to about 1.25 MB
     (measured use 1139692 bytes). Ask the user first.
   - Run the pre-upload hooks' formatters on the changed files: `clang_format` and `cpplint` (`.cc`),
     `yapf-diff` and `pylint3` (Python), `buildifier` (`BUILD`). Existing Python here uses 2-space
     indentation (Google style); match it.
7. **Docs:**
   - Update `notes2/fpga/vcu118_mobilenet.md`: new commands, file table, remove the Nix section.
   - Mark Steps 1–2 done in `vcu118_image_test_plan.md`.
   - Measured times and top-1 results for the current model are already recorded in
     `vcu118_mobilenet.md`, "Board results". After the repackaged board run, just confirm they're
     unchanged (they should be identical; the board program doesn't change). The "expected
     class" column in `fpga/mobilenet_images/README.md` is still a guess; leave it until the model
     is re-converted.
8. **Commits** (only when the user asks): split into board program, host tooling, test images, and
   docs. No links in messages.

## Open decisions for the user (don't make them yourself)

- **SRAM size** (timing group B): with the arena at 1.09 MB, shrinking SRAM to 2 MB would leave
  ~0.9 MB of margin. All the places that must change together are in `vcu118_image_test_plan.md`,
  Step 3.1. Needs a bitstream rebuild, so it's separate from this task.
- ~~Committing the `.bin` files~~ and ~~one binary or several~~: decided, see "Decisions".

## Background the next agent may need

- **Why ITCM goes through DMA:** the CPU's load/store unit faults on stores to ITCM
  (`hdl/chisel/src/coralnpu/scalar/Lsu.scala`, `ibusFault`). The ROM loader
  (`fpga/sw/rom_uart_loader.c`) therefore decides by target address: ITCM writes go into a DTCM
  buffer and the existing DMA engine copies them to ITCM over `coralnpu_device`, as the Nexus
  flash bootloader does. Other regions get plain stores. It runs `fence.i` before jumping. The
  host side only pads ITCM data to 4 bytes. Nothing about this changes in this task.
- **Batch layout:** a 16-byte header at `0xBFFFFFF0` (magic `0x54424E4D` "MNBT", count, 150528,
  0), then the images from `0xC0000000` (moved from `0x80100000` on 2026-10-09 to free DDR below
  for the program). Without a header the program runs one image. It clears
  the magic after reading it, because DDR keeps its contents across CPU_RESET.
- **Board output** and what `decode` checks: `vcu118_mobilenet.md`.
- **Only one program may hold `/dev/ttyUSB4`;** `screen` must be closed. After each run the core
  halts; the user presses CPU_RESET to get the loader back.
