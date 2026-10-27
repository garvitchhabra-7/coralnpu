# VCU118 MobileNet — Commands

Bazel commands run inside the FHS shell. On the board: close `screen`, press CPU_RESET before each run.

## Program the FPGA (outside FHS, after `module load Vivado/2025.2`)

```bash
vivado -mode batch -source fpga/program_vcu118.tcl \
  -tclargs fpga/bitstreams/vcu118_highmem_rom_2026-10-07_183310/chip_vcu118.bit
vivado -mode batch -source fpga/check_ddr_vcu118.tcl \
  -tclargs fpga/bitstreams/vcu118_highmem_rom_2026-10-07_183310/chip_vcu118.ltx
```

## UART console

```bash
screen /dev/serial/by-id/*CP2105*-if01-port0 115200        # = /dev/ttyUSB2 now; quit: Ctrl-a \
```

## Setup

```bash
bazelisk run //fpga:fetch_mobilenet_images
```

## Tests

```bash
bazelisk test //fpga:uart_loader_lib_test //fpga:mobilenet_lib_test \
  //fpga:mobilenet_run_test //fpga:mobilenet_samples_test
```

## Board

```bash
bazelisk run //fpga:uart_loader_hello_run
bazelisk run //fpga:mobilenet_run -- fpga/mobilenet_images/jpg/owl.jpg
bazelisk run //fpga:mobilenet_run -- fpga/mobilenet_images/jpg --log all.log
bazelisk run //fpga:mobilenet_run_scalar -- fpga/mobilenet_images/jpg/owl.jpg
bazelisk run //fpga:mobilenet_run -- ~/photo.jpg
```

## MobileNet v2 (model in DDR, ~6 min load per run)

```bash
bazelisk build //fpga:mobilenet_v2_vcu118.elf //fpga:mobilenet_v2_vcu118_scalar.elf   # not the plain targets: 2 GB .bin
bazelisk run //fpga:mobilenet_v2_run -- fpga/mobilenet_images/jpg/parrot.jpg \
  --tag mnv2-rvvdw --log mnv2_parrot.log --json mnv2_parrot.json --layers
bazelisk run //fpga:mobilenet_v2_run_scalar -- fpga/mobilenet_images/jpg/parrot.jpg \
  --tag mnv2-scalar --log mnv2_parrot_scalar.log --json mnv2_parrot_scalar.json
python3.11 fpga/mobilenet_prep.py compare mnv2_parrot_scalar.json mnv2_parrot.json
bazelisk run //fpga:mobilenet_v2_run -- fpga/mobilenet_images/jpg --log mnv2_all.log
```

## Benchmark

```bash
bazelisk run //fpga:mobilenet_run -- fpga/mobilenet_images/jpg/owl.jpg --tag rvv --json rvv.json --log rvv.log
bazelisk run //fpga:mobilenet_run_scalar -- fpga/mobilenet_images/jpg/owl.jpg --tag scalar --json scalar.json
python3 fpga/mobilenet_prep.py compare rvv.json scalar.json
python3 fpga/mobilenet_prep.py decode rvv.log --tag rvv --json rvv.json --layers
```

## Separate steps

```bash
bazelisk run //fpga:mobilenet_prep -- prep photo.jpg -o photo.bin
python3.11 fpga/mobilenet_prep.py decode all.log
bazelisk run //fpga:uart_loader -- --elf <prog.elf> --data <file>@<addr>
python3.11 fpga/uart_loader.py --elf <prog.elf>
```

## Simulation (Verilator, inside FHS, one instance at a time)

```bash
bazelisk build //fpga:rom_uart_loader_highmem_vmem //fpga:uart_loader_hello \
  //fpga:build_chip_verilator_highmem_rom
D=$(dirname $(find -L bazel-out -name rom_uart_loader_highmem.vmem | head -1))
bazel-bin/fpga/build.build_chip_verilator_highmem_rom/com.google.coralnpu_fpga_chip_verilator_0.1/sim-verilator/Vchip_verilator \
  +UARTDPI_LOG_uart1=uart1.log --meminit=rom,$PWD/$D/rom_uart_loader_highmem.vmem
tail -f uart1.log
bazelisk run //fpga:uart_loader_hello_run -- --port /dev/pts/N --time-scale 10000 --monitor 36000 -v
python3.11 fpga/uart_loader.py --port /dev/pts/N --time-scale 10000 \
  --elf $D/uart_loader_hello.elf --expect "uart_loader_hello PASS" --monitor 36000 -v
```
