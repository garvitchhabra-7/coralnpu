# Running on the VCU118

From a powered-off board to a MobileNet result. All commands run from the repo root.

## What you need

- **Cables:** two micro-USB cables from the host to the board.
  - **USB JTAG:** programs the FPGA.
  - **USB UART:** console and program loading (the CP2105 bridge).
- **Host environment:**
  - **FHS shell** (`nix develop`) for RISC-V and host-tool builds (`bazelisk run //fpga:...`).
  - **Vivado 2025.2** on `PATH`, outside the FHS shell, for bitstream builds and programming
    (here: `module load Vivado/2025.2`).
  - Run `bazelisk shutdown` when switching between the two. The Bazel server keeps the
    environment it was started in, and builds fail in the wrong one (`clang: not found`,
    `hostname: command not found`).

## 1. Get a bitstream

Skip this if you already have one in `fpga/bitstreams/`.

- **Once per checkout:** generate the DDR4 IP. Xilinx IP can't be shipped in the repo. Steps:
  `fpga/ip/ddr4_vcu118/GENERATING_DDR4_IP.md`.
- **Once per checkout:** make the Vivado license visible to Bazel. Its Vivado actions ignore
  `LM_LICENSE_FILE`, so add this line to `.bazelrc.user` (gitignored):
  ```
  common --repo_env=XILINXD_LICENSE_FILE=<path to your license>
  ```
- **Build** (outside FHS, with Vivado loaded):
  ```bash
  bazelisk build //fpga:build_chip_vcu118_elab_only_highmem_rom      # quick check, minutes
  bazelisk run //fpga:archive_chip_vcu118_bitstream_highmem_rom      # full build, ~4 h
  ```
- The second command builds the bitstream and copies it, with its reports, to
  `fpga/bitstreams/vcu118_highmem_rom_<build time>/`. The Bazel cache isn't safe storage, so
  always program from this copy.
- This bitstream has the UART loader in its boot ROM. Software changes never need a new one.

## 2. Find your JTAG cable's serial

The scripts pick the JTAG cable by serial number, never "the first one found". On a host with
several boards, a positional pick can program someone else's board.

- **Find it:**
  ```bash
  lsusb -v -d 0403:6014 2>/dev/null | grep iSerial
  ```
  The VCU118's JTAG shows up as `Digilent USB Device`. With several boards attached, unplug yours
  and see which serial disappears.
- **Use it**, either way:
  - pass it as the second argument to each script (see below);
  - or set it once as `default_serial` in `fpga/program_vcu118.tcl` and
    `fpga/check_ddr_vcu118.tcl`.

## 3. Program the FPGA

Outside FHS, with Vivado loaded:

```bash
vivado -mode batch -nojournal -nolog -source fpga/program_vcu118.tcl
# or another bitstream / cable:
vivado -mode batch -nojournal -nolog -source fpga/program_vcu118.tcl \
  -tclargs <path/to/chip_vcu118.bit> <serial>
```

- **Default bitstream:** the newest one in `fpga/bitstreams/vcu118_highmem_rom_*/`.
- The script refuses to program if the bitstream or the device on the chain isn't an `xcvu9p`.
- `End of startup status: HIGH` in its output means it worked.
- The core boots the UART loader straight away.
- **LEDs:** three light up. Usually all at once; the DDR4 calibration one can take up to about a
  second.

## 4. UART connectivity test

Inside FHS:

```bash
bazelisk run //fpga:uart_loader_hello_run
```

- Builds a small test program, loads it, checks it with CRCs, runs it and exits 0 on `PASS`.
- **Board UART:** CP2105 interface 1,
  `/dev/serial/by-id/usb-Silicon_Labs_CP2105_*-if01-port0`. The tools use this name by default.
  The `ttyUSB` number changes; the by-id name doesn't.
- **Watching the console by hand:**
  ```bash
  screen /dev/serial/by-id/usb-Silicon_Labs_CP2105_*-if01-port0 115200    # quit: Ctrl-a \
  ```
  - The loader banner (`CoralNPU ROM UART loader`) prints once, at startup. To see it, open
    `screen` before programming.
  - Close `screen` before running any loader command: only one program can hold the port.
- **Optional, no UART needed:** read the DDR4 calibration status over JTAG:
  ```bash
  vivado -mode batch -source fpga/check_ddr_vcu118.tcl
  ```
  - It reads the `.ltx` next to the newest archived bitstream. If the board holds another
    bitstream, pass that one's `.ltx` (and the serial) with `-tclargs`.

## 5. Run MobileNet

Inside FHS.

- **Once:** fetch the sample images into `fpga/mobilenet_images/jpg/` (git ignores them):
  ```bash
  bazelisk run //fpga:fetch_mobilenet_images
  ```
- **Run:**
  ```bash
  # v1: one image, or a whole folder in one load
  bazelisk run //fpga:mobilenet_run -- fpga/mobilenet_images/jpg/owl.jpg
  bazelisk run //fpga:mobilenet_run -- fpga/mobilenet_images/jpg --log all.log
  # v2: the same (model in DDR, ~6 min to load; ~5 min per image)
  bazelisk run //fpga:mobilenet_v2_run -- fpga/mobilenet_images/jpg/parrot.jpg
  bazelisk run //fpga:mobilenet_v2_run -- fpga/mobilenet_images/jpg --log mnv2_all.log
  # scalar reference kernels instead of RVV
  bazelisk run //fpga:mobilenet_run_scalar -- fpga/mobilenet_images/jpg/owl.jpg
  bazelisk run //fpga:mobilenet_v2_run_scalar -- fpga/mobilenet_images/jpg/parrot.jpg
  ```
- **Inputs:** any image format Pillow reads, any size. Each image is resized to 224×224 on the
  host. Paths are relative to where you run `bazelisk`.
- **Useful options:**

  | Option | What |
  |---|---|
  | `--log FILE` | save the console output |
  | `--json FILE`, `--tag NAME` | save the benchmark, to compare runs with `mobilenet_prep.py compare` |
  | `--layers` | print cycles per layer, not only per operator type |
  | `--port PATH` | another serial port |

- **Output, per image:** the top-5 classes with scores, then a summary table and the benchmark.
  Each row's `check` column should read `ok`: input and output CRCs match and the image ran. Any
  failed check prints a `WARNING`, and the command exits with status 1.

## 6. Run your own program

- **Write it**, e.g. `fpga/sw/my_program.c`:
  ```c
  #include "fpga/sw/uart.h"

  int main(void) {
    uart_init();
    uart_puts("my_program PASS\r\n");
    return 0;  // back to the ROM loader
  }
  ```
- **Add a target** to `fpga/BUILD`. The board libraries (`:uart`, `:clk`, `:gpio`, `:dma`, ...)
  are private to `fpga/`, so the target goes there too:
  ```python
  coralnpu_v2_binary(
      name = "my_program",
      srcs = ["sw/my_program.c"],
      itcm_size_kbytes = 1024,  # the VCU118 highmem TCM sizes
      dtcm_size_kbytes = 1024,
      deps = [
          ":return_to_loader",  # return to the loader when main returns
          ":uart",
      ],
  )
  ```
- **Build it** (inside FHS):
  ```bash
  bazelisk build //fpga:my_program.elf
  find -L bazel-out -name my_program.elf   # RISC-V outputs aren't under bazel-bin/fpga
  ```
- **Load and run:**
  ```bash
  bazelisk run //fpga:uart_loader -- --elf $PWD/<path from find>/my_program.elf \
    --expect "my_program PASS" --monitor 10
  ```
  - Other options: `--data <file>@<addr>` (repeatable) loads raw data, `--no-go` loads without
    starting.
  - No Bazel? `python3 fpga/uart_loader.py ...` takes the same options and needs only the
    standard library.
- **Memory the loader can write:**

  | Region | Address | Rule |
  |---|---|---|
  | ITCM, 1 MB | `0x00000000` | written by DMA; word-aligned. The program's entry point must be here |
  | DTCM, 1 MB | `0x00100000` | **not** the top 64 KB (`0x001F0000`+): the loader's own RAM |
  | SRAM, 4 MB | `0x20000000` | |
  | DDR4, 2 GB | `0x80000000` | only after calibration. A program that uses DDR must poll GPIO bit 0 first: an early access hangs the bus |

- `printf` doesn't reach the board UART. Use `uart_puts` and friends from `fpga/sw/uart.h`.

## 7. Getting back to the loader

- **Normal case:** when a program's `main` returns, `return_to_loader` jumps back to the ROM
  loader and prints `exit code 0x..., back to the ROM loader`. Load the next program right away.
- **If a program hangs:**
  - press **CPU_RESET** on the board, or
  - from the host, program the FPGA again with `program_vcu118.tcl` (step 3). This resets
    everything, and DDR4 recalibrates.
- DDR keeps its contents across CPU_RESET.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| No banner on the UART | It prints only once, at startup | Open `screen` before programming, or just run `uart_loader_hello_run`; it doesn't need the banner |
| Port can't be opened | Another program (often `screen`) holds it | Close it. The error lists the serial ports it found |
| No reply from the loader | A program is still running or hung | Wait for it to finish, else CPU_RESET, or program the FPGA again (step 3) |
| `DDR_NOT_READY` | DDR4 isn't calibrated yet | Wait a second; check LED2 or run `check_ddr_vcu118.tcl` |
| Read-back CRC mismatch | Data changed in memory after it was written | Rerun. If it keeps failing in DDR, suspect the DDR-side timing violations |
| `MOBILENET FAIL: <reason>` | The program stopped at that step | The reason names the step, e.g. `DDR calibration timeout`, `AllocateTensors`, `trap` |
| `A valid license was not found` in the build | Bazel doesn't see the license | Add the `XILINXD_LICENSE_FILE` line to `.bazelrc.user` (step 1) |
| `clang: not found` or `hostname: command not found` | The Bazel server was started in the other environment | `bazelisk shutdown`, then rerun |
