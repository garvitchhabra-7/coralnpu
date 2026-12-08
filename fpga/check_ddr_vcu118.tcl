# Read-only DDR4 MIG calibration check on an already-programmed VCU118.
# Does NOT program anything. Selects the JTAG cable by serial (shared host).
#
# Usage (repo root):
#   vivado -mode batch -source fpga/check_ddr_vcu118.tcl
#   vivado -mode batch -source fpga/check_ddr_vcu118.tcl -tclargs <ltxfile> <serial>
#
# The .ltx must match the bitstream on the board. Default: the one next to the
# newest archived loader bitstream, the same one program_vcu118.tcl programs by
# default (the last fpga/bitstreams/vcu118_highmem_rom_*/chip_vcu118.ltx).
# Default serial: set default_serial below to your board's JTAG cable
# (lsusb -v -d 0403:6014 | grep iSerial).

set default_serial "210308B76D4D"

# Folder names end in the build time, so the last one in sort order is the newest.
set archived [lsort [glob -nocomplain -types f [file join \
        [file dirname [file normalize [info script]]] \
        bitstreams vcu118_highmem_rom_* chip_vcu118.ltx]]]

if {[llength $argv] > 0} {
    set ltxfile [lindex $argv 0]
} elseif {[llength $archived] > 0} {
    set ltxfile [lindex $archived end]
} else {
    puts "ERROR: no probes file given and none archived in fpga/bitstreams/."
    exit 1
}
set serial [expr {[llength $argv] > 1 ? [lindex $argv 1] : $default_serial}]
puts "Probes file: $ltxfile"

if {![file exists $ltxfile]} {
    puts "ERROR: probes file not found: $ltxfile"
    exit 1
}
set ltxfile [file normalize $ltxfile]

open_hw_manager
connect_hw_server -quiet

set targets [get_hw_targets -quiet *$serial*]
if {[llength $targets] != 1} {
    puts "ERROR: expected exactly one JTAG target matching '$serial', got: $targets"
    disconnect_hw_server -quiet
    exit 1
}
if {[catch {open_hw_target [lindex $targets 0]} msg]} {
    puts "ERROR: could not open target: $msg"
    disconnect_hw_server -quiet
    exit 1
}

set device ""
foreach d [get_hw_devices -quiet] {
    if {[string match "xcvu9p*" [get_property PART $d]]} { set device $d }
}
if {$device eq ""} {
    puts "ERROR: no xcvu9p on this chain"
    close_hw_target
    disconnect_hw_server -quiet
    exit 1
}
current_hw_device $device

puts "Device : $device"
puts "Probes : $ltxfile"
set_property PROBES.FILE      $ltxfile $device
set_property FULL_PROBES.FILE $ltxfile $device
refresh_hw_device $device

set migs [get_hw_migs -quiet]
if {[llength $migs] == 0} {
    puts "ERROR: no MIG debug core found (wrong .ltx, or device not programmed with this bitstream?)"
} else {
    foreach m $migs {
        puts "\n================ $m ================"
        report_hw_mig $m
    }
}

close_hw_target
disconnect_hw_server -quiet
close_hw_manager -quiet
exit 0
