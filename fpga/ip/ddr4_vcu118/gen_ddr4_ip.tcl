# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

# Loads the checked-in VCU118 DDR4 block design (bd/ddr_system_bd: MIG +
# SmartConnect), synthesizes its two IPs out of context and copies the results
# into <out dir>. Run it through gen_ddr4_ip.sh.
#
# Usage: vivado -mode batch -source gen_ddr4_ip.tcl -tclargs <out dir> <jobs> <board part>

if {[llength $argv] != 3} {
    error "usage: gen_ddr4_ip.tcl <out dir> <jobs> <board part>"
}
lassign $argv out_dir jobs board_part
set out_dir [file normalize $out_dir]
set proj_dir "${out_dir}/project"
set script_dir [file dirname [file normalize [info script]]]

create_project ddr4_gen $proj_dir -part xcvu9p-flga2104-2L-e
if {[llength [get_board_parts -quiet $board_part]] == 0} {
    error "board part $board_part is not installed; available: [get_board_parts -quiet *vcu118*]"
}
set_property BOARD_PART $board_part [current_project]

# Vivado writes generated files next to the .bd, so work on a copy. It must be
# outside the project directory, or add_files refuses it (filemgmt 20-1381).
file mkdir "${out_dir}/bd"
file copy "${script_dir}/bd/ddr_system_bd" "${out_dir}/bd/ddr_system_bd"
add_files "${out_dir}/bd/ddr_system_bd/ddr_system_bd.bd"
set bd_file [get_files -quiet ddr_system_bd.bd]
if {[llength $bd_file] != 1} {
    error "could not add ${out_dir}/bd/ddr_system_bd/ddr_system_bd.bd to the project"
}
open_bd_design $bd_file

# The SoC maps 2 GB of DDR at 0x80000000; a smaller segment gives decode errors.
set seg [get_bd_addr_segs -of_objects [get_bd_addr_spaces S00_AXI_0]]
if {[llength $seg] != 1} {
    error "expected one address segment on S00_AXI_0, got: $seg"
}
puts "INFO: S00_AXI_0 segment [get_property offset $seg] range [get_property range $seg]"
# Vivado reports both as hex byte values (range 0x080000000 = 2 GB).
if {[get_property offset $seg] != 0x80000000 || [get_property range $seg] != 0x80000000} {
    error "S00_AXI_0 segment must be 2G at 0x80000000"
}
set s00_freq [get_property CONFIG.FREQ_HZ [get_bd_intf_ports S00_AXI_0]]
if {$s00_freq != 100000000} {
    error "S00_AXI_0 FREQ_HZ is $s00_freq, expected 100000000"
}

validate_bd_design
set wrapper [make_wrapper -files $bd_file -top]
add_files -norecurse $wrapper
generate_target all $bd_file

# OOC synthesis of the two IPs (the top-level synth_1 is not needed).
create_ip_run $bd_file
set runs {}
foreach ip {ddr_system_bd_ddr4_0_0 ddr_system_bd_smartconnect_0_0} {
    lappend runs [get_runs ${ip}_synth_1]
}
launch_runs $runs -jobs $jobs
foreach run $runs {
    wait_on_run $run
    if {[get_property PROGRESS $run] ne "100%"} {
        error "$run failed: [get_property STATUS $run]"
    }
}

foreach d {dcp rtl xdc} {
    file mkdir "${out_dir}/${d}"
}
foreach ip {ddr_system_bd_ddr4_0_0 ddr_system_bd_smartconnect_0_0} {
    set run [get_runs ${ip}_synth_1]
    file copy -force "[get_property DIRECTORY $run]/${ip}.dcp" "${out_dir}/dcp/"
    set xci [get_files ${ip}.xci]
    foreach xdc [get_files -quiet -all -of_objects $xci -filter {FILE_TYPE == XDC}] {
        file copy -force $xdc "${out_dir}/xdc/"
    }
}
file copy -force $wrapper "${out_dir}/rtl/"
foreach f [get_files -all ddr_system_bd.v] {
    # The synth/ copy is the "IP block netlist" checked in as rtl/ddr_system_bd.v.
    if {[string match */synth/* $f]} {
        file copy -force $f "${out_dir}/rtl/"
    }
}

puts "INFO: DDR4 IP written to ${out_dir}"
