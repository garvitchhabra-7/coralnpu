# VCU118 Hardware Design

What the VCU118 board design contains, how it differs from the upstream Nexus design, and why.

## Files

| File | What |
|---|---|
| `fpga/rtl/chip_vcu118.sv` | Board top level, adapted from `chip_nexus.sv` |
| `fpga/rtl/clkgen_xilultrascaleplus_vcu118.sv` | MMCM for the 125 MHz board clock |
| `fpga/rtl/clkgen_wrapper_vcu118.sv` | Same module name as the Nexus wrapper (`clkgen_wrapper`), instantiates the VCU118 MMCM |
| `fpga/pins_vcu118.xdc` | Pins, clocks and timing constraints |
| `fpga/ip/ddr4_vcu118/` | DDR4 controller: block design netlist, constraints, build hook |
| `fpga/chip_vcu118.core` | FuseSoC core: part, top level, files, parameters |
| `fpga/vivado_pre_opt_hooks_vcu118.tcl` | Vivado hook run before `opt_design` |
| `fpga/BUILD` | Bazel targets (`build_chip_vcu118_*`) |

**Reused unchanged:**
- `fpga/rtl/coralnpu_soc.sv`: the board-independent SoC.
- The Chisel subsystem: vector (RVV) configuration, 1 MB ITCM and 1 MB DTCM for the `_highmem`
  targets.

## What's in `chip_vcu118`

- **Clock generator:** one MMCM making the core, SPI master and ISP clocks.
- **DDR4 block** (`ddr_system_bd_wrapper`): the Xilinx DDR4 controller (MIG) plus an AXI
  SmartConnect.
- **Debug JTAG** (`dmi_jtag`): RISC-V debug transport on the PMOD0 header. Built in, never tested.
- **`STARTUPE3`:** its end-of-startup signal (`eos`) holds the DDR4 controller in reset until the
  FPGA has finished configuring. Same as Nexus.
- **I2C buffers:** two `IOBUF`s for SCL/SDA.
- **`coralnpu_soc`:** the SoC itself.

Compared with `chip_nexus.sv`, the VCU118 top level:
- inverts the reset;
- has a different DDR4 block and runs the SoC's DDR side on its own 100 MHz clock;
- reports DDR4 calibration on GPIO bit 0;
- drops the camera, GPIO and SPI flash ports.

## Clocks

| Clock | Frequency | Source | Used by |
|---|---|---|---|
| `sys_clk_pin` | 125 MHz | Board, LVDS on AY24/AY23 | MMCM input |
| `clk_main` | 35.04 MHz | MMCM CLKOUT0 | Core and SoC |
| `clk_spim` | 100 MHz | MMCM CLKOUT2 | SPI master |
| `clk_aon` | 10 MHz | MMCM CLKOUT4 | ISP (unused, still clocked) |
| `c0_sys_clk_p` | 250 MHz | Board, E12/D12 | DDR4 controller reference |
| MIG UI clock | 300 MHz | DDR4 controller | Controller and SmartConnect memory side |
| `addn_ui_clkout1` | 100 MHz | DDR4 controller | SoC DDR side and SmartConnect SoC side |

### Input clock: 125 MHz

- **What:** the MMCM runs from the board's 125 MHz system clock. Nexus uses 100 MHz.
- **Why:**
  - The VCU118 has no fixed 100 MHz clock. Its fixed clocks are 300 MHz, 250 MHz (two),
    125 MHz, 90 MHz (EMC) and 33.3 MHz (system controller), plus one programmable user clock
    (UG1224, "Board Clock Sources").
  - The programmable clock would need I2C setup before the design runs. 125 MHz needs only new
    MMCM settings.
- **Separate files:** the VCU118 MMCM lives in its own file, so the shared Nexus clock generator
  is untouched. `chip_vcu118.core` lists the VCU118 files instead of the shared ones.

### MMCM settings: ÷5 ×48

- **What:** 125 MHz ÷ 5 = 25 MHz, × 48 = 1200 MHz, the same VCO frequency as Nexus. So every
  output divider stays as it is.
- **Why not 125 × 9.6:** the UltraScale+ MMCM only accepts multipliers in steps of 0.125.
  `write_bitstream` failed with `DRC AVAL-168` on 9.6.

`fpga/rtl/clkgen_xilultrascaleplus_vcu118.sv`:
```systemverilog
localparam real CLKOUT0_DIVIDE_F_RAW = 1200.0 / ClockFrequencyMhz;
localparam real CLKOUT0_DIVIDE_F_CALC = $rtoi(CLKOUT0_DIVIDE_F_RAW * 8.0 + 0.5) / 8.0;
MMCME2_ADV #(
    .DIVCLK_DIVIDE(5),
    .CLKFBOUT_MULT_F(48.000),
    .CLKOUT0_DIVIDE_F(CLKOUT0_DIVIDE_F_CALC),  // clk_main
    .CLKOUT2_DIVIDE(12),                        // 100 MHz SPI master
    .CLKOUT4_DIVIDE(120),                       // 10 MHz ISP
    .CLKIN1_PERIOD(8.000)
```

- `MMCME2_ADV` is the Nexus primitive name; Vivado maps it to `MMCME4_ADV` on UltraScale+.

### Core clock: 50 → 40 → 35 MHz

- **What:** `clk_main` is 35 MHz on the VCU118. Upstream Nexus runs the vector configuration at
  50 MHz.
- **Why, step by step** (slack of the `clk_main` paths only):

  | Clock | `clk_main` result | Next step |
  |---|---|---|
  | 50 MHz | −2.356 ns, 5135 failing endpoints: the core manages about 44.7 MHz | Lower to 40 MHz |
  | 40 MHz | Passed once (+1.460 ns), then failed on a later build (−0.347 ns) | Lower to 35 MHz |
  | 35 MHz | +2.200 ns, no failures | Current |

- The design as a whole still fails timing, but only on the DDR4 controller side, not on the
  core clock.

- The 40 MHz failure was a path from the host bridge to the 4 MB SRAM: 22 logic levels with
  mostly routing delay, because the SRAM spreads across the FPGA's dies. Shrinking the SRAM or
  adding a register stage would fix it properly; neither is done yet.
- The MMCM gives 1200 / 34.25 = 35.04 MHz. The clock table reports 35, and the UART baud rate is
  computed from it at run time, so no software changes.

`fpga/BUILD`:
```python
_VCU118_CLOCK_FREQUENCY_MHZ = "35"
```

## Reset

- **What:** the reset button is inverted at the pin, and the pin has a pull-down.
- **Why:**
  - The VCU118's `CPU_RESET` button (L19) is **active high**: the board file has
    `rst_polarity=1`. Nexus has an active-low reset, and the first VCU118 version copied it, so the
    SoC and DDR4 controller sat in reset until the button was held down.
  - The pull-down gives the unpressed (run) level a defined value.
  - **No debouncer:** the reset is only used as a level, with no edge detection. A bounce just
    re-asserts reset for a few milliseconds, and the settled level wins.

`fpga/rtl/chip_vcu118.sv`:
```systemverilog
// VCU118 CPU_RESET (L19) is an active-HIGH push button (board.xml rst_polarity=1,
// "CPU Reset Push Button, Active High"). Invert at the pad so the rest of the design
// sees an active-low reset, matching chip_nexus.sv conventions.
logic rst_n_pad;
assign rst_n_pad = ~rst_ni;
```

`fpga/pins_vcu118.xdc`:
```tcl
set_property -dict { PACKAGE_PIN L19 IOSTANDARD LVCMOS12 PULLTYPE PULLDOWN } [get_ports { rst_ni }];
```

## DDR4

### The DDR4 block

- **What:** a Vivado block design (`ddr_system_bd`) holding the MIG DDR4 controller and an AXI
  SmartConnect.

  | Setting | Value |
  |---|---|
  | Board interface | DDR4 C1 (board preset) |
  | Memory | MT40A256M16LY-062E, 64-bit, no ECC, 1 rank, 1 bank group |
  | Reference clock | 250 MHz (E12/D12) |
  | Controller AXI | 512-bit data, fixed by the MIG |
  | SoC-side AXI | 256-bit, through the SmartConnect |
  | Address window | 2 GB at `0x80000000` |

- **Why a SmartConnect:** the SoC has a 256-bit AXI port, but the MIG's AXI port is fixed at
  512 bits on this board. The SmartConnect converts the width, and since 2026-10-06 the clock too.
- Steps to regenerate it: `fpga/ip/ddr4_vcu118/GENERATING_DDR4_IP.md`.

### SoC DDR side on 100 MHz

- **What:** the SoC's DDR-side bus logic runs on the MIG's extra 100 MHz output
  (`addn_ui_clkout1`), not on the 300 MHz UI clock. The SmartConnect has two clocks: 100 MHz on
  the SoC side, 300 MHz on the controller side.
- **Why:**
  - The Chisel bus logic failed timing at 300 MHz (−0.687 ns). At 100 MHz it passes
    (+3.847 ns). The SmartConnect's controller side and the MIG itself stay at 300 MHz, and that
    is where the remaining failures are.
  - Bandwidth is still ample: 256 bits × 100 MHz = 3.2 GB/s, against the core's 128 bits ×
    35 MHz = 0.56 GB/s.
  - Using a MIG clock instead of `clk_main` keeps the DDR side independent of core clock
    changes.

`fpga/rtl/chip_vcu118.sv`, the reset for the new clock domain:
```systemverilog
always_ff @(posedge ddr_axi_clk or posedge c0_ddr4_ui_clk_sync_rst) begin
  if (c0_ddr4_ui_clk_sync_rst) begin
    ddr_axi_rst_q <= '1;
  end else begin
    ddr_axi_rst_q <= {ddr_axi_rst_q[1:0], 1'b0};
  end
end
assign ddr_axi_rst = ddr_axi_rst_q[2];
```

### 2 GB address window

- **What:** the SmartConnect decodes 2 GB at `0x80000000`, the SoC's whole `ddr_mem` window.
- **Why:** until 2026-10-06 it decoded only 512 MB, so any access above `0x9FFFFFFF` got a decode
  error.

### Calibration status on GPIO bit 0

- **What:** the MIG's calibration-done signal is synchronized to `clk_main` and fed to GPIO
  input 0. It also drives LED2.
- **Why:** touching DDR before calibration hangs the bus, and only a reset recovers it. Software
  polls this bit first; the UART loader refuses DDR writes until it's set.

`fpga/rtl/chip_vcu118.sv`:
```systemverilog
(* ASYNC_REG = "TRUE" *) logic [1:0] ddr_cal_sync_q;
always_ff @(posedge clk or negedge rst_n) begin
  if (!rst_n) begin
    ddr_cal_sync_q <= '0;
  end else begin
    ddr_cal_sync_q <= {ddr_cal_sync_q[0], c0_init_calib_complete};
  end
end
assign gpio_in = {7'b0, ddr_cal_sync_q[1]};
```

### Tied off and trimmed

- **Control AXI port:** the SoC's DDR control port is tied off in `chip_vcu118.sv`. The VCU118
  block design has no control port to connect it to (no ECC).
- **`bg[1]`:** the wrapper has a 2-bit bank group, but this memory has one bank group and the
  board has one pin. Only `bg[0]` goes to a pin.

### Generated locally, not committed

- **What:** the two pre-synthesized checkpoints (`fpga/ip/ddr4_vcu118/dcp/*.dcp`) are gitignored.
  Each checkout generates them once with `gen_ddr4_ip.sh`, from the block design committed in
  `fpga/ip/ddr4_vcu118/bd/ddr_system_bd/`.
- **Why:** they contain synthesized Xilinx IP, which the Xilinx license doesn't allow
  redistributing. The internal Coral repo commits the MIG RTL; the open repo can't. The block
  design is only IP settings, so it can be committed.

### DDR4 pin constraints

- **What:** `fpga/ip/ddr4_vcu118/xdc/ddr4_vcu118_pins.xdc` places all 116 DDR4 pins with explicit
  `PACKAGE_PIN`s, taken from the board file.
- **Why:**
  - The MIG's generated `_board.xdc` uses `BOARD_PART_PIN`, which only works when the Vivado
    project has a board part set. FuseSoC sets only the FPGA part, so all 118 DDR4 ports came out
    unplaced.
  - Setting the board part would also work, but ties the build to where each Vivado version
    installs its board files.
- **Port rename:** the MIG constraints name the data mask `c0_ddr4_dm_dbi_n`; the block design
  wrapper calls it `dm_n`. The repo copy of `ddr_system_bd_ddr4_0_0.xdc` was renamed by hand (23
  places). Don't overwrite it with a freshly generated copy.
- `ddr_system_bd_ddr4_0_0_board.xdc` is still in the repo but isn't used by the build.

## Pins and I/O

| Interface | Pins | Bank, standard | Status |
|---|---|---|---|
| UART1 (console) | TX BB21, RX AW25 | LVCMOS18 | CP2105 USB-UART, in use |
| UART0 | BB22, AY25 | LVCMOS18 | Parked on the CP2105's CTS/RTS pins |
| Debug JTAG | PMOD0 (J53) pins 0–4: AY14, AY15, AW15, AV15, AV16 | 67, LVCMOS18 | Built in, never tested |
| SPI slave | PMOD1 (J52) pins 0–3: N28, M30, N30, P30 | 47, LVCMOS12 | Unused: no adapter |
| SPI master | PMOD1 (J52) pins 4–7: P29, L31, M31, R29 | 47, LVCMOS12 | Nothing attached |
| I2C | SCL AM24, SDA AL24 | LVCMOS18 | See the flag below |
| LEDs 0–6 | AT32, AV34, AY30, BB32, BF32, AU37, AV36 | LVCMOS12 | Status signals, below |

### UART swap

- **What:** UART1 gets the CP2105's real TX/RX pins; UART0 is parked on its CTS/RTS pins.
- **Why:**
  - Only one CP2105 channel reaches the FPGA; the other goes to the board's system controller.
  - The software console is UART1 (`fpga/sw/uart.c`, `0x40010000`), as on Nexus. The first pin
    mapping put UART0 on the real pins, which would have given no console output.

`fpga/pins_vcu118.xdc`:
```tcl
set_property -dict { PACKAGE_PIN BB21 IOSTANDARD LVCMOS18 } [get_ports { uart_tx_o[1] }];
set_property -dict { PACKAGE_PIN AW25 IOSTANDARD LVCMOS18 } [get_ports { uart_rx_i[1] }];
```

### Clocks on PMOD pins

- **What:** `CLOCK_DEDICATED_ROUTE FALSE` on the debug JTAG clock and the SPI slave clock.
- **Why:** PMOD pins aren't clock-capable, so placement failed (`Place 30-675`). Both clocks are
  slow (JTAG ≤ 500 kHz, SPI ≤ 12 MHz), so routing them through the fabric is safe. Nexus does the
  same for its camera clock.

```tcl
set_property CLOCK_DEDICATED_ROUTE FALSE [get_nets -of_objects [get_ports tck_i]]
set_property CLOCK_DEDICATED_ROUTE FALSE [get_nets -of_objects [get_ports spi_clk_i]]
```

### LEDs

| LED | Signal | Meaning |
|---|---|---|
| 0 | `io_halted` | Core executed a halt |
| 1 | `io_fault` | Core fault |
| 2 | `ddr_cal_complete_o` | DDR4 calibrated |
| 3 | `io_ddr_mem_axi_aw_ready` | DDR write address channel ready |
| 4 | `io_ddr_mem_axi_ar_ready` | DDR read address channel ready |
| 5 | `ddr_ui_clk` | MIG UI clock (debug) |
| 6 | `ddr_ui_clk_sync_rst` | MIG UI reset (debug) |

### Removed

- **Camera (ISP):** no camera on this demo. The ISP inputs are tied to 0 in `chip_vcu118.sv`. Its
  10 MHz clock is still generated, because the ISP is still inside `coralnpu_soc` and its clock
  crossings need a running clock.
- **SPI flash:**
  - **What:** the five `spim_flash_*` ports are gone; the SoC's flash master is tied off (MISO
    held at 1).
  - **Why:** no flash is wired to user pins. After the debug JTAG took five PMOD0 pins, chip
    select and the flash reset had been parked on two of the board's push buttons (BD23, BF22),
    driving outputs into switches that pull to 1.8 V when pressed.
  - **Consequence:** the upstream flash bootloader can't work. The VCU118 boot ROM holds the UART
    loader instead.
- **GPIO:** see the flag below.

## Flags

- **I2C on the board's main bus:** `i2c_scl`/`i2c_sda` are on AM24/AL24, `IIC_SCL_MAIN` and
  `IIC_SDA_MAIN` in the board file. This is the bus the board's own I2C devices hang off. Nothing
  in our software uses the I2C master, and nobody has checked that it can't disturb those devices.
- **GPIO removal reason is unverified:**
  - The GPIO ports (DIP switches B17, G16, J16, D21) were removed after a `DRC BIVB-1` I/O-bank
    error. The reason recorded at the time was "HP banks don't support LVCMOS12".
  - That reason is contradicted by the board file, which declares the DIP switches as `LVCMOS12`,
    and by the reset pin, which is `LVCMOS12` in the same bank and builds fine.
  - The original Vivado log no longer exists, so the real cause is unknown. GPIO isn't needed for
    the demo; only bit 0 is used, internally, for DDR calibration.

## Build integration

### FuseSoC core: `fpga/chip_vcu118.core`

- **Part:** `xcvu9p-flga2104-2L-e`. The capital L matters: an early plan had `-2-e`.
- **Top level:** `chip_vcu118`.
- **Files:** the VCU118 top level and clock files, `pins_vcu118.xdc`, the DDR4 core
  (`xilinx:virtual:ddr4_0`, provided by `fpga/ip/ddr4_vcu118/ddr4_vcu118.core`).
- **Defines:** same as Nexus: `FPGA_XILINX`, `USE_GENERIC`, `TB_SUPPORT`, `VLEN_128`,
  `ZVE32F_ON`.

### Bazel targets: `fpga/BUILD`

- `_VCU118_NAME_MAP` generates every combination of:

  | | Options |
  |---|---|
  | Memory | (none) = 8 KB / 32 KB TCMs; `_highmem` = 1 MB / 1 MB |
  | Build type | `bitstream`, `synth_only`, `elab_only` (minutes; catches RTL errors before a ~4 h build) |
  | Boot | (none) = boot from ITCM; `_rom` = boot from ROM |

- e.g. `//fpga:build_chip_vcu118_bitstream_highmem_rom`. All are tagged `manual`.
- **Vector subsystem only:** upstream Nexus now defaults to the matrix configuration; the VCU118
  builds the vector one.
- **ROM image:** `_VCU118_ROM_VMEM` puts the UART loader in the `_highmem_rom` ROM:

  ```python
  _VCU118_ROM_VMEM = {
      "vector_normal": (":rom_test_vmem", "$(location :rom_test_vmem)"),
      "vector_highmem": (":rom_uart_loader_highmem_vmem", "$(location :rom_uart_loader_highmem_vmem)"),
  }
  ```

- `archive_chip_vcu118_bitstream_*` targets copy a finished build into `fpga/bitstreams/`.

### Vivado hooks

- **DDR4 checkpoints:** `fpga/vivado_setup_hooks.tcl` sources
  `fpga/ip/ddr4_vcu118/vivado_ddr4_vcu118_setup.tcl` when it's in the build directory. That script
  adds the two checkpoints and the MIG timing constraints to the project.
- **Before `opt_design`:** `fpga/vivado_pre_opt_hooks_vcu118.tcl`, picked by
  `vivado_setup_hooks.tcl` when present:
  - runs the pin check (`check_pin_assignments.tcl`);
  - keeps the Nexus LSU `MUXF_REMAP` / `MAX_FANOUT` settings;
  - **drops the Nexus placement blocks** (`pblock_u_isp.tcl`, `pblock_u_ddr.tcl`). They are for
    the Nexus floorplan, and those files aren't in the VCU118 build.
- **No post-bitstream hook:** Nexus stitches DDR calibration firmware into the bitstream after
  `write_bitstream`, and its hook looks for `chip_nexus.bit`. The VCU118 checkpoint already
  contains the firmware, so the hook isn't registered.
