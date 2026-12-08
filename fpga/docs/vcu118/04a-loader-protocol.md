# Appendix 4A: UART Loader Protocol

The wire protocol between the host (`fpga/uart_loader_lib.py`) and the boot ROM's UART loader
(`fpga/sw/rom_uart_loader.c`). How the loader fits into boot: `04-boot-and-loader.md`.

## Overview

- A custom protocol written for this port, not a standard one. The framing follows the usual
  small-bootloader pattern: sync byte, header with CRC-32, payload, status response.
- **The host is always in charge.** It sends one request and waits for one response before the
  next. The loader never speaks first, except for its banner at boot.
- Every exchange is a command with a small fixed header, or a command plus up to 4 KB of data.
- All integers are little-endian. The CRC is CRC-32 (IEEE 802.3), the same as Python's
  `zlib.crc32`.

## Request

Every request starts with a 20-byte header:

```
byte  0      1      2-3    4-7     8-11    12-15   16-19
      A5     cmd    00 00  arg0    arg1    arg2    CRC-32 of bytes 0-15
```

- **`A5`:** sync byte. The loader throws away everything until it sees one, so banner echoes, noise
  or leftovers from a failed transfer are skipped.
- **`cmd`:** one ASCII letter: `P`, `B`, `W`, `C` or `G`.
- **`arg0`–`arg2`:** three 32-bit arguments (address, length, data CRC, ...). Unused ones are 0.
- **CRC:** covers the first 16 bytes, so a corrupted header is caught before the loader acts on
  it.
- **Payload:** only WRITE sends one, right after the header: exactly `arg1` bytes, with their
  CRC in `arg2`.

## Response

Always 8 bytes:

```
byte  0      1        2-3    4-7
      5A     status   00 00  value
```

- **`5A`:** response sync. No loader or program text may contain `Z`: it's `0x5A`, and the host
  would take it for the start of a response.
- **`status`:** 0 for OK, otherwise an error code (below).
- **`value`:** depends on the command: loader version, a CRC, an echoed argument.

## Commands

| Cmd | Args | What the loader does | Response value |
|---|---|---|---|
| `P` PING | | Nothing | Loader version; bit 31 set if DDR is calibrated |
| `B` BAUD | `arg0` = rate | Replies at the old rate, then switches | The rate |
| `W` WRITE | `arg0` = address, `arg1` = length (1–4096), `arg2` = payload CRC | Receives the payload, checks it, stores it | `arg2` |
| `C` CRC | `arg0` = address, `arg1` = length | CRC of the range as the core reads it back from memory | The CRC |
| `G` GO | `arg0` = entry | Replies, then jumps to the program. Never comes back | `arg0` |

## Status codes

`ST_*` in `fpga/sw/rom_uart_loader.c`:

| Code | Name | Meaning | Host retries |
|---|---|---|---|
| 0 | OK | | |
| 1 | BAD_HEADER_CRC | Header corrupted on the wire | Yes |
| 2 | BAD_CMD | Unknown command | |
| 3 | BAD_RANGE | Address not in a writable region, or GO outside ITCM | |
| 4 | BAD_DATA_CRC | Payload corrupted on the wire | Yes |
| 5 | TIMEOUT | A byte didn't arrive within 200 ms | Yes |
| 6 | RX_ERROR | UART overflow, framing, break or parity error | Yes |
| 7 | DDR_NOT_READY | DDR access before calibration | |
| 8 | DMA_ERROR | The DMA reported an error or timed out | |
| 9 | BAD_ALIGN | ITCM write not word-aligned | |
| 10 | BAD_LEN | WRITE length 0 or over 4096 | |
| 11 | BAD_BAUD | Rate not possible at this clock | |

## Example: PING

Host to board:
```
a5 50 00 00  00 00 00 00  00 00 00 00  00 00 00 00  f8 e4 b9 53
^  ^         arg0         arg1         arg2         CRC-32 of the 16 bytes before it
|  'P'
sync
```

Board to host:
```
5a 00 00 00  00 00 01 80
^  ^         value = 0x80010000: version 0x00010000, bit 31 set = DDR calibrated
|  status OK
sync
```

## A full load

What `uart_loader.py --elf prog.elf --data img.bin@0xC0000000` does:

1. **PING:** is the loader there, and is DDR calibrated?
2. **For each ELF segment and each data file:**
   1. **WRITE** in 4 KB chunks. Each chunk carries its own payload CRC, which the loader checks
      before storing anything.
   2. **CRC** over the whole region. The core reads it back from memory and returns its CRC; the
      host compares it with the CRC of what it sent. This catches data that arrived intact but
      landed wrong, e.g. DDR corruption.
3. **GO** with the entry point. The loader answers OK and jumps to the program. It doesn't come
   back unless the program returns to it.

## Errors

- **Line errors** (bad header CRC, bad payload CRC, timeout, UART framing or overflow):
  - the loader drains the line until it has been quiet for 100 ms, then answers with the error,
    so leftover payload bytes aren't read as the next header;
  - the host waits a moment and resends, up to 3 times.
- **Logic errors** (bad address, DDR not calibrated, misaligned ITCM write, bad length): the host
  stops at once; resending wouldn't help.
- **Byte timeout:** any 200 ms gap inside a frame aborts it, so a host that dies mid-transfer
  can't leave the loader stuck.

`fpga/uart_loader_lib.py`:
```python
RETRYABLE = {1, 4, 5, 6}
```

## Details

- **WRITE always reads the whole payload, even when it will be refused.** The address is checked
  only after all `len` bytes are in. That keeps the loader in step with the host; otherwise a
  refused write's payload would be read as garbage headers.
- **BAUD replies at the old rate, then switches.**
  - Why: once the host has the reply, it knows the loader got the command, and switches too. If
    the loader switched first, its reply would come out at a rate the host isn't listening at.
    The echoed rate is just a confirmation.
  - The host then PINGs at the new rate. If there's no answer, it waits for the loader's 3 s
    fallback to 115200 and pings again there.
  - **Currently unused:** the host skips BAUD when the requested rate equals the current one,
    and everything runs at 115200 (921600 was tried and failed). It stays in case a faster rate is
    made to work later; removing it from the loader would need a new bitstream.

`fpga/uart_loader_lib.py`, `Loader.set_baud()`:
```python
def set_baud(self, baud):
    if baud == self.port.baud:
        return
    self.command("B", baud)
    self.port.set_baud(baud)
```
