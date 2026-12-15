# Generating VCU118 DDR4 IP by hand

How the block design in `bd/ddr_system_bd/` was built, as Vivado Tcl. Normally
`gen_ddr4_ip.sh` loads that block design instead (see `GENERATING_DDR4_IP.md`). Use these steps
to rebuild it from nothing, for example for a new Vivado version.

These steps match the settings and port names in `ddr_system_bd.bd`, but have not been run end
to end.

## Step 1: Create a project

```tcl
create_project ddr4_gen ./ddr4_gen -part xcvu9p-flga2104-2L-e
set_property BOARD_PART xilinx.com:vcu118:part0:2.4 [current_project]
```

## Step 2: Add the MIG on DDR4 C1

```tcl
create_bd_design "ddr_system_bd"
create_bd_cell -type ip -vlnv xilinx.com:ip:ddr4 ddr4_0
set_property -dict [list \
    CONFIG.C0_DDR4_BOARD_INTERFACE ddr4_sdram_c1_062 \
    CONFIG.C0_CLOCK_BOARD_INTERFACE default_250mhz_clk1 \
    CONFIG.RESET_BOARD_INTERFACE reset \
    CONFIG.ADDN_UI_CLKOUT1_FREQ_HZ 100 \
] [get_bd_cells ddr4_0]
```

- `ddr4_sdram_c1_062` is the C1 preset for the -062E memory part. `ddr4_sdram_c1` is not a valid
  value in board part 2.4.
- `ADDN_UI_CLKOUT1_FREQ_HZ` is set explicitly so a different preset cannot change it.

## Step 3: Add the SmartConnect

The MIG's AXI slave is 512 bits wide on the 300 MHz UI clock. CoralNPU drives a 256-bit AXI
master on the MIG's 100 MHz `addn_ui_clkout1`. The SmartConnect converts both width and clock:
S00 (CoralNPU side) on `aclk1` = 100 MHz, M00 (MIG side) on `aclk` = UI clock.

```tcl
create_bd_cell -type ip -vlnv xilinx.com:ip:smartconnect smartconnect_0
set_property -dict [list CONFIG.NUM_SI 1 CONFIG.NUM_MI 1 CONFIG.NUM_CLKS 2] \
    [get_bd_cells smartconnect_0]

connect_bd_intf_net [get_bd_intf_pins smartconnect_0/M00_AXI] \
                    [get_bd_intf_pins ddr4_0/C0_DDR4_S_AXI]
connect_bd_net [get_bd_pins ddr4_0/c0_ddr4_ui_clk] [get_bd_pins smartconnect_0/aclk]
connect_bd_net [get_bd_pins ddr4_0/addn_ui_clkout1] [get_bd_pins smartconnect_0/aclk1]
```

The SmartConnect's `aresetn` is driven from outside the block design (Step 4).
`chip_vcu118.sv` drives it with `~c0_ddr4_ui_clk_sync_rst`.

## Step 4: Make ports external

```tcl
make_bd_intf_pins_external [get_bd_intf_pins ddr4_0/C0_DDR4]
make_bd_intf_pins_external [get_bd_intf_pins ddr4_0/C0_SYS_CLK]
make_bd_intf_pins_external [get_bd_intf_pins smartconnect_0/S00_AXI]

make_bd_pins_external [get_bd_pins ddr4_0/sys_rst]
make_bd_pins_external [get_bd_pins ddr4_0/c0_ddr4_ui_clk]
make_bd_pins_external [get_bd_pins ddr4_0/c0_ddr4_ui_clk_sync_rst]
make_bd_pins_external [get_bd_pins ddr4_0/c0_ddr4_aresetn]
make_bd_pins_external [get_bd_pins ddr4_0/addn_ui_clkout1]
make_bd_pins_external [get_bd_pins ddr4_0/c0_init_calib_complete]
make_bd_pins_external [get_bd_pins ddr4_0/dbg_bus]
make_bd_pins_external [get_bd_pins ddr4_0/dbg_clk]
connect_bd_net [get_bd_ports c0_ddr4_aresetn_0] [get_bd_pins smartconnect_0/aresetn]

# The external S00 port belongs to the 100 MHz clock, not the UI clock
set_property CONFIG.ASSOCIATED_BUSIF {} [get_bd_ports c0_ddr4_ui_clk_0]
set_property CONFIG.ASSOCIATED_BUSIF S00_AXI_0 [get_bd_ports addn_ui_clkout1_0]
```

`make_bd_*_external` names the ports with a `_0` suffix (`C0_DDR4_0`, `sys_rst_0`, ...), which
`rtl/ddr_system_bd_wrapper.v` and `chip_vcu118.sv` use.

## Step 5: Address map, validate, generate

The SoC maps 2 GB of DDR at `0x80000000` (`ddr_mem` in
`hdl/chisel/src/soc/CrossbarConfig.scala`). The SmartConnect segment must cover all of it, or
accesses above the segment get a decode error.

```tcl
assign_bd_address
set seg [get_bd_addr_segs -of_objects [get_bd_addr_spaces S00_AXI_0]]
set_property offset 0x80000000 $seg
set_property range 2G $seg

validate_bd_design
save_bd_design

# S00_AXI_0 must report FREQ_HZ 100000000 and the addn_ui_clkout1 clock domain
report_property [get_bd_intf_ports S00_AXI_0] -regexp {CONFIG\.(FREQ_HZ|CLK_DOMAIN)}

set wrapper [make_wrapper -files [get_files ddr_system_bd.bd] -top]
add_files -norecurse $wrapper
generate_target all [get_files ddr_system_bd.bd]
```

## Step 6: Synthesize the two IPs out of context

```tcl
create_ip_run [get_files ddr_system_bd.bd]
launch_runs ddr_system_bd_ddr4_0_0_synth_1 ddr_system_bd_smartconnect_0_0_synth_1 -jobs 8
wait_on_run ddr_system_bd_ddr4_0_0_synth_1
wait_on_run ddr_system_bd_smartconnect_0_0_synth_1
```

The DCPs are in the run directories:

```text
ddr4_gen/ddr4_gen.runs/ddr_system_bd_ddr4_0_0_synth_1/ddr_system_bd_ddr4_0_0.dcp
ddr4_gen/ddr4_gen.runs/ddr_system_bd_smartconnect_0_0_synth_1/ddr_system_bd_smartconnect_0_0.dcp
```

## Step 7: Copy into the repo

- DCPs into `fpga/ip/ddr4_vcu118/dcp/`.
- The block design directory (`ddr4_gen/ddr4_gen.srcs/sources_1/bd/ddr_system_bd/`: `.bd`,
  `ip/*/*.xci`, `ui/`) into `fpga/ip/ddr4_vcu118/bd/ddr_system_bd/`.
- If the ports or Vivado version changed, also refresh `rtl/` and `xdc/` as described in
  `GENERATING_DDR4_IP.md` under "Changing the block design".
