#!/bin/bash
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

# Generates the VCU118 DDR4 MIG and SmartConnect DCPs from bd/ddr_system_bd with Vivado (see
# GENERATING_DDR4_IP.md). Run it outside the Nix FHS shell, after
# `module load Vivado/2025.2`.
#
# Usage: gen_ddr4_ip.sh [-j jobs] [-b board part] [--install] <out dir>
#
# Writes into <out dir> (which must not exist yet):
#   dcp/      the two OOC checkpoints the bitstream build loads
#   rtl/      ddr_system_bd.v and ddr_system_bd_wrapper.v
#   xdc/      the MIG constraint files
#   bd/       the copy of bd/ddr_system_bd Vivado generated into
#   project/  the Vivado project, vivado.log
# With --install it also copies the DCPs into this directory's dcp/, which
# overwrites the ones there.

set -ue -o pipefail

usage() {
    echo "Usage: $0 [-j jobs] [-b board part] [--install] <out dir>" >&2
    exit 1
}

jobs=8
board_part="xilinx.com:vcu118:part0:2.4"
install=0
out_dir=""
while [[ "$#" -gt 0 ]]; do
    case "$1" in
        -j) jobs="$2"; shift 2 ;;
        -b) board_part="$2"; shift 2 ;;
        --install) install=1; shift ;;
        -*) usage ;;
        *) [[ -z "${out_dir}" ]] || usage; out_dir="$1"; shift ;;
    esac
done
[[ -n "${out_dir}" ]] || usage

if ! command -v vivado > /dev/null; then
    echo "ERROR: vivado is not on PATH (module load Vivado/2025.2)." >&2
    exit 1
fi
if [[ -e "${out_dir}" ]]; then
    echo "ERROR: ${out_dir} already exists." >&2
    exit 1
fi

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mkdir -p "${out_dir}"
out_dir="$(cd "${out_dir}" && pwd)"

# Vivado drops .Xil/ and its logs in the current directory.
cd "${out_dir}"
vivado -mode batch -nojournal -log "${out_dir}/vivado.log" \
    -source "${script_dir}/gen_ddr4_ip.tcl" \
    -tclargs "${out_dir}" "${jobs}" "${board_part}"

if [[ "${install}" -eq 1 ]]; then
    cp -v "${out_dir}"/dcp/*.dcp "${script_dir}/dcp/"
fi
echo "Done: ${out_dir}"
