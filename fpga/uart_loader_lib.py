# Licensed under the Apache License, Version 2.0, see LICENSE for details.
# SPDX-License-Identifier: Apache-2.0
"""Host side of the VCU118 ROM UART loader (fpga/sw/rom_uart_loader.c).

The serial port, the protocol client and the helpers shared by uart_loader.py
and the MobileNet runner. Standard library only, so uart_loader.py runs with a
plain python3 as well as under Bazel.

Protocol (all integers little-endian):
Protocol (all integers little-endian):
  request:  0xA5, cmd, 0, 0, arg0:u32, arg1:u32, arg2:u32, crc32(first 16 bytes)
            [payload]
  response: 0x5A, status, 0, 0, value:u32
  'P' PING                     -> value = version | 0x80000000 if DDR calibrated
  'B' BAUD  arg0=rate          -> answered at the old rate, then switched. The
                                  loader falls back to 115200 after 3 s without
                                  a valid request.
  'W' WRITE arg0=addr arg1=len arg2=crc32(payload), payload of len <= 4096
                                  bytes. ITCM writes must be word aligned.
  'C' CRC   arg0=addr arg1=len -> value = crc32 of memory as the core reads it
  'G' GO    arg0=entry         -> answered, then the loader switches back to
                                  115200 and jumps (entry must be in ITCM).
"""

import glob
import os
import select
import struct
import sys
import termios
import time
import zlib

REQ_SYNC = 0xA5
RSP_SYNC = 0x5A
DEFAULT_BAUD = 115200
MAX_WRITE_BYTES = 4096
BAUD_FALLBACK_SECONDS = 3.0
RETRIES = 3
PROGRESS_BAR_WIDTH = 30

ITCM = (0x00000000, 0x00100000)
DTCM = (0x00100000, 0x001F0000)  # The top 64 KB belongs to the loader.
LOADER_RAM = (0x001F0000, 0x00200000)
SRAM = (0x20000000, 0x20400000)
DDR = (0x80000000, 0x100000000)
REGIONS = [("ITCM", ITCM), ("DTCM", DTCM), ("SRAM", SRAM), ("DDR", DDR)]

STATUS_NAMES = {
    0: "OK",
    1: "BAD_HEADER_CRC",
    2: "BAD_CMD",
    3: "BAD_RANGE",
    4: "BAD_DATA_CRC",
    5: "TIMEOUT",
    6: "RX_ERROR",
    7: "DDR_NOT_READY",
    8: "DMA_ERROR",
    9: "BAD_ALIGN",
    10: "BAD_LEN",
    11: "BAD_BAUD",
}

# Errors that a retry can fix (line noise); the rest are caller mistakes.
RETRYABLE = {1, 4, 5, 6}


class LoaderError(Exception):
    pass


# The board's UART is interface 1 of the VCU118's CP2105. Its ttyUSB number
# changes when the devices are re-created (it was ttyUSB4 until 2026-10-13);
# the by-id name doesn't.
BOARD_PORT_GLOB = "/dev/serial/by-id/usb-Silicon_Labs_CP2105_*-if01-port0"
BOARD_PORT_FALLBACK = "/dev/ttyUSB2"


def default_port():
    """The board's UART: its stable by-id name if present, else ttyUSB2."""
    found = sorted(glob.glob(BOARD_PORT_GLOB))
    return found[0] if found else BOARD_PORT_FALLBACK


def serial_ports():
    """USB serial ports, with their stable /dev/serial/by-id names."""
    ports = []
    for link in sorted(glob.glob("/dev/serial/by-id/*")):
        ports.append(
            "%s (%s)" % (os.path.realpath(link), os.path.basename(link))
        )
    return ports or sorted(glob.glob("/dev/ttyUSB*"))


class Port:
    """Raw serial port on top of termios (no pyserial on the host)."""

    def __init__(self, path, baud):
        try:
            self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY)
        except OSError as e:
            raise LoaderError(
                "can't open %s: %s. Serial ports here: %s" %
                (path, e.strerror, ", ".join(serial_ports()) or "none")
            ) from e
        self.set_baud(baud)

    def set_baud(self, baud):
        speed = getattr(termios, "B%d" % baud, None)
        if speed is None:
            raise LoaderError("baud rate %d not supported by termios" % baud)
        attrs = termios.tcgetattr(self.fd)
        attrs[0] = 0  # iflag: no input processing
        attrs[1] = 0  # oflag: no output processing
        attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL  # 8N1
        attrs[3] = 0  # lflag: raw, no echo
        attrs[4] = speed
        attrs[5] = speed
        attrs[6][termios.VMIN] = 0
        attrs[6][termios.VTIME] = 0
        termios.tcsetattr(self.fd, termios.TCSANOW, attrs)
        self.baud = baud

    def write(self, data):
        view = memoryview(data)
        while view:
            n = os.write(self.fd, view)
            view = view[n:]
        termios.tcdrain(self.fd)

    def read(self, n, timeout):
        """Reads up to n bytes; returns fewer if timeout (s) runs out."""
        out = bytearray()
        deadline = time.monotonic() + timeout
        while len(out) < n:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            ready, _, _ = select.select([self.fd], [], [], left)
            if ready:
                chunk = os.read(self.fd, n - len(out))
                if not chunk:
                    break
                out += chunk
        return bytes(out)

    def flush_input(self):
        termios.tcflush(self.fd, termios.TCIFLUSH)

    def close(self):
        os.close(self.fd)


class Loader:

    def __init__(self, port, verbose, time_scale):
        self.port = port
        self.verbose = verbose
        # Simulation runs far slower than real time; stretch every timeout.
        self.time_scale = time_scale

    def _wire_seconds(self, nbytes):
        return nbytes * 10.0 / self.port.baud

    def _request(self, cmd, arg0=0, arg1=0, arg2=0, payload=b"", timeout=1.0):
        """Sends one request and returns (status, value), or None on timeout."""
        head = struct.pack("<BBHIII", REQ_SYNC, ord(cmd), 0, arg0, arg1, arg2)
        frame = head + struct.pack("<I", zlib.crc32(head)) + payload
        self.port.write(frame)
        deadline = time.monotonic() + self.time_scale * (
            timeout + self._wire_seconds(len(frame))
        )
        # Skip anything before the response sync byte (e.g. the banner).
        while True:
            left = deadline - time.monotonic()
            b = self.port.read(1, max(left, 0))
            if not b:
                return None
            if b[0] == RSP_SYNC:
                break
        rest = self.port.read(
            7, max(deadline - time.monotonic(), 0.2 * self.time_scale)
        )
        if len(rest) != 7:
            return None
        status, _, value = struct.unpack("<BHI", rest)
        return status, value

    def command(self, cmd, arg0=0, arg1=0, arg2=0, payload=b"", timeout=1.0):
        """Like _request, but retries line errors and raises on failure."""
        for attempt in range(RETRIES):
            rsp = self._request(cmd, arg0, arg1, arg2, payload, timeout)
            if rsp is not None and rsp[0] == 0:
                return rsp[1]
            if rsp is not None and rsp[0] not in RETRYABLE:
                raise LoaderError(
                    "%s 0x%08x: %s" %
                    (cmd, arg0, STATUS_NAMES.get(rsp[0], rsp[0]))
                )
            what = "no response" if rsp is None else STATUS_NAMES.get(rsp[0])
            if self.verbose or attempt == RETRIES - 1:
                print(
                    "  %s 0x%08x: %s (attempt %d)" %
                    (cmd, arg0, what, attempt + 1)
                )
            # The loader drains until the line is quiet for 100 ms before replying.
            time.sleep(0.3 * self.time_scale)
            self.port.flush_input()
        raise LoaderError(
            "%s 0x%08x failed after %d attempts" % (cmd, arg0, RETRIES)
        )

    def ping(self):
        rsp = self._request("P", timeout=0.5)
        if rsp is None or rsp[0] != 0:
            return None
        return rsp[1]

    def connect(self):
        """Finds the loader at 115200; returns the PING value."""
        self.port.flush_input()
        value = self.ping()
        if value is None:
            # It may still be at the rate of an aborted session.
            print(
                "no answer at %d baud, waiting for the loader's fallback" %
                DEFAULT_BAUD
            )
            time.sleep(BAUD_FALLBACK_SECONDS + 0.5)
            self.port.flush_input()
            value = self.ping()
        if value is None:
            raise LoaderError(
                "no answer from the loader. Is the ROM-loader bitstream on the "
                "board? A loaded program may be running: press CPU_RESET."
            )
        return value

    def set_baud(self, baud):
        if baud == self.port.baud:
            return
        self.command("B", baud)
        self.port.set_baud(baud)
        time.sleep(0.05)
        self.port.flush_input()
        if self.ping() is None:
            print(
                "no answer at %d baud, falling back to %d" %
                (baud, DEFAULT_BAUD)
            )
            time.sleep(BAUD_FALLBACK_SECONDS + 0.5)
            self.port.set_baud(DEFAULT_BAUD)
            self.port.flush_input()
            if self.ping() is None:
                raise LoaderError("lost the loader after the baud change")

    def write(self, addr, data):
        """Writes data in chunks, then checks the whole region by CRC."""
        if region_of(addr, len(data)) == "ITCM":
            if addr % 4:
                raise LoaderError(
                    "ITCM address 0x%08x is not word aligned" % addr
                )
            data += b"\0" * (-len(data) % 4)
        start = time.monotonic()
        for off in range(0, len(data), MAX_WRITE_BYTES):
            chunk = data[off:off + MAX_WRITE_BYTES]
            self.command(
                "W",
                addr + off,
                len(chunk),
                zlib.crc32(chunk),
                chunk,
                timeout=1.0
            )
            if not self.verbose:
                done = off + len(chunk)
                filled = PROGRESS_BAR_WIDTH * done // len(data)
                print(
                    "\r  0x%08x: [%s%s] %3d%%  %d / %d bytes" % (
                        addr, "#" * filled, "." *
                        (PROGRESS_BAR_WIDTH - filled), 100 * done // len(data),
                        done, len(data)
                    ),
                    end=""
                )
                sys.stdout.flush()
        elapsed = time.monotonic() - start
        # Pad so the summary fully overwrites the progress line.
        print(
            "\r  0x%08x: %d bytes in %.1f s (%.1f KB/s)%s" % (
                addr, len(data), elapsed, len(data) / 1024.0 /
                max(elapsed, 1e-6), " " * PROGRESS_BAR_WIDTH
            )
        )
        # Read-back check. Generous timeout: DDR reads are slow from the core.
        crc = self.command(
            "C", addr, len(data), timeout=2.0 + len(data) / 50e3
        )
        if crc != zlib.crc32(data):
            raise LoaderError(
                "read-back CRC mismatch at 0x%08x: core 0x%08x, "
                "host 0x%08x" % (addr, crc, zlib.crc32(data))
            )
        print("  0x%08x: read-back CRC ok (0x%08x)" % (addr, crc))

    def go(self, entry):
        self.command("G", entry)
        self.port.set_baud(DEFAULT_BAUD)


def user_path(path):
    """Resolves a path the user typed; `bazel run` starts in runfiles."""
    return os.path.join(os.environ.get("BUILD_WORKING_DIRECTORY", ""), path)


def bundled(rlocation):
    """Returns the path of a runfile, given as $(rlocationpath) in BUILD."""
    # Only Bazel runs pass --bundled-*, so plain runs never need this import.
    from bazel_tools.tools.python.runfiles import runfiles  # pylint: disable=import-outside-toplevel
    path = runfiles.Create().Rlocation(rlocation)
    if not path or not os.path.exists(path):
        sys.exit("%s is not in this program's runfiles" % rlocation)
    return path


def describe_program(path, now=None):
    """E.g. "mobilenet_vcu118.elf, built 2026-10-09 14:41:07 (12 min ago)"."""
    mtime = os.path.getmtime(path)
    age = max(0, (time.time() if now is None else now) - mtime)
    if age < 60:
        ago = "%d s ago" % age
    elif age < 3600:
        ago = "%d min ago" % (age // 60)
    elif age < 2 * 86400:
        ago = "%.1f h ago" % (age / 3600)
    else:
        ago = "%d days ago" % (age // 86400)
    return "%s, built %s (%s)" % (
        os.path.basename(path),
        time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime)), ago
    )


def region_of(addr, length):
    for name, (lo, hi) in REGIONS:
        if lo <= addr and addr + length <= hi:
            return name
    if addr < LOADER_RAM[1] and addr + length > LOADER_RAM[0]:
        raise LoaderError(
            "0x%08x+0x%x overlaps the loader's RAM (top 64 KB of DTCM)" %
            (addr, length)
        )
    raise LoaderError(
        "0x%08x+0x%x is not inside one of %s" %
        (addr, length, ", ".join(n for n, _ in REGIONS))
    )


def elf_segments(path):
    """Returns (entry, [(paddr, bytes)]) for the PT_LOAD segments of an ELF32."""
    with open(path, "rb") as f:
        elf = f.read()
    if elf[:4] != b"\x7fELF" or elf[4] != 1 or elf[5] != 1:
        raise LoaderError("%s is not a little-endian ELF32 file" % path)
    (entry, phoff, phentsize, phnum) = struct.unpack_from("<24xII10xHH", elf)
    segments = []
    for i in range(phnum):
        (p_type, p_offset, _, p_paddr, p_filesz,
         _) = struct.unpack_from("<IIIIII", elf, phoff + i * phentsize)
        if p_type == 1 and p_filesz > 0:  # PT_LOAD
            segments.append((p_paddr, elf[p_offset:p_offset + p_filesz]))
    return entry, segments


def check_regions(loads):
    """Raises LoaderError if any (addr, data) is outside the loadable regions."""
    for addr, data in loads:
        region_of(addr, len(data))


def load(loader, loads, baud=DEFAULT_BAUD):
    """Connects, switches to `baud` if there is data to send, writes `loads`."""
    value = loader.connect()
    print(
        "loader version 0x%05x, DDR %s" % (
            value & 0x7FFFFFFF,
            "calibrated" if value >> 31 else "NOT calibrated"
        )
    )
    if loads:
        loader.set_baud(baud)
        print("transfer rate: %d baud" % loader.port.baud)
    for addr, data in loads:
        print(
            "%s 0x%08x, %d bytes" %
            (region_of(addr, len(data)), addr, len(data))
        )
        loader.write(addr, data)


def monitor(port, seconds, expect, out=None):
    """Copies console output to `out` (default stdout) for up to `seconds`.

  Stops early once `expect` appears. Returns (ok, console): ok is False if
  `expect` was given but not seen; console is every byte received.
  """
    out = out or sys.stdout
    print(
        "--- console (%s) ---" %
        ("until '%s'" % expect if expect else "%.0f s" % seconds),
        file=out
    )
    console = bytearray()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        data = port.read(256, 0.1)
        if not data:
            continue
        # Only the tail can complete `expect`; don't rescan the whole console.
        tail_start = max(0, len(console) - len(expect or "") + 1)
        console += data
        out.write(data.decode("ascii", "replace"))
        out.flush()
        if expect and expect.encode() in console[tail_start:]:
            print("\n--- found '%s' ---" % expect, file=out)
            return True, bytes(console)
    print("\n--- end of console ---", file=out)
    return not expect, bytes(console)
