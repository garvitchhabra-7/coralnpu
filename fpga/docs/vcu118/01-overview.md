# Coral NPU on the VCU118: Overview

## What this is

- Coral NPU (the RISC-V core with the vector extension, 1 MB ITCM and 1 MB DTCM) running on the
  AMD VCU118 evaluation board.
- It runs image classification (MobileNet v1 and v2). The host PC sends the program and the images
  over the board's USB-UART.
- No camera and no display: images come from files on the host.

## Status

| | Item | Notes |
|---|---|---|
| Works | Boot from ROM | The core starts by itself after the FPGA is programmed |
| Works | UART loader | Loads programs into the TCMs and data into SRAM or DDR, checks each region with a CRC |
| Works | DDR4, 2 GB | Calibrates and passes the read/write test from the core |
| Works | MobileNet v1 and v2 | Both run on the board; results below |
| Not done | Timing closure | Fails on the DDR controller side only; the board works anyway |
| Not done | SPI program loading | The FTDI adapter and wires it needs weren't available |
| Not done | JTAG debugging (OpenOCD/GDB) | Needs the same kind of adapter on the second PMOD header |
| Pending, not started | Matrix configuration (VME / Zvt) | Upstream added it to the FPGA design; the VCU118 builds only the vector configuration. See below |
| Known issue | MobileNet v1 accuracy | Most top-1 results are wrong. The int8 model was converted badly; the board computes the same as the simulator |
| Known issue | Slow loading | The UART only works at 115200 baud (about 11 KB/s); 921600 was tried and failed |

## Key numbers

- **Core clock:** 35 MHz
- **Memory:**
  - ITCM: 1 MB
  - DTCM: 1 MB (the loader uses the top 64 KB while loading)
  - Boot ROM: 32 KB
  - SRAM: 4 MB
  - DDR4: 2 GB
- **Loading over UART:** about 11 KB/s
- **Bitstream build:** about 4 hours

## MobileNet results

| | MobileNet v1 0.25 (int8) | MobileNet v2 1.0 (int8) |
|---|---|---|
| Model size, location | 597 KB, in ITCM | 4.02 MB, in DDR |
| Load time | ~70 s for the program, then ~14 s per image | ~6 min per run |
| Inference | 24.5 s per image | 301 s per image |
| Images run | 12, all checks passed | 12, all checks passed |
| Top-1 matches the expected class (7 samples) | 0 of 7 (model conversion problem) | 5 of 7 |
| Example | Parrot → cock, ~5 % | Parrot → macaw, 93 % (host reference: 91 %) |

- **v2 misses:** cat_on_snow → lynx (expected tabby or Egyptian cat) and owl → ruffed grouse
  (expected great grey owl). The other 5 images have no expected class listed.
- The same 12 images, same board, same loader: the difference between the two columns is the
  model, which supports the conversion problem behind v1's results.

- Only the depthwise convolutions use RVV kernels. Regular convolutions run the reference kernel
  in both models.
- v2 spends 93 % of its time in the 1×1 convolutions, with weights read from DDR. A vector version
  of that kernel is the main speed-up left.

## Benchmarking

- Every MobileNet run reports cycles, instructions and IPC per inference, cycles per operator type
  (per layer with `--layers`), and the DDR copy rate.
- Runs are saved with `--json` and compared side by side with `mobilenet_prep.py compare`.
- RVV build against the scalar build, same image, measured on the board:

| | v1 (owl) | v2 (parrot) |
|---|---|---|
| Whole inference | 1.48× faster | 1.22× faster |
| Depthwise convolutions | 55.6× faster | 84.4× faster |
| Regular convolutions | no change | no change |

## Matrix extension (VME): pending

- **What it is:** upstream Coral NPU added an experimental, optional Vector Matrix Extension
  (VME / Zvt): a matrix engine with 16 tile registers for INT8/FP32/BF16 matrix multiplication
  (`doc/overview.md`).
- **Hardware:** its own outer-product multiply-add array (64 processing elements at VLEN 128,
  `hdl/verilog/rvv/design/Zvt/`), not the vector core's arithmetic units. It reuses the vector
  core's dispatch, vector registers and load/store path.
- **On the FPGA:** upstream added matrix configurations to `fpga/BUILD` at 30 MHz
  (`matrix_normal`, `matrix_highmem`), and Nexus builds now default to them.
- **On the VCU118:** pending, never started. It builds only the vector configuration
  (`vector_normal`, `vector_highmem` in `_VCU118_MEM_CONFIGS`). No matrix bitstream has been
  built, run or tested, and none of the VCU118 programs use the matrix instructions.

## How it differs from the upstream FPGA design

The upstream `fpga/` design targets Google's Nexus board. For the VCU118:

- **Board top level and pins:** new `chip_vcu118.sv` and `pins_vcu118.xdc`.
- **Clocks:** 125 MHz board input (Nexus: 100 MHz). Core clock lowered to 35 MHz so the core's paths meet
  timing.
- **Reset:** the VCU118 reset button is active high, so it is inverted at the pin.
- **DDR4:** a new DDR controller and bus adapter, generated locally in Vivado. The Xilinx IP can't
  be shipped in the repo.
- **Boot ROM:** holds the UART loader instead of the SPI flash bootloader.
- **Program loading:** over the USB-UART instead of SPI.
- **Removed:** camera, GPIO and SPI flash connections.
- **UART:** the board's USB-UART has only one channel the FPGA can use. UART1 (the console) is on
  it; UART0 is parked on unused pins.
