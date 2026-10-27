#!/usr/bin/env python3
# Licensed under the Apache License, Version 2.0, see LICENSE for details.
# SPDX-License-Identifier: Apache-2.0
"""Host side of the VCU118 ROM UART loader (fpga/sw/rom_uart_loader.c).

Writes an ELF's loadable segments and/or raw data files into ITCM, DTCM, SRAM
or DDR over the board's USB-UART, checks every region with a CRC computed by
the core, starts the program and prints its console output.

Standard library only: runs with a plain python3 (no Bazel needed), or as
//fpga:uart_loader. The protocol and the client are in uart_loader_lib.py,
which must sit next to this file.

Examples:
  # Load and run a program, then show its output for 10 s:
  ./fpga/uart_loader.py --elf path/to/uart_loader_hello.elf
  # The same, with Bazel building the ELF first:
  bazel run //fpga:uart_loader_hello_run
  # Load an image into DDR without starting anything:
  ./fpga/uart_loader.py --data image.bin@0x80100000
  # Verilator sim: use the pty the uartdpi prints:
  ./fpga/uart_loader.py --port /dev/pts/7 --time-scale 1000 \
      --elf ... --expect PASS
"""

import argparse
import os
import sys

# Bazel runs Python with PYTHONSAFEPATH, and a plain run may start anywhere, so
# put this file's directory (where uart_loader_lib.py is) on the path.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import uart_loader_lib as ul  # pylint: disable=wrong-import-position


def parse_data_arg(arg):
    path, sep, addr = arg.rpartition("@")
    if not sep:
        raise argparse.ArgumentTypeError("expected FILE@ADDR, got %r" % arg)
    with open(ul.user_path(path), "rb") as f:
        return int(addr, 0), f.read()


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument(
        "--port",
        default=ul.default_port(),
        help="default: the VCU118 CP2105 interface 1 (now %(default)s)"
    )
    parser.add_argument(
        "--baud",
        type=int,
        default=ul.DEFAULT_BAUD,
        help="rate for the transfer (default 115200, which needs no switch; "
        "921600 does not work on the VCU118)"
    )
    parser.add_argument("--elf", help="program to load (PT_LOAD segments)")
    # Set by BUILD targets that bundle a program: its $(rlocationpath).
    parser.add_argument("--bundled-elf", help=argparse.SUPPRESS)
    parser.add_argument(
        "--data",
        type=parse_data_arg,
        action="append",
        default=[],
        metavar="FILE@ADDR",
        help="raw file to load at ADDR (repeatable)"
    )
    parser.add_argument(
        "--entry",
        type=lambda x: int(x, 0),
        help="entry point (default: the ELF's)"
    )
    parser.add_argument(
        "--no-go",
        action="store_true",
        help="load only, don't start the program"
    )
    parser.add_argument(
        "--monitor",
        type=float,
        default=10.0,
        metavar="SECONDS",
        help="how long to show console output after GO "
        "(default 10; 0 = don't)"
    )
    parser.add_argument(
        "--expect",
        help="stop monitoring when this text appears; exit 1 "
        "if it doesn't within --monitor seconds"
    )
    parser.add_argument(
        "--time-scale",
        type=float,
        default=1.0,
        help="multiply all protocol timeouts (e.g. 1000 for "
        "the Verilator sim)"
    )
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    loads = list(args.data)
    entry = args.entry
    elf = ul.user_path(args.elf) if args.elf else (
        ul.bundled(args.bundled_elf) if args.bundled_elf else None
    )
    if elf:
        print("program: %s" % ul.describe_program(elf))
        elf_entry, segments = ul.elf_segments(elf)
        loads = segments + loads
        if entry is None:
            entry = elf_entry
    try:
        ul.check_regions(loads)  # Fail before touching the board.
    except ul.LoaderError as e:
        print("error: %s" % e, file=sys.stderr)
        return 1

    try:
        port = ul.Port(args.port, ul.DEFAULT_BAUD)
    except ul.LoaderError as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    try:
        loader = ul.Loader(port, args.verbose, args.time_scale)
        ul.load(loader, loads, args.baud)
        if args.no_go or entry is None:
            if not args.no_go:
                print("nothing to start (no --elf or --entry)")
            return 0
        print("starting at 0x%08x" % entry)
        loader.go(entry)
        if args.monitor > 0 or args.expect:
            ok, _ = ul.monitor(
                port, args.monitor if args.monitor > 0 else 60.0, args.expect
            )
            return 0 if ok else 1
        return 0
    except ul.LoaderError as e:
        print("\nerror: %s" % e, file=sys.stderr)
        return 1
    finally:
        port.close()


if __name__ == "__main__":
    sys.exit(main())
