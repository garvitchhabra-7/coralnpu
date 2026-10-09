# Licensed under the Apache License, Version 2.0, see LICENSE for details.
# SPDX-License-Identifier: Apache-2.0
"""Stand-ins for the serial port and the loader, for tests without a board."""

import struct

import uart_loader_lib as ul


class ScriptedPort:
    """Returns the given chunks from read(), one per call, then nothing."""

    def __init__(self, chunks, baud=ul.DEFAULT_BAUD):
        self.chunks = list(chunks)
        self.baud = baud

    def read(self, n, timeout):
        del n, timeout
        return self.chunks.pop(0) if self.chunks else b""


class RecordingLoader:
    """Stands in for Loader: records the calls it gets.

    After go(), its port returns `console` in chunks, as the board would. If
    `fail_write` is set, write() raises it instead of recording.
    """

    def __init__(self, ping_value=0x80010000, console=b"", fail_write=None):
        self.port = ScriptedPort([])
        self.ping_value = ping_value
        self.console = console
        self.fail_write = fail_write
        self.calls = []

    def connect(self):
        self.calls.append(("connect", ))
        return self.ping_value

    def set_baud(self, baud):
        self.calls.append(("set_baud", baud))
        self.port.baud = baud

    def write(self, addr, data):
        if self.fail_write:
            raise self.fail_write
        self.calls.append(("write", addr, data))

    def go(self, entry):
        self.calls.append(("go", entry))
        self.port.chunks = [
            self.console[i:i + 256] for i in range(0, len(self.console), 256)
        ]


def make_elf(entry, segments):
    """A minimal little-endian ELF32 with one PT_LOAD per (paddr, data)."""
    phoff, phentsize = 52, 32
    data_off = phoff + phentsize * len(segments)
    header = bytearray(52)
    header[:6] = b"\x7fELF\x01\x01"
    struct.pack_into("<II", header, 24, entry, phoff)
    struct.pack_into("<HH", header, 42, phentsize, len(segments))
    phdrs, blobs = b"", b""
    for paddr, data in segments:
        phdrs += struct.pack(
            "<8I", 1, data_off + len(blobs), paddr, paddr, len(data),
            len(data), 0, 0
        )
        blobs += data
    return bytes(header) + phdrs + blobs
