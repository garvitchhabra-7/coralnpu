# Generating VCU118 DDR4 IP

The VCU118 bitstream build loads two pre-synthesized checkpoints (DCPs):

```text
fpga/ip/ddr4_vcu118/dcp/ddr_system_bd_ddr4_0_0.dcp          (~6 MB, DDR4 MIG)
fpga/ip/ddr4_vcu118/dcp/ddr_system_bd_smartconnect_0_0.dcp  (~1.7 MB, SmartConnect)
```

They contain synthesized Xilinx IP, so they are gitignored. Each checkout generates them once
from the block design checked in under `bd/ddr_system_bd/`. How that block design was built, as
Tcl, is in `GENERATING_DDR4_IP_MANUAL.md`.

## Prerequisites

- Vivado 2025.2, run outside the Nix FHS shell (`module load Vivado/2025.2`).
- VCU118 board part `xilinx.com:vcu118:part0:2.4` installed.
- A Vivado license for UltraScale+ synthesis.

## Generate the DCPs

```bash
module load Vivado/2025.2
./fpga/ip/ddr4_vcu118/gen_ddr4_ip.sh -j 8 --install <out dir>
```

- Takes under 10 minutes. `<out dir>` must not exist yet.
- The script copies `bd/ddr_system_bd/` into a scratch Vivado project, checks the address map
  and S00 clock, runs out-of-context synthesis of the two IPs, and writes `dcp/`, `rtl/` and
  `xdc/` under `<out dir>`.
- `--install` copies the two DCPs into `fpga/ip/ddr4_vcu118/dcp/`, overwriting any there.
  Without it they stay in `<out dir>/dcp/`.
- If the board part version differs on your install, pass `-b <board part>`; the error lists
  the installed ones.

## Checked-in files

| File | What it is |
|---|---|
| `bd/ddr_system_bd/` | Block design (`.bd`, the two IP `.xci`s, layout). The source of the DCPs. |
| `rtl/ddr_system_bd.v`, `rtl/ddr_system_bd_wrapper.v` | Block design netlist and wrapper, generated from the `.bd`. |
| `xdc/ddr_system_bd_ddr4_0_0.xdc` | MIG constraints, with `c0_ddr4_dm_dbi_n` renamed to the top-level `c0_ddr4_dm_n`. |
| `xdc/ddr_system_bd_ddr4_0_0_board.xdc` | MIG board constraints, as generated. |
| `xdc/ddr4_vcu118_pins.xdc` | Explicit `PACKAGE_PIN`s for DDR4 C1. |
| `vivado_ddr4_vcu118_setup.tcl` | Adds the DCPs and MIG XDC to the bitstream build. |

## Changing the block design

1. Open `bd/ddr_system_bd/ddr_system_bd.bd` in a Vivado 2025.2 project with board part
   `vcu118:part0:2.4`, edit it, validate and save.
2. Copy the `.bd`, `ip/*/*.xci` and `ui/` back into `bd/ddr_system_bd/`.
3. Run `gen_ddr4_ip.sh`. Copy the new `rtl/` files into `rtl/` and the new MIG XDCs into `xdc/`,
   redoing the `dm_dbi_n` rename in `ddr_system_bd_ddr4_0_0.xdc`.
4. `gen_ddr4_ip.tcl` requires a 2 GB segment at `0x80000000` and a 100 MHz S00 clock. Update
   those checks if the design changes them.

## Build the bitstream

```bash
bazel build //fpga:build_chip_vcu118_bitstream_highmem
```

## MIG configuration

| Parameter | Value |
|---|---|
| Board interface | `ddr4_sdram_c1_062` (DDR4 C1) |
| Memory part | MT40A256M16LY-062E (4 Gb ×16) |
| Reference clock | 250 MHz (`default_250mhz_clk1`, pins E12/D12) |
| Reset | `reset` board interface (`sys_rst`) |
| Data width | 64-bit, no ECC, 1 rank, 1 bank group |
| MIG AXI | 512-bit data, 31-bit address, 300 MHz UI clock |
| SmartConnect S00 | 256-bit, 34-bit address, 100 MHz (`addn_ui_clkout1`) |
| Address window | 2 GB at `0x80000000` |
