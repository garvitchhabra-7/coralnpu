# Full reset of the VCU118 from the host: reprograms the FPGA with the ROM UART
# loader bitstream, so the loader comes back up as after power-on (DDR is
# recalibrated, which takes about a second). Use it when CPU_RESET is out of
# reach, e.g. when a program hangs and cannot return to the loader.
#
# A thin wrapper around program_vcu118.tcl (board selection by cable serial,
# part and DONE checks); only the default bitstream differs.
#
# Usage, from the repo root:
#   vivado -mode batch -nojournal -nolog -source fpga/reprogram_vcu118.tcl
#   vivado ... -source fpga/reprogram_vcu118.tcl -tclargs <bitfile>
#   vivado ... -source fpga/reprogram_vcu118.tcl -tclargs <bitfile> <serial>

set here [file dirname [file normalize [info script]]]
set loader_bit [file join $here bitstreams vcu118_highmem_rom_2026-10-07_183310 chip_vcu118.bit]

if {[llength $argv] == 0} {
    set argv [list $loader_bit]
}
set argc [llength $argv]

source [file join $here program_vcu118.tcl]
