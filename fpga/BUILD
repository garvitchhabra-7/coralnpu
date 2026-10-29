# Copyright 2025 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

load("@bazel_skylib//rules:common_settings.bzl", "string_list_flag")
load("@coralnpu_host_cpus//:defs.bzl", "MAKE_JOBS", "VERILATOR_THREADS")
load("@coralnpu_hw//third_party/python:requirements.bzl", "requirement")
load("@internal_check//:status.bzl", internal_exists = "FOLDER_EXISTS")
load("@lowrisc_opentitan_gh//rules:fusesoc.bzl", "fusesoc_build")
load("@rules_python//python:defs.bzl", "py_binary", "py_library", "py_test")
load("//rules:coralnpu_v2.bzl", "collect_coralnpu_elfs", "coralnpu_v2_binary")
load("//rules:coralnpu_v2_sim_test.bzl", "coralnpu_v2_sim_test")
load("//rules:utils.bzl", "cc_embed_data", "generate_cc_arrays", "template_rule")

package(default_visibility = ["//visibility:public"])

_MATRIX_CLOCK_FREQUENCY_MHZ = "30"

_VECTOR_CLOCK_FREQUENCY_MHZ = "50"

_CLOCK_FREQUENCY_MHZ = _MATRIX_CLOCK_FREQUENCY_MHZ

# VCU118 closes clk_main timing at ~44.7 MHz max (WNS -2.356 ns at 50 MHz).
# 40 MHz failed by -0.347 ns on 2026-10-05 (host bridge -> 4 MB SRAM path), so
# use 35 MHz (MMCM gives 1200/34.25 = 35.04 MHz) until the SRAM path is fixed.
_VCU118_CLOCK_FREQUENCY_MHZ = "35"

_ISP_CLOCK_FREQUENCY_MHZ = "10"

_SPIM_CLOCK_FREQUENCY_MHZ = "100"

filegroup(
    name = "rtl_files_common",
    srcs = glob(["**/*.sv"]) + glob(["**/*.core"]) + [
        "//fpga/ip/coralnpu_tlul:rtl_files",
        "//fpga/ip/display_dpi:rtl_files",
        "//fpga/ip/gpio_dpi:rtl_files",
        "//fpga/ip/i2c_master:rtl_files",
        "//fpga/ip/ispyocto:rtl_files",
        "//fpga/ip/s25fl512s_dpi:rtl_files",
        "//fpga/ip/spi_dpi_master:rtl_files",
        "//fpga/rtl:rtl_files",
    ],
)

filegroup(
    name = "rtl_files",
    srcs = [
        ":rtl_files_common",
        "//fpga/ip/coralnpu_chisel_subsystem_default:rtl_files",
        "//fpga/ip/coralnpu_chisel_subsystem_highmem:rtl_files",
    ],
)

VERILATOR_OPTIONS_COMMON = [
    "-Wno-ALWCOMBORDER",
    "-Wno-WIDTHEXPAND",
    "-Wno-WIDTHTRUNC",
    "-Wno-UNUSEDSIGNAL",
    "-Wno-UNUSEDPARAM",
    "-Wno-VARHIDDEN",
    # TODO: The MULTIDRIVEN warnings are caused by the `prim_arbiter_fixed`
    # module and the `tlul_fifo_sync` module. We should investigate these
    # modules and fix the underlying issues.
    # "-Wno-MULTIDRIVEN",
    "-Wno-UNOPTTHREADS",
    "-Wno-GENUNNAMED",
    "-Wno-DECLFILENAME",
    "-Wno-ASCRANGE",
    "-DRVFI",
    "-DUSE_GENERIC",
    "-DUSE_DPI_MEMORY",
    "-DTB_SUPPORT",
    # RVV
    "-DVLEN_128",
    "-DZVE32F_ON",
    "-Wno-BLKANDNBLK",
    "-Wno-CASEX",
    # allows verilator to ignore timing code in rtl
    # eg: "out <= #1 RESET_STATE;"
    "--no-timing",
    # Runtime Verilator sim thread count. Populated at workspace-fetch time
    # from `nproc` (capped at 8, since past that Verilator typically hits
    # scheduling overhead). Override at build time with
    # `--//fpga:verilator_options_default=...` or your own string_list_flag.
    "--threads {}".format(VERILATOR_THREADS),
]

string_list_flag(
    name = "verilator_options_vector_normal",
    build_setting_default = VERILATOR_OPTIONS_COMMON,
)

string_list_flag(
    name = "verilator_options_vector_highmem",
    build_setting_default = [
        "-CFLAGS \"-DCHISEL_SUBSYSTEM_HIGHMEM\"",
    ] + VERILATOR_OPTIONS_COMMON,
)

string_list_flag(
    name = "verilator_options_matrix_normal",
    build_setting_default = [
        "-DZVT_ON",
    ] + VERILATOR_OPTIONS_COMMON,
)

string_list_flag(
    name = "verilator_options_matrix_highmem",
    build_setting_default = [
        "-CFLAGS \"-DCHISEL_SUBSYSTEM_HIGHMEM\"",
        "-DZVT_ON",
    ] + VERILATOR_OPTIONS_COMMON,
)

string_list_flag(
    name = "verilator_options_default",
    build_setting_default = VERILATOR_OPTIONS_COMMON,
)

string_list_flag(
    name = "verilator_options_highmem",
    build_setting_default = [
        "-CFLAGS \"-DCHISEL_SUBSYSTEM_HIGHMEM\"",
        "-DZVT_ON",
    ] + VERILATOR_OPTIONS_COMMON,
)

# `make -j` for Verilator's C++ compile. Detected from `nproc` at
# workspace-fetch time; override with `--//fpga:make_options=-jN`.
string_list_flag(
    name = "make_options",
    build_setting_default = [
        "-j{}".format(MAKE_JOBS),
    ],
)

cc_embed_data(
    name = "add_uint32_m1_bin_header",
    srcs = [":add_uint32_m1_bin"],
    var_name = "add_uint32_m1_bin",
)

cc_library(
    name = "clk",
    srcs = ["sw/clk.c"],
    hdrs = ["sw/clk.h"],
)

cc_library(
    name = "uart",
    srcs = ["sw/uart.c"],
    hdrs = ["sw/uart.h"],
    deps = [":clk"],
)

cc_library(
    name = "gpio",
    srcs = ["sw/gpio.c"],
    hdrs = ["sw/gpio.h"],
)

cc_library(
    name = "spi",
    srcs = ["sw/spi.c"],
    hdrs = ["sw/spi.h"],
    deps = [":clk"],
)

cc_library(
    name = "i2c",
    srcs = ["sw/i2c.c"],
    hdrs = ["sw/i2c.h"],
    deps = [":clk"],
)

cc_library(
    name = "dma",
    srcs = ["sw/dma.c"],
    hdrs = ["sw/dma.h"],
)

# For programs loaded with uart_loader.py: when main returns, jump back to the
# ROM loader instead of halting, so the next load needs no CPU_RESET.
# alwayslink keeps the .fini_array entry, which nothing references by name.
cc_library(
    name = "return_to_loader",
    srcs = [
        "sw/return_to_loader.c",
        "sw/return_to_loader_fini.S",
    ],
    hdrs = ["sw/return_to_loader.h"],
    alwayslink = True,
    deps = [":uart"],
)

coralnpu_v2_binary(
    name = "clk_test",
    srcs = ["sw/clk_test.c"],
    deps = [
        ":clk",
        ":uart",
    ],
)

cc_library(
    name = "display_hal",
    srcs = ["sw/display_hal.c"],
    deps = [
        ":gpio",
        ":spi",
        "//third_party/waveshare_display",
    ],
    alwayslink = 1,
)

cc_library(
    name = "display_renderer",
    srcs = ["sw/display_renderer.cc"],
    hdrs = ["sw/display_renderer.h"],
    deps = [
        ":display_hal",
        ":dma",
        ":gpio",
        ":spi",
        "//third_party/waveshare_display",
    ],
)

cc_library(
    name = "spi_flash",
    srcs = ["sw/spi_flash.c"],
    hdrs = ["sw/spi_flash.h"],
    deps = [
        ":clk",
        ":dma",
        ":gpio",
        ":spi",
    ],
)

coralnpu_v2_binary(
    name = "display_test",
    srcs = ["sw/display_test.cc"],
    dtcm_size_kbytes = 1024,
    itcm_size_kbytes = 1024,
    deps = [
        ":display_hal",
        ":gpio",
        ":spi",
        "//third_party/waveshare_display",
    ],
)

coralnpu_v2_binary(
    name = "add_uint32_m1",
    srcs = ["sw/add_uint32_m1.cc"],
    deps = [":uart"],
)

coralnpu_v2_binary(
    name = "spi_test",
    srcs = ["sw/spi_test.cc"],
    deps = [
        ":spi",
        ":uart",
    ],
)

coralnpu_v2_binary(
    name = "gpio_test",
    srcs = ["sw/gpio_test.cc"],
    deps = [
        ":gpio",
        ":uart",
    ],
)

coralnpu_v2_sim_test(
    name = "trivial_pass_sim_test",
    srcs = ["sw/trivial_pass_test.cc"],
    # Pinned to the SPI loader path so we keep regression coverage of the
    # spi2tlul ELF-load bridge. Every other coralnpu_v2_sim_test uses the
    # default backdoor loader.
    loader = "spi",
    deps = [":uart"],
)

coralnpu_v2_sim_test(
    name = "clk_sim_test",
    srcs = ["sw/clk_test.c"],
    deps = [
        ":clk",
        ":uart",
    ],
)

coralnpu_v2_sim_test(
    name = "trivial_pass_highmem_sim_test",
    srcs = ["sw/trivial_pass_test.cc"],
    highmem = True,
    deps = [":uart"],
)

coralnpu_v2_sim_test(
    name = "dma_sim_test",
    srcs = ["sw/dma_test.cc"],
    sim_timeout = 120,
    deps = [
        ":dma",
        ":uart",
    ],
)

coralnpu_v2_binary(
    name = "flash_tool",
    srcs = [
        "sw/flash_tool.c",
        "sw/flash_tool_status.h",
    ],
    dtcm_size_kbytes = 1024,
    itcm_size_kbytes = 1024,
    deps = [
        ":spi",
        ":spi_flash",
        ":uart",
    ],
)

py_binary(
    name = "flash_tool_sim_test",
    srcs = ["sw/flash_tool_sim_test.py"],
    args = [
        "$(location :flash_tool.elf)",
        "--sim_timeout",
        "600",
    ],
    data = [
        ":copy_chip_verilator_highmem_binary",
        ":flash_tool.elf",
    ],
    main = "sw/flash_tool_sim_test.py",
    deps = [
        ":flash_tool_lib",
        "//utils/coralnpu_soc_loader:spi_driver",
        requirement("pyelftools"),
        "@bazel_tools//tools/python/runfiles",
    ],
)

py_library(
    name = "flash_tool_lib",
    srcs = ["sw/flash_tool_lib.py"],
    visibility = ["//visibility:public"],
)

py_test(
    name = "flash_tool_test",
    srcs = ["sw/flash_tool_test.py"],
    deps = [
        ":flash_tool_lib",
    ],
)

py_binary(
    name = "flash_tool_ftdi",
    srcs = ["sw/flash_tool_ftdi.py"],
    data = [
        ":flash_tool.elf",
    ],
    main = "sw/flash_tool_ftdi.py",
    deps = [
        ":flash_tool_lib",
        "//coralnpu_test_utils:ftdi_spi_master_lib",
        "//coralnpu_test_utils:run_binary",
        "@bazel_tools//tools/python/runfiles",
        requirement("pyelftools"),
    ],
)

coralnpu_v2_sim_test(
    name = "spi_flash_sim_test",
    srcs = ["sw/spi_flash_test.cc"],
    sim_timeout = 600,
    deps = [
        ":gpio",
        ":spi",
        ":spi_flash",
        ":uart",
    ],
)

coralnpu_v2_binary(
    name = "i2c_camera_test",
    srcs = ["sw/i2c_camera_test.cc"],
    deps = [
        ":i2c",
        ":uart",
    ],
)

coralnpu_v2_binary(
    name = "i2c_camera_test_highmem",
    srcs = ["sw/i2c_camera_test.cc"],
    dtcm_size_kbytes = 1024,
    itcm_size_kbytes = 1024,
    deps = [
        ":i2c",
        ":uart",
    ],
)

coralnpu_v2_binary(
    name = "timer",
    srcs = ["sw/timer.cc"],
    deps = [":uart"],
)

coralnpu_v2_binary(
    name = "isp_cam_test",
    srcs = [
        "sw/isp_cam_test.c",
        "sw/yocto_isp_register_address.h",
    ],
    deps = [":uart"],
)

filegroup(
    name = "add_uint32_m1_bin",
    srcs = [":add_uint32_m1"],
    output_group = "bin_file",
)

filegroup(
    name = "rom_test_vmem",
    srcs = [":rom_test"],
    output_group = "vmem_file",
)

filegroup(
    name = "rom_test_highmem_vmem",
    srcs = [":rom_test_highmem"],
    output_group = "vmem_file",
)

# Configurations for all 4 variants:
# 1. Vector Normal: 50 MHz, ITCM 8KB, DTCM 32KB, Vector only
# 2. Vector Highmem: 50 MHz, ITCM 1024KB, DTCM 1024KB, Vector only
# 3. Matrix Normal: 30 MHz, ITCM 8KB, DTCM 32KB, Matrix (VME enabled)
# 4. Matrix Highmem: 30 MHz, ITCM 1024KB, DTCM 1024KB, Matrix (VME enabled)
_ALL_CONFIGS = [
    {
        "name": "vector_normal",
        "suffix": "_vector_normal",
        "chisel_core": "//fpga/ip/coralnpu_chisel_subsystem_default:coralnpu_chisel_subsystem_default.core",
        "chisel_rtl": "//fpga/ip/coralnpu_chisel_subsystem_default:rtl_files",
        "verilator_options": ":verilator_options_vector_normal",
        "clock_frequency_mhz": _VECTOR_CLOCK_FREQUENCY_MHZ,
        "itcm": "8",
        "dtcm": "32",
        "rom_vmem": ":rom_test_vmem",
        "rom_vmem_file": "$(location :rom_test_vmem)",
        "zvt_flags": [],
    },
    {
        "name": "vector_highmem",
        "suffix": "_vector_highmem",
        "chisel_core": "//fpga/ip/coralnpu_chisel_subsystem_highmem:coralnpu_chisel_subsystem_highmem.core",
        "chisel_rtl": "//fpga/ip/coralnpu_chisel_subsystem_highmem:rtl_files",
        "verilator_options": ":verilator_options_vector_highmem",
        "clock_frequency_mhz": _VECTOR_CLOCK_FREQUENCY_MHZ,
        "itcm": "1024",
        "dtcm": "1024",
        "rom_vmem": ":rom_test_highmem_vmem",
        "rom_vmem_file": "$(location :rom_test_highmem_vmem)",
        "zvt_flags": [],
    },
    {
        "name": "matrix_normal",
        "suffix": "_matrix_normal",
        "chisel_core": "//fpga/ip/coralnpu_chisel_subsystem_matrix:coralnpu_chisel_subsystem_matrix.core",
        "chisel_rtl": "//fpga/ip/coralnpu_chisel_subsystem_matrix:rtl_files",
        "verilator_options": ":verilator_options_matrix_normal",
        "clock_frequency_mhz": _MATRIX_CLOCK_FREQUENCY_MHZ,
        "itcm": "8",
        "dtcm": "32",
        "rom_vmem": ":rom_test_vmem",
        "rom_vmem_file": "$(location :rom_test_vmem)",
        "zvt_flags": ["--ZVT_ON=true"],
    },
    {
        "name": "matrix_highmem",
        "suffix": "_matrix_highmem",
        "chisel_core": "//fpga/ip/coralnpu_chisel_subsystem_matrix_highmem:coralnpu_chisel_subsystem_matrix_highmem.core",
        "chisel_rtl": "//fpga/ip/coralnpu_chisel_subsystem_matrix_highmem:rtl_files",
        "verilator_options": ":verilator_options_matrix_highmem",
        "clock_frequency_mhz": _MATRIX_CLOCK_FREQUENCY_MHZ,
        "itcm": "1024",
        "dtcm": "1024",
        "rom_vmem": ":rom_test_highmem_vmem",
        "rom_vmem_file": "$(location :rom_test_highmem_vmem)",
        "zvt_flags": ["--ZVT_ON=true"],
    },
]

_MEM_CONFIGS = _ALL_CONFIGS

_NEXUS_CONFIGS = _ALL_CONFIGS

# Boot modes to generate for each memory variant
_BOOT_MODES = [
    {
        "name": "itcm",
        "suffix": "",
        "is_rom": False,
    },
    {
        "name": "rom",
        "suffix": "_rom",
        "is_rom": True,
    },
]

CORALNPU_SOC_SRCS_COMMON = [
    ":rtl_files_common",
    "@lowrisc_opentitan_gh//hw/dv/sv:dv_macros",
    "@lowrisc_opentitan_gh//hw/dv:verilator_files",
    "@lowrisc_opentitan_gh//hw:check_tool_requirements.py",
    "@lowrisc_opentitan_gh//hw:lint/tools/verilator/common.vlt",
    "@lowrisc_opentitan_gh//hw:lint/tools/verilator/comportable.vlt",
    "@lowrisc_opentitan_gh//hw:rtl_files",
    "@lowrisc_opentitan_gh//hw:tool_requirements.py",
    "@lowrisc_opentitan_gh//hw:vendor/lint/pulp_riscv_dbg.vlt",
    "@lowrisc_opentitan_gh//hw:vendor/pulp_riscv_dbg/debug_rom/debug_rom.sv",
    "@lowrisc_opentitan_gh//hw:vendor/pulp_riscv_dbg/debug_rom/debug_rom_one_scratch.sv",
    "@lowrisc_opentitan_gh//hw:vendor/pulp_riscv_dbg/src/dm_csrs.sv",
    "@lowrisc_opentitan_gh//hw:vendor/pulp_riscv_dbg/src/dm_mem.sv",
    "@lowrisc_opentitan_gh//hw:vendor/pulp_riscv_dbg/src/dm_pkg.sv",
    "@lowrisc_opentitan_gh//hw:vendor/pulp_riscv_dbg/src/dm_sba.sv",
    "@lowrisc_opentitan_gh//hw:vendor/pulp_riscv_dbg/src/dm_top.sv",
    "@lowrisc_opentitan_gh//hw:vendor/pulp_riscv_dbg/src/dmi_cdc.sv",
    "@lowrisc_opentitan_gh//hw:vendor/pulp_riscv_dbg/src/dmi_jtag.sv",
    "@lowrisc_opentitan_gh//hw:vendor/pulp_riscv_dbg/src/dmi_jtag_tap.sv",
    "@lowrisc_opentitan_gh//hw:verilator_files",
    "main.cc",
]

CORALNPU_SOC_CORES_COMMON = [
    ":coralnpu_soc.core",
    ":coralnpu_soc_pkg.core",
    ":racl_pkg.core",
    "@lowrisc_opentitan_gh//hw:check_tool_requirements.core",
]

VERILATOR_COMMON_SRCS = CORALNPU_SOC_SRCS_COMMON + [
    "//fpga/ip/spi_dpi_master:dpi_files",
    "//fpga/ip/display_dpi:dpi_files",
    "//fpga/ip/gpio_dpi:dpi_files",
    "//fpga/ip/s25fl512s_dpi:dpi_files",
    "//hdl/verilog:dpi_files",
    "@lowrisc_opentitan_gh//hw:dpi_files",
]

VERILATOR_COMMON_CORES = [
    ":chip_verilator.core",
    "//hdl/verilog:sram_backdoor.core",
    "//fpga/ip/i2c_master:i2c_master.core",
    "//fpga/ip/spi_dpi_master:spi_dpi_master.core",
    "//fpga/ip/display_dpi:display_dpi.core",
    "//fpga/ip/gpio_dpi:gpio_dpi.core",
    "//fpga/ip/s25fl512s_dpi:s25fl512s_dpi.core",
    "@lowrisc_opentitan_gh//hw/dv:dpi/uartdpi/uartdpi.core",
    "@lowrisc_opentitan_gh//hw/dv:dpi/uartdpi/uartdpi_sv.core",
    "@lowrisc_opentitan_gh//hw/dv:dpi/jtagdpi/jtagdpi.core",
    "@lowrisc_opentitan_gh//hw/dv:dpi/jtagdpi/jtagdpi_sv.core",
    "//fpga/ip/ispyocto:ispyocto_core",
]

# Generate Verilator build targets
_VERILATOR_NAME_MAP = {
    "build_chip_verilator" + m["suffix"] + b["suffix"]: {
        "cores": CORALNPU_SOC_CORES_COMMON + VERILATOR_COMMON_CORES + [m["chisel_core"]],
        "srcs": VERILATOR_COMMON_SRCS + [m["chisel_rtl"]] + ([m["rom_vmem"]] if b["is_rom"] else []),
        "verilator_options": m["verilator_options"],
        "flags": [
            "--ClockFrequencyMhz=" + m["clock_frequency_mhz"],
            "--IspClockFrequencyMhz=" + _ISP_CLOCK_FREQUENCY_MHZ,
            "--SpimClockFrequencyMhz=" + m["clock_frequency_mhz"],
            "--ItcmSizeKBytes=" + m["itcm"],
            "--DtcmSizeKBytes=" + m["dtcm"],
        ] + ([
            "--EnableAutoboot=1",
            "--BootAddr=268435456",
        ] if b["is_rom"] else []),
    }
    for m in _MEM_CONFIGS
    for b in _BOOT_MODES
}

template_rule(
    fusesoc_build,
    _VERILATOR_NAME_MAP,
    make_options = ":make_options",
    output_groups = {
        "binary": ["com.google.coralnpu_fpga_chip_verilator_0.1/sim-verilator/Vchip_verilator"],
    },
    systems = ["com.google.coralnpu:fpga:chip_verilator:0.1"],
    target = "sim",
)

# Verilator target aliases:
# - Default targets (no suffix), `_matrix`, and `_highmem` alias to the matrix_highmem target.
# - `_vector` aliases point to the vector_normal target.
[
    alias(
        name = alias_name,
        actual = target_name,
    )
    for alias_name, target_name in [
        ("build_chip_verilator", ":build_chip_verilator_matrix_highmem"),
        ("build_chip_verilator_default", ":build_chip_verilator_matrix_highmem"),
        ("build_chip_verilator_matrix", ":build_chip_verilator_matrix_highmem"),
        ("build_chip_verilator_highmem", ":build_chip_verilator_matrix_highmem"),
        ("build_chip_verilator_vector", ":build_chip_verilator_vector_normal"),
        ("build_chip_verilator_rom", ":build_chip_verilator_matrix_highmem_rom"),
        ("build_chip_verilator_default_rom", ":build_chip_verilator_matrix_highmem_rom"),
        ("build_chip_verilator_matrix_rom", ":build_chip_verilator_matrix_highmem_rom"),
        ("build_chip_verilator_highmem_rom", ":build_chip_verilator_matrix_highmem_rom"),
        ("build_chip_verilator_vector_rom", ":build_chip_verilator_vector_normal_rom"),
    ]
]

DDR_CORES = [
    "//internal/fpga/ip/ddr4:ddr4.core",
    "//internal/fpga/ip/ddr4_phy:ddr4_phy.core",
] if internal_exists else [
    "//fpga/ip/ddr4_stub:ddr4_stub.core",
]

DDR_SRCS = [
    "//internal/fpga/ip/ddr4:elf_files",
    "//internal/fpga/ip/ddr4:rtl_files",
    "//internal/fpga/ip/ddr4_phy:rtl_files",
] if internal_exists else [
    "//fpga/ip/ddr4_stub:rtl_files",
]

VIVADO_HOOKS = [
    "vivado_setup_hooks.tcl",
    "vivado_hook_write_bitstream_post.tcl",
    "check_pin_assignments.tcl",
    "vivado_pre_opt_hooks.tcl",
    "vivado_post_place_hooks.tcl",
    "vivado_post_route_hooks.tcl",
    "pblock_u_isp.tcl",
    "pblock_u_ddr.tcl",
]

VIVADO_HOOKS_VCU118 = [
    "vivado_setup_hooks.tcl",
    "vivado_hook_write_bitstream_post.tcl",
    "check_pin_assignments.tcl",
    "vivado_pre_opt_hooks_vcu118.tcl",
]

NEXUS_COMMON_SRCS = CORALNPU_SOC_SRCS_COMMON + [
    "pins_nexus.xdc",
] + VIVADO_HOOKS + DDR_SRCS

NEXUS_COMMON_CORES = [
    ":chip_nexus.core",
    "//fpga/ip/i2c_master:i2c_master.core",
    "//fpga/ip/ispyocto:ispyocto_core",
] + DDR_CORES

# Generate Nexus build targets (bitstream, synth_only, and elab_only)
_NEXUS_NAME_MAP = {
    "build_chip_nexus_" + build_type + c["suffix"] + b["suffix"]: {
        "cores": CORALNPU_SOC_CORES_COMMON + NEXUS_COMMON_CORES + [c["chisel_core"]],
        "srcs": NEXUS_COMMON_SRCS + [c["chisel_rtl"]] + ([c["rom_vmem"]] if b["is_rom"] else []),
        "flags": [
            "--ClockFrequencyMhz=" + c["clock_frequency_mhz"],
            "--IspClockFrequencyMhz=" + _ISP_CLOCK_FREQUENCY_MHZ,
            "--SpimClockFrequencyMhz=" + _SPIM_CLOCK_FREQUENCY_MHZ,
            "--ItcmSizeKBytes=" + c["itcm"],
            "--DtcmSizeKBytes=" + c["dtcm"],
        ] + c["zvt_flags"] + ([
            "--EnableAutoboot=1",
            "--MemInitFile=" + c["rom_vmem_file"],
            "--BootAddr=268435456",
        ] if b["is_rom"] else []) + (["--pnr=none"] if build_type in ("synth_only", "elab_only") else []),
        "target": "elab" if build_type == "elab_only" else "synth",
    }
    for c in _NEXUS_CONFIGS
    for b in _BOOT_MODES
    for build_type in [
        "bitstream",
        "synth_only",
        "elab_only",
    ]
}

template_rule(
    fusesoc_build,
    _NEXUS_NAME_MAP,
    output_groups = {
        "all": ["com.google.coralnpu_fpga_chip_nexus_0.1/"],
    },
    systems = ["com.google.coralnpu:fpga:chip_nexus:0.1"],
    tags = ["manual"],
)

# Nexus target aliases:
# - Default targets (no suffix), `_matrix`, and `_highmem` alias to the 30 MHz matrix highmem bitstream.
# - `_vector` and `_default` alias to the 50 MHz vector normal bitstream.
[
    alias(
        name = "build_chip_nexus_" + build_type + alias_suffix,
        actual = ":build_chip_nexus_" + build_type + target_suffix,
        tags = ["manual"],
    )
    for build_type in [
        "bitstream",
        "synth_only",
        "elab_only",
    ]
    for alias_suffix, target_suffix in [
        ("", "_matrix_highmem"),
        ("_matrix", "_matrix_highmem"),
        ("_highmem", "_matrix_highmem"),
        ("_vector", "_vector_normal"),
        ("_default", "_vector_normal"),
        ("_rom", "_matrix_highmem_rom"),
        ("_matrix_rom", "_matrix_highmem_rom"),
        ("_highmem_rom", "_matrix_highmem_rom"),
        ("_vector_rom", "_vector_normal_rom"),
        ("_default_rom", "_vector_normal_rom"),
    ]
]
DDR_VCU118_CORES = [
    "//fpga/ip/ddr4_vcu118:ddr4_vcu118.core",
]

DDR_VCU118_SRCS = [
    "//fpga/ip/ddr4_vcu118:rtl_files",
]

# VCU118 targets
VCU118_COMMON_SRCS = CORALNPU_SOC_SRCS_COMMON + [
    "pins_vcu118.xdc",
] + VIVADO_HOOKS_VCU118 + DDR_VCU118_SRCS

VCU118_COMMON_CORES = [
    ":chip_vcu118.core",
    "//fpga/ip/i2c_master:i2c_master.core",
    "//fpga/ip/ispyocto:ispyocto_core",
] + DDR_VCU118_CORES

# VCU118 builds the vector (RVV only) subsystem for now. Suffixes keep the original
# target names: build_chip_vcu118_* (8 KB / 32 KB) and build_chip_vcu118_*_highmem.
_VCU118_MEM_CONFIGS = [
    dict(c, suffix = suffix)
    for c in _ALL_CONFIGS
    for name, suffix in [
        ("vector_normal", ""),
        ("vector_highmem", "_highmem"),
    ]
    if c["name"] == name
]

# VCU118 ROM images: no SPI flash on VCU118, so the highmem ROM holds the UART loader
# (sw/rom_uart_loader.c) instead of the flash bootloader. Default mem config keeps the
# upstream image.
_VCU118_ROM_VMEM = {
    "vector_normal": (":rom_test_vmem", "$(location :rom_test_vmem)"),
    "vector_highmem": (":rom_uart_loader_highmem_vmem", "$(location :rom_uart_loader_highmem_vmem)"),
}

# Generate VCU118 build targets (bitstream, synth_only, and elab_only)
_VCU118_NAME_MAP = {
    "build_chip_vcu118_" + build_type + m["suffix"] + b["suffix"]: {
        "cores": CORALNPU_SOC_CORES_COMMON + VCU118_COMMON_CORES + [m["chisel_core"]],
        "srcs": VCU118_COMMON_SRCS + [m["chisel_rtl"]] + ([_VCU118_ROM_VMEM[m["name"]][0]] if b["is_rom"] else []),
        "flags": [
            "--ClockFrequencyMhz=" + _VCU118_CLOCK_FREQUENCY_MHZ,
            "--IspClockFrequencyMhz=" + _ISP_CLOCK_FREQUENCY_MHZ,
            "--SpimClockFrequencyMhz=" + _SPIM_CLOCK_FREQUENCY_MHZ,
            "--ItcmSizeKBytes=" + m["itcm"],
            "--DtcmSizeKBytes=" + m["dtcm"],
        ] + ([
            "--EnableAutoboot=1",
            "--MemInitFile=" + _VCU118_ROM_VMEM[m["name"]][1],
            "--BootAddr=268435456",
        ] if b["is_rom"] else []) + (["--pnr=none"] if build_type in ("synth_only", "elab_only") else []),
        "target": "elab" if build_type == "elab_only" else "synth",
    }
    for m in _VCU118_MEM_CONFIGS
    for b in _BOOT_MODES
    for build_type in [
        "bitstream",
        "synth_only",
        "elab_only",
    ]
}

template_rule(
    fusesoc_build,
    _VCU118_NAME_MAP,
    output_groups = {
        "all": ["com.google.coralnpu_fpga_chip_vcu118_0.1/"],
    },
    systems = ["com.google.coralnpu:fpga:chip_vcu118:0.1"],
    tags = ["manual"],
)

# Builds a VCU118 bitstream (if needed) and copies it, with its reports, into
# fpga/bitstreams/vcu118<mem><boot>_<build timestamp>/, e.g.
#   bazelisk run //fpga:archive_chip_vcu118_bitstream_highmem_rom
[
    sh_binary(
        name = "archive_chip_vcu118_bitstream" + m["suffix"] + b["suffix"],
        srcs = ["archive_vcu118_bitstream.sh"],
        args = [
            "vcu118" + m["suffix"] + b["suffix"],
            "$(rootpath :build_chip_vcu118_bitstream{}{})".format(m["suffix"], b["suffix"]),
        ] + (["$(rootpath {})".format(_VCU118_ROM_VMEM[m["name"]][0])] if b["is_rom"] else []),
        data = [
            ":build_chip_vcu118_bitstream" + m["suffix"] + b["suffix"],
        ] + ([_VCU118_ROM_VMEM[m["name"]][0]] if b["is_rom"] else []),
        tags = ["manual"],
    )
    for m in _VCU118_MEM_CONFIGS
    for b in _BOOT_MODES
]

filegroup(
    name = "chip_verilator_binary",
    srcs = [":build_chip_verilator_vector_normal"],
    output_group = "binary",
)

genrule(
    name = "copy_chip_verilator_binary",
    srcs = [":chip_verilator_binary"],
    outs = ["Vchip_verilator"],
    cmd = "cp $< $@",
)

filegroup(
    name = "chip_verilator_highmem_binary",
    srcs = [":build_chip_verilator_highmem"],
    output_group = "binary",
)

genrule(
    name = "copy_chip_verilator_highmem_binary",
    srcs = [":chip_verilator_highmem_binary"],
    outs = ["Vchip_verilator_highmem"],
    cmd = "cp $< $@",
)

filegroup(
    name = "chip_verilator_rom_binary",
    srcs = [":build_chip_verilator_vector_normal_rom"],
    output_group = "binary",
)

genrule(
    name = "copy_chip_verilator_rom_binary",
    srcs = [":chip_verilator_rom_binary"],
    outs = ["Vchip_verilator_rom"],
    cmd = "cp $< $@",
)

filegroup(
    name = "chip_verilator_highmem_rom_binary",
    srcs = [":build_chip_verilator_highmem_rom"],
    output_group = "binary",
)

genrule(
    name = "copy_chip_verilator_highmem_rom_binary",
    srcs = [":chip_verilator_highmem_rom_binary"],
    outs = ["Vchip_verilator_highmem_rom"],
    cmd = "cp $< $@",
)

genrule(
    name = "gen_flash_boot_bin",
    srcs = [":trivial_pass_sim_test_binary.elf"],
    outs = ["flash_boot.bin"],
    cmd = "$(location sw/rom_boot/make_flash_image.py) $< $@",
    tools = ["sw/rom_boot/make_flash_image.py"],
)

py_test(
    name = "rom_boot_sim_test",
    timeout = "long",
    srcs = [
        "sw/rom_boot/make_flash_image.py",
        "sw/rom_boot/rom_boot_sim_test.py",
    ],
    args = [
        "--sim_binary",
        "coralnpu_hw/fpga/Vchip_verilator_rom",
        "--rom_vmem",
        "coralnpu_hw/fpga/rom_test.vmem",
        "--flash_image",
        "coralnpu_hw/fpga/flash_boot.bin",
        "--sim_timeout",
        "600",
    ],
    data = [
        ":copy_chip_verilator_rom_binary",
        ":flash_boot.bin",
        ":rom_test.elf",
        ":rom_test_vmem",
    ],
    main = "sw/rom_boot/rom_boot_sim_test.py",
    tags = ["exclusive"],
    deps = [
        "//utils/coralnpu_soc_loader:spi_driver",
        "@bazel_tools//tools/python/runfiles",
    ],
)

genrule(
    name = "gen_flash_boot_highmem_bin",
    srcs = [":trivial_pass_highmem_sim_test_binary.elf"],
    outs = ["flash_boot_highmem.bin"],
    cmd = "$(location sw/rom_boot/make_flash_image.py) $< $@",
    tools = ["sw/rom_boot/make_flash_image.py"],
)

py_test(
    name = "rom_boot_highmem_sim_test",
    timeout = "long",
    srcs = [
        "sw/rom_boot/make_flash_image.py",
        "sw/rom_boot/rom_boot_sim_test.py",
    ],
    args = [
        "--sim_binary",
        "coralnpu_hw/fpga/Vchip_verilator_highmem_rom",
        "--rom_vmem",
        "coralnpu_hw/fpga/rom_test_highmem.vmem",
        "--flash_image",
        "coralnpu_hw/fpga/flash_boot_highmem.bin",
        "--sim_timeout",
        "600",
    ],
    data = [
        ":copy_chip_verilator_highmem_rom_binary",
        ":flash_boot_highmem.bin",
        ":rom_test_highmem.elf",
        ":rom_test_highmem_vmem",
    ],
    main = "sw/rom_boot/rom_boot_sim_test.py",
    tags = ["exclusive"],
    deps = [
        "//utils/coralnpu_soc_loader:spi_driver",
        "@bazel_tools//tools/python/runfiles",
    ],
)

# Ensure bazel clean is run if internal dir is added or removed from tree
py_test(
    name = "check_pins_test",
    srcs = ["check_pins.py"],
    args = [
        "--xdc",
        "$(location pins_nexus.xdc)",
    ] + ([
        "--xdc",
        "$(location //internal/fpga/ip/ddr4:pins_ddr.xdc)",
    ] if internal_exists else []) + [
        "--sv",
        "$(location //fpga/rtl:chip_nexus.sv)",
    ],
    data = [
        "pins_nexus.xdc",
        "//fpga/rtl:chip_nexus.sv",
    ] + (["//internal/fpga/ip/ddr4:pins_ddr.xdc"] if internal_exists else []),
    main = "check_pins.py",
)

# Rules to available ispyocto and axi2sramcrs in the sandbox
cc_library(
    name = "rom_boot_crt0",
    srcs = ["sw/rom_boot/crt0.S"],
    target_compatible_with = ["//platforms/cpu:coralnpu_v2"],
)

coralnpu_v2_binary(
    name = "rom_test",
    srcs = ["sw/rom_boot/main.c"],
    crt = ":rom_boot_crt0",
    linker_script = "sw/rom_boot/rom.ld",
    deps = [
        ":dma",
        ":spi_flash",
        ":uart",
    ],
)

coralnpu_v2_binary(
    name = "rom_test_highmem",
    srcs = ["sw/rom_boot/main.c"],
    crt = ":rom_boot_crt0",
    linker_script = "sw/rom_boot/rom_highmem.ld",
    deps = [
        ":dma",
        ":spi_flash",
        ":uart",
    ],
)

# Standalone ROM-resident test for VCU118: runs straight from ROM with autoboot.
# VCU118 has no SPI flash, so the flash bootloader (rom_test_highmem) cannot work there.
coralnpu_v2_binary(
    name = "rom_hello_highmem",
    srcs = ["sw/rom_hello_test.c"],
    crt = ":rom_boot_crt0",
    linker_script = "sw/rom_boot/rom_highmem.ld",
    deps = [
        ":clk",
        ":uart",
    ],
)

filegroup(
    name = "rom_hello_highmem_vmem",
    srcs = [":rom_hello_highmem"],
    output_group = "vmem_file",
)

# ROM-resident DDR4 test for VCU118 (porting plan task 7.4). Same banner and
# heartbeat as rom_hello_highmem, plus DDR write/read-back tests.
coralnpu_v2_binary(
    name = "rom_ddr_test_highmem",
    srcs = ["sw/rom_ddr_test.c"],
    crt = ":rom_boot_crt0",
    linker_script = "sw/rom_boot/rom_highmem.ld",
    deps = [
        ":clk",
        ":gpio",
        ":uart",
    ],
)

filegroup(
    name = "rom_ddr_test_highmem_vmem",
    srcs = [":rom_ddr_test_highmem"],
    output_group = "vmem_file",
)

# ROM UART loader for VCU118: the host (uart_loader.py) writes programs and
# data into ITCM/DTCM/SRAM/DDR over UART1 and starts them. Keeps its RAM in the
# top 64 KB of DTCM (rom_loader_highmem.ld).
coralnpu_v2_binary(
    name = "rom_uart_loader_highmem",
    srcs = ["sw/rom_uart_loader.c"],
    crt = ":rom_boot_crt0",
    linker_script = "sw/rom_boot/rom_loader_highmem.ld",
    deps = [
        ":clk",
        ":dma",
        ":gpio",
        ":uart",
    ],
)

filegroup(
    name = "rom_uart_loader_highmem_vmem",
    srcs = [":rom_uart_loader_highmem"],
    output_group = "vmem_file",
)

# Host side of the ROM UART loader. uart_loader.py also runs without Bazel, with
# a plain python3, as long as uart_loader_lib.py sits next to it.
py_library(
    name = "uart_loader_lib",
    srcs = ["uart_loader_lib.py"],
    # Only imported by bundled(), i.e. under Bazel.
    deps = ["@bazel_tools//tools/python/runfiles"],
)

py_binary(
    name = "uart_loader",
    srcs = ["uart_loader.py"],
    deps = [":uart_loader_lib"],
)

# Fake port and loader for the tests below and the MobileNet ones.
py_library(
    name = "loader_fakes",
    testonly = True,
    srcs = ["loader_fakes.py"],
    deps = [":uart_loader_lib"],
)

py_test(
    name = "uart_loader_lib_test",
    size = "small",
    srcs = ["uart_loader_lib_test.py"],
    deps = [
        ":loader_fakes",
        ":uart_loader_lib",
    ],
)

# First program to load with uart_loader.py.
coralnpu_v2_binary(
    name = "uart_loader_hello",
    srcs = ["sw/uart_loader_hello.c"],
    dtcm_size_kbytes = 1024,
    itcm_size_kbytes = 1024,
    deps = [
        ":clk",
        ":return_to_loader",
        ":uart",
    ],
)

# bazel run //fpga:uart_loader_hello_run: builds uart_loader_hello, loads and
# starts it, and exits 0 once it prints PASS. Checks the loader end to end.
py_binary(
    name = "uart_loader_hello_run",
    srcs = ["uart_loader.py"],
    args = [
        "--bundled-elf=$(rlocationpath :uart_loader_hello.elf)",
        "--expect=PASS",
    ],
    data = [":uart_loader_hello.elf"],
    main = "uart_loader.py",
    deps = [":uart_loader_lib"],
)

# MobileNet int8, loaded with uart_loader.py; the images come from DDR (see
# sw/mobilenet_vcu118.cc and mobilenet_prep.py). Two models from one source:
# v1 0.25 (mobilenet_vcu118*) and v2 1.0 (mobilenet_v2_vcu118*, -DMODEL_MOBILENET_V2).
_MOBILENET_VCU118_COMMON_DEPS = [
    ":clk",
    ":gpio",
    ":return_to_loader",
    ":uart",
    "@tflite_micro//tensorflow/lite/micro:micro_framework",
    "@tflite_micro//tensorflow/lite/micro:micro_profiler_interface",
    "@tflite_micro//tensorflow/lite/micro:op_resolvers",
]

_MOBILENET_VCU118_DEPS = _MOBILENET_VCU118_COMMON_DEPS + [
    "//demos/npu_image_classification:mobilenet_v1_0_25_224_int8_lib",
]

coralnpu_v2_binary(
    name = "mobilenet_vcu118",
    srcs = ["sw/mobilenet_vcu118.cc"],
    dtcm_size_kbytes = 1024,
    itcm_size_kbytes = 1024,
    deps = _MOBILENET_VCU118_DEPS + [
        "//sw/opt:rvv_opt",
        "//sw/opt/litert-micro:conv",
        "//sw/opt/litert-micro:depthwise_conv",
    ],
)

# Reference kernels, to tell kernel problems from memory problems.
coralnpu_v2_binary(
    name = "mobilenet_vcu118_scalar",
    srcs = ["sw/mobilenet_vcu118.cc"],
    copts = ["-DSCALAR_ONLY"],
    dtcm_size_kbytes = 1024,
    itcm_size_kbytes = 1024,
    deps = _MOBILENET_VCU118_DEPS,
)

# MobileNet v2 1.0 224 int8 (Arm ML-Zoo, http_file in MODULE.bazel). 4 MB, so
# the array goes to DDR (.ddr_data at 0x80000000), which the loader sends as
# an ELF segment like any other.
generate_cc_arrays(
    name = "mobilenet_v2_1_0_224_int8_cc",
    src = "@mobilenet_v2_int8_model//file",
    out = "mobilenet_v2_1_0_224_int8.cc",
    section = "ddr_data",
)

generate_cc_arrays(
    name = "mobilenet_v2_1_0_224_int8_h",
    src = "@mobilenet_v2_int8_model//file",
    out = "mobilenet_v2_1_0_224_int8.h",
    section = "ddr_data",
)

cc_library(
    name = "mobilenet_v2_1_0_224_int8_lib",
    srcs = [":mobilenet_v2_1_0_224_int8_cc"],
    hdrs = [":mobilenet_v2_1_0_224_int8_h"],
)

_MOBILENET_V2_VCU118_DEPS = _MOBILENET_VCU118_COMMON_DEPS + [
    ":mobilenet_v2_1_0_224_int8_lib",
]

# RVV depthwise, reference conv (see the top of sw/mobilenet_vcu118.cc).
# No .vmem: the model at 0x80000000 makes the flat .bin 2 GB, too big for
# srec_cat, and the loader only needs the .elf. Build the .elf target; the
# plain target still writes that 2 GB .bin.
coralnpu_v2_binary(
    name = "mobilenet_v2_vcu118",
    srcs = ["sw/mobilenet_vcu118.cc"],
    copts = ["-DMODEL_MOBILENET_V2"],
    dtcm_size_kbytes = 1024,
    enable_vmem = False,
    itcm_size_kbytes = 1024,
    deps = _MOBILENET_V2_VCU118_DEPS + [
        "//sw/opt:rvv_opt",
        "//sw/opt/litert-micro:depthwise_conv",
    ],
)

coralnpu_v2_binary(
    name = "mobilenet_v2_vcu118_scalar",
    srcs = ["sw/mobilenet_vcu118.cc"],
    copts = [
        "-DMODEL_MOBILENET_V2",
        "-DSCALAR_ONLY",
    ],
    dtcm_size_kbytes = 1024,
    enable_vmem = False,
    itcm_size_kbytes = 1024,
    deps = _MOBILENET_V2_VCU118_DEPS,
)

# Host side of the MobileNet run. mobilenet_lib needs Pillow/numpy only for
# preprocess_image(), so decode also works with a plain python3.
py_library(
    name = "mobilenet_lib",
    srcs = ["mobilenet_lib.py"],
    deps = [":uart_loader_lib"],
)

_IMAGENET_LABELS = "//demos/npu_image_classification:models/imagenet_labels.txt"

# bazel run //fpga:mobilenet[_v2]_run[_scalar] -- IMAGES...: builds the ELF,
# loads it and the images through the ROM UART loader, decodes the results.
# Per-image wait: v1 ~25 s; v2 measured 301 s (RVV depthwise, 2026-10-27), x1.5.
[py_binary(
    name = "mobilenet%s_run%s" % (model, suffix),
    srcs = ["mobilenet_run.py"],
    args = [
        "--bundled-elf=$(rlocationpath :mobilenet%s_vcu118%s.elf)" % (model, suffix),
        "--bundled-labels=$(rlocationpath %s)" % _IMAGENET_LABELS,
        "--seconds-per-image=%d" % seconds_per_image,
    ],
    data = [
        ":mobilenet%s_vcu118%s.elf" % (model, suffix),
        _IMAGENET_LABELS,
    ],
    main = "mobilenet_run.py",
    deps = [
        ":mobilenet_lib",
        ":uart_loader_lib",
        requirement("numpy"),
        requirement("Pillow"),
    ],
) for model, seconds_per_image in [
    ("", 30),
    ("_v2", 450),
] for suffix in [
    "",
    "_scalar",
]]

# Sample images, downloaded by Bazel (http_file in MODULE.bazel).
# bazel run //fpga:fetch_mobilenet_images copies them to
# fpga/mobilenet_images/jpg/, which git ignores.
filegroup(
    name = "mobilenet_sample_images",
    srcs = ["@mobilenet_image_%s//file" % name for name in [
        "grace_hopper",
        "labrador",
        "red_sunflower",
        "cat_on_snow",
        "parrot",
        "hot_dog",
        "owl",
    ]],
)

py_binary(
    name = "fetch_mobilenet_images",
    srcs = ["fetch_mobilenet_images.py"],
    args = ["$(rlocationpaths :mobilenet_sample_images)"],
    data = [":mobilenet_sample_images"],
    deps = [":uart_loader_lib"],
)

# Decoding, batch layout and inputs; logs in testdata/ are cut from board runs.
py_test(
    name = "mobilenet_lib_test",
    size = "small",
    srcs = ["mobilenet_lib_test.py"],
    data = glob(["testdata/mobilenet_*.log"]) + [_IMAGENET_LABELS],
    env = {"MOBILENET_LABELS": "$(rlocationpath %s)" % _IMAGENET_LABELS},
    deps = [":mobilenet_lib"],
)

# The runner's board sequence against a recording fake loader.
py_test(
    name = "mobilenet_run_test",
    size = "small",
    srcs = [
        "mobilenet_run.py",
        "mobilenet_run_test.py",
    ],
    data = glob(["testdata/mobilenet_*.log"]),
    main = "mobilenet_run_test.py",
    deps = [
        ":loader_fakes",
        ":mobilenet_lib",
        ":uart_loader_lib",
    ],
)

# The samples' input CRC32s with the pinned Pillow/numpy, against the README.
# Needs the http_file downloads (network or Bazel's cache).
py_test(
    name = "mobilenet_samples_test",
    size = "small",
    srcs = ["mobilenet_samples_test.py"],
    data = [
        "mobilenet_images/README.md",
        ":mobilenet_sample_images",
    ],
    env = {"MOBILENET_SAMPLES": "$(rlocationpaths :mobilenet_sample_images)"},
    deps = [
        ":mobilenet_lib",
        requirement("numpy"),
        requirement("Pillow"),
    ],
)

py_binary(
    name = "mobilenet_prep",
    srcs = ["mobilenet_prep.py"],
    args = ["--bundled-labels=$(rlocationpath %s)" % _IMAGENET_LABELS],
    data = [_IMAGENET_LABELS],
    deps = [
        ":mobilenet_lib",
        requirement("numpy"),
        requirement("Pillow"),
    ],
)

genrule(
    name = "unpack_ispyocto",
    srcs = ["@ispyocto//:ispyocto_rtl_files"],
    outs = ["ispyocto_unpacked.done"],
    cmd = "mkdir -p ispyocto_unpacked && cp -r $(locations @ispyocto//:ispyocto_rtl_files) ispyocto_unpacked/ && touch $@",
)

collect_coralnpu_elfs()
