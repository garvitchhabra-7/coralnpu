# VCU118 Simulation

A Verilator model of the FPGA top level, used to check the ROM and loader before a ~4 h bitstream
build. It runs the same ROM loader as the board, over a pseudo-terminal instead of the UART.

## Files

| File | What |
|---|---|
| `fpga/rtl/chip_verilator.sv` | Simulation top level; uartdpi models on both UARTs |
| `fpga/BUILD` | `build_chip_verilator_*` targets |
| `fpga/sw/rom_uart_loader.c` | The ROM loader (`//fpga:rom_uart_loader_highmem_vmem`) |
| `fpga/uart_loader.py`, `fpga/uart_loader_lib.py` | Host side; `--time-scale` stretches its timeouts for the sim |
| `fpga/sw/uart_loader_hello.c` | Small test program (`//fpga:uart_loader_hello_run`) |

## Commands

Inside FHS:
```bash
# 1. Build: the loader ROM image (.vmem), a small test program, and the simulator
#    (vector config, 1 MB TCMs, ROM boot: same as the board).
bazelisk build //fpga:rom_uart_loader_highmem_vmem //fpga:uart_loader_hello \
  //fpga:build_chip_verilator_vector_highmem_rom

# 2. Terminal 1: start the sim.
#    --meminit puts the loader in the ROM, as the bitstream does on the board. find locates
#    the .vmem: RISC-V outputs are under bazel-out/k8-...-ST-<hash>/, not bazel-bin/fpga.
#    +UARTDPI_LOG_uart1 also writes the console to uart1.log (watch it for the banner).
#    At start-up it prints the /dev/pts/N it opened for uart1: the stand-in for the board UART.
bazel-bin/fpga/build.build_chip_verilator_vector_highmem_rom/com.google.coralnpu_fpga_chip_verilator_0.1/sim-verilator/Vchip_verilator \
  +UARTDPI_LOG_uart1=uart1.log \
  --meminit=rom,$(find -L bazel-out -name rom_uart_loader_highmem.vmem | head -1)

# 3. Terminal 2: load and run the test program, as on the board but over /dev/pts/N.
#    --time-scale 10000 stretches every loader timeout (the sim is ~15,000x slower).
#    --monitor 36000 waits up to 10 h for the pass message after GO; -v shows each step.
bazelisk run //fpga:uart_loader_hello_run -- --port /dev/pts/N --time-scale 10000 --monitor 36000 -v
```

- About 2,300 cycles/s: loading the hello program took ~35 min.
- Run one sim instance at a time; two starve each other on a shared host.
- PING reports `DDR NOT calibrated`: the sim has no DDR. Fine for TCM loads.
- Don't run MobileNet here (days per inference). Use npusim to check the model logic.

## Flags

- **Use the `_vector_highmem_rom` target.** Upstream now aliases `build_chip_verilator_highmem_rom`
  (the name in the old notes) to the **matrix** configuration, which isn't what the VCU118 builds.
  The vector target above hasn't been run since that change.
