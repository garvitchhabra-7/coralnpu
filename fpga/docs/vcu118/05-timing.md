# VCU118 Timing

Where timing stands, what was fixed and how, and what's left.

**In one line:** the core clock (`clk_main`, 35 MHz) and the SoC's DDR side meet timing. The
design as a whole doesn't: the remaining failures are all inside the DDR4 block (MIG +
SmartConnect). They were deferred by decision on 2026-10-07, and the board works anyway.

## Files

| File | What |
|---|---|
| `fpga/pins_vcu118.xdc` | Clock groups, the group A `set_max_delay` block, ISP false paths, fan-out limits |
| `fpga/ip/ddr4_vcu118/xdc/ddr_system_bd_ddr4_0_0.xdc` | The MIG's own timing constraints (generated, then hand-edited) |
| `fpga/ip/ddr4_vcu118/vivado_ddr4_vcu118_setup.tcl` | Adds the DDR4 checkpoints and the MIG XDC to the project |
| `fpga/report_cdc_vcu118.tcl` | Offline CDC report on a routed checkpoint; the evidence for group A |
| `fpga/BUILD` | `_VCU118_CLOCK_FREQUENCY_MHZ = "35"` |
| `fpga/bitstreams/<build>/chip_vcu118_timing_summary_routed.rpt` | Archived timing report of each build (gitignored) |

## Current state

Build `fpga/bitstreams/vcu118_highmem_rom_2026-10-07_183310/`, the bitstream in use.

- **Whole design:** WNS −1.557 ns, 614 failing setup endpoints. Hold is clean. 2 pulse-width
  failures (−0.095 ns).
- **By clock:**

  | Clock(s) | Frequency | Setup WNS | Failing endpoints | Group |
  |---|---|---|---|---|
  | `clk_main` | 35.04 MHz | +1.457 ns | 0 | Core |
  | `mmcm_clkout1` (`addn_ui_clkout1`) | 100 MHz | +3.096 ns | 0 | SoC DDR side |
  | `clk_main` ↔ `clk_aon` / `clk_spim_unbuf` | – | +5.797 ns or better | 0 | A (fixed) |
  | `mmcm_clkout0` (MIG UI clock) | 300 MHz | −1.078 ns | 611 | B |
  | `c0_sys_clk_p` → `mmcm_clkout0` / `mmcm_clkout6` | – | −1.557 / −0.997 ns | 3 | C |

- **Why it works anyway:**
  - The loader checks every region it writes with a read-back CRC, DDR included.
  - MobileNet v2 reads its 4 MB of weights from DDR on every inference, and gave sensible results
    on all 12 test images.
  - Corruption from group B would most likely show up as a CRC mismatch or garbage output. Neither
    has been seen. It's still a risk, not a guarantee.

## History

| Build | Change | Whole-design result |
|---|---|---|
| 2026-09-24 | 50 MHz | WNS −2.356 ns, 8592 failing (`clk_main` −2.356, MIG UI −0.855, 3 hold) |
| 2026-09-25 | 40 MHz | WNS −1.398 ns, 110 failing; `clk_main` clean; hold clean |
| 2026-10-05 | ROM boot | `clk_main` −0.347 ns (37, host bridge → 4 MB SRAM); MIG UI −0.687; C −1.673 |
| 2026-10-06 | 35 MHz, DDR side on 100 MHz, 2 GB window | WNS −2.351 ns, 1538 failing: `clk_main` +2.200, DDR side +3.847, **new** A −2.351 (791), B −1.715 (708) |
| 2026-10-07 | Group A constraint | WNS −1.557 ns, 614 failing: A fixed, B −1.078, C −1.557 / −0.997 |

- The 2026-09-24 numbers are from the notes; that report wasn't archived.
- `clk_main` slack moves between builds by about 1 ns with placement alone (+2.200 → +1.457 ns at
  the same 35 MHz). Don't read small changes as the effect of an edit.

## What was fixed

### Core clock: 35 MHz

- **What:** `clk_main` lowered from 50 to 40 to 35 MHz.
- **Why:** the worst path, host bridge → 4 MB SRAM, has 22 logic levels and is mostly routing,
  because the SRAM spans the FPGA's dies. Details in `03-hardware.md`, "Core clock".

### SoC DDR side: 100 MHz

- **What:** the SoC's DDR-side bus logic moved off the 300 MHz MIG UI clock onto the MIG's
  100 MHz `addn_ui_clkout1`. The SmartConnect does the clock conversion.
- **Why:** the Chisel bus logic couldn't meet 300 MHz. Details in `03-hardware.md`, "SoC DDR side
  on 100 MHz".

### Group A: crossings between clocks from the same MMCM

- **What:** `clk_main`, `clk_aon` (10 MHz, ISP) and the 100 MHz SPI master clock all come from one
  MMCM, so Vivado times their crossings as synchronous. A `set_max_delay -datapath_only` bounds
  only the data path instead.
- **Why:**
  - At 40 MHz the clock edges were always at least 5 ns apart, so these paths passed. At 35.04 MHz
    the closest edges are 0.208 ns apart, and that became the requirement: 827 paths failed.
  - That requirement is meaningless here. `report_cdc_vcu118.tcl` on the 2026-10-06 checkpoint
    showed every one of the 827 paths ends in a Chisel async FIFO capture register, a Gray-pointer
    or valid synchronizer, or the `SpiMaster` reset synchronizer.
  - No round frequency between 25 and 40 MHz gives clean ratios, so a constraint, not another
    frequency.
- **Why not `set_clock_groups -asynchronous`:** that would drop the paths entirely. The
  `max_delay` still bounds the async FIFO data path, to the 10 ns period of the fastest clock.

`fpga/pins_vcu118.xdc`:
```tcl
set vcu118_mmcm_side_clks [get_clocks -of_objects [get_pins {i_clkgen/i_clkgen/pll/CLKOUT4 i_clkgen/i_clkgen/pll/CLKOUT2}]]
set_max_delay -datapath_only 10.000 -from [get_clocks clk_main] -to $vcu118_mmcm_side_clks
set_max_delay -datapath_only 10.000 -from $vcu118_mmcm_side_clks -to [get_clocks clk_main]
```
- The SPI clock is looked up by pin because Vivado derives its name (`clk_spim_unbuf`).

### Other constraints in `pins_vcu118.xdc`

- **Asynchronous clock groups:** the board clock (and everything derived from it), the DDR4
  reference clock (and the MIG's clocks), the SPI slave clock and the JTAG clock. Same as Nexus,
  minus the camera clock.

  `fpga/pins_vcu118.xdc`:
  ```tcl
  set_clock_groups -asynchronous \
    -group [get_clocks -include_generated_clocks sys_clk_pin] \
    -group [get_clocks -include_generated_clocks c0_sys_clk_p] \
    -group [get_clocks spi_clk_i] \
    -group [get_clocks jtag_tck_i]
  ```
  `clk_main` and `addn_ui_clkout1` are in different groups, so the SoC's own DDR clock crossing
  isn't timed; it's a Chisel async crossing.
- **ISP false paths** and the DDR write-data `MAX_FANOUT 16`: copied from Nexus. The ISP is tied
  off on the VCU118 but still in the netlist.

## What's left

### Group C: MIG reset synchronizer (the cheap one)

- **Paths:** both end at the first flop of a MIG-internal reset synchronizer, 98 % routing.

  | From → to | Slack |
  |---|---|
  | `u_ddr4_infrastructure/rst_async_riu_div_reg` → `rst_div_sync_r_reg[0]` | −1.557 ns |
  | `u_ddr4_infrastructure/rst_async_riu_div_reg` → `rst_riu_sync_r_reg[0]` | −0.997 ns |

- **Cause:** the MIG XDC already false-paths exactly these two, but Vivado drops those lines.

  `fpga/ip/ddr4_vcu118/xdc/ddr_system_bd_ddr4_0_0.xdc`:
  ```tcl
  set_false_path -from [get_pins  */rst_async_riu_div_reg/C] -to [get_pins */rst_div_sync_r_reg[0]/D]
  ...
  set_false_path -from [get_pins  */rst_async_riu_div_reg/C] -to [get_pins */rst_riu_sync_r_reg[0]/D]
  ```
  `impl_runme.log`:
  ```
  CRITICAL WARNING: [Vivado 12-4739] set_false_path:No valid object(s) found for '-from [get_pins */rst_async_riu_div_reg/C]'.
  ```
  - 32 lines of this XDC hit the same warning: lines 257–258 and 277–306 (`set_false_path` and
    `set_max_delay` on RIU, calibration and reset logic).
- **Likely reason the patterns don't match:** the XDC was written to be scoped to the MIG, as
  Vivado does in an IP flow. Our hook adds it to the project as a plain top-level constraint file,
  so `*/...` is resolved from the top, where these cells are five levels down
  (`i_ddr4/ddr_system_bd_i/ddr4_0/inst/u_ddr4_infrastructure/...`).

  `fpga/ip/ddr4_vcu118/vivado_ddr4_vcu118_setup.tcl`:
  ```tcl
  add_files -fileset constrs_1 -quiet ${ddr4_xdc_dir}/ddr_system_bd_ddr4_0_0.xdc
  ```
- **Proposed fix (untested):** scope the file to the MIG in that hook, e.g.
  `set_property SCOPED_TO_REF ddr_system_bd_ddr4_0_0 [get_files .../ddr_system_bd_ddr4_0_0.xdc]`.
- **Check before a ~4 h build:** this can be tried offline. Open the routed checkpoint, read the
  XDC with `read_xdc -ref ddr_system_bd_ddr4_0_0`, and see whether the 12-4739 warnings go away and
  `report_timing_summary` clears group C.
- The same fix may also restore other MIG exceptions that are being dropped. Re-check group B
  afterwards.

### Group B: 300 MHz MIG UI domain

- **What fails:** 611 endpoints. The worst paths are in the SmartConnect's controller side
  (`s00_aw_node` / `s00_w_node` payload FIFOs, distributed-RAM reads); others are in the MIG's
  `u_ddr_ui`. Mostly routing.
- **Why:** this logic stays at 300 MHz (512-bit, with a 3:1 clock-conversion FIFO) in a congested
  design.
- **Fix options, in order:**
  1. **Fix group C first and re-check:** some dropped MIG exceptions may cover these paths.
  2. **DDR4-1600 instead of 2400:** regenerate the MIG for a 200 MHz UI clock (5 ns). Bandwidth is
     still far above what the core uses. Check that `addn_ui_clkout1` stays at 100 MHz.
  3. **A pblock** keeping the SmartConnect and MIG UI logic next to the DDR4 banks.
- **Shrinking the 4 MB SRAM is no longer a free option:** the notes ranked it first, to ease
  congestion. MobileNet v2 now puts its 2.80 MB tensor arena in SRAM (`.extbss`), so it can't
  shrink much without moving the arena.

### Pulse width: 2 failures

- **What:** "Min Skew" on two `RXTX_BITSLICE` sites in the MIG's DDR4 PHY
  (`u_ddr_xiphy/byte_num[5]`, `byte_num[3]`), −0.095 and −0.017 ns.
- Not our logic: it's inside the MIG PHY. Calibration passes. The cause hasn't been investigated.

## Utilization

From `chip_vcu118_utilization_placed.rpt`, current build:

| Resource | Used | % |
|---|---|---|
| LUTs | 515,303 | 43.6 % |
| Registers | 154,071 | 6.5 % |
| BRAM tiles | 1563.5 | 72.4 % |
| URAM | 0 | 0 % |
| DSPs | 189 | 2.8 % |

- LUTs per die (SLR0/1/2): 52.5 % / 53.2 % / 25.1 %.
- SLR crossings: 7683 between SLR2 and SLR1, 1579 between SLR1 and SLR0.
- BRAM is the tight resource: the 4 MB SRAM alone is about 1000 RAMB36, plus the 1 MB + 1 MB TCMs.

## Reading a timing report

Worst slack per clock pair:
```bash
R=fpga/bitstreams/vcu118_highmem_rom_2026-10-07_183310/chip_vcu118_timing_summary_routed.rpt
awk '/^From Clock:/{f=$3} /^  To Clock:/{t=$3} /^Slack \(VIOLATED\)/{if(!seen[f" "t]++)print f" -> "t": "$4}' $R
```

Constraints Vivado dropped:
```bash
grep "12-4739" fpga/bitstreams/<build>/impl_runme.log
```

- The "Design Timing Summary", "Intra Clock Table" and "Inter Clock Table" sections of the
  report give the per-clock numbers used above.

## Flags

- **`03-hardware.md` quotes +2.200 ns for `clk_main` at 35 MHz.** That was the 2026-10-06 build; the
  current one is +1.457 ns. Both pass.
- **Group C fix is a lead, not a result:** the warning and the matching XDC lines are confirmed.
  The scoping fix is not, and the exact scope (`SCOPED_TO_REF` vs `SCOPED_TO_CELLS`, and which
  cell) still has to be found by the offline check.
- **The 2026-09-24 (50 MHz) numbers** come from the notes only.
