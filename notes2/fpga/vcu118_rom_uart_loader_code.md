# VCU118 — How `rom_uart_loader.c` Works

Written 2026-10-09. A walk through `fpga/sw/rom_uart_loader.c`, the board side of the UART loader.
For why the loader exists, its status and the board tests, see `vcu118_uart_loader.md`. The host
side is `fpga/uart_loader_lib.py` (with the command line in `fpga/uart_loader.py`), whose docstring holds the protocol summary. Line numbers below are
as of 2026-10-09.

## What it is

A small C program (about 430 lines, 4.4 KB compiled) that lives in the SoC's **32 KB boot ROM** at
`0x10000000`. After the FPGA is configured, or after CPU_RESET, the core boots from ROM and runs it.
It then:

1. prints a banner on UART1;
2. waits for request frames from the host;
3. writes the data it receives into ITCM, DTCM, SRAM or DDR;
4. computes a CRC of memory on request, so the host can check what landed;
5. on GO, jumps to the loaded program.

It is C, not C++, and it doesn't use the normal program CRT: it has its own startup code and linker
script, because it runs from ROM.

## Where it comes from and how it gets on the board

| Piece | File / target |
|---|---|
| Source | `fpga/sw/rom_uart_loader.c` |
| Drivers compiled in | `fpga/sw/uart.c` (`uart_init`, `uart_putc`, `uart_puts`, `uart_puthex32`), `clk.c` (`clk_get_main_freq_mhz`), `gpio.c` (`gpio_read`), `dma.c` (`dma_start`, `dma_wait_done`, `dma_make_len_flags`) |
| Startup code | `fpga/sw/rom_boot/crt0.S`: sets `sp`, copies `.data` from ROM to RAM, clears `.bss`, then `tail main` (no return path) |
| Linker script | `fpga/sw/rom_boot/rom_loader_highmem.ld`: code and read-only data in `ROM` (`0x10000000`, 32 KB); `.data`, `.bss` and the stack in `LOADER_RAM` (`0x001F0000`, the top 64 KB of DTCM) |
| ELF | `//fpga:rom_uart_loader_highmem` |
| ROM image | `//fpga:rom_uart_loader_highmem_vmem` (`.vmem`) |
| Into the bitstream | `_VCU118_ROM_VMEM["highmem"]` in `fpga/BUILD` points at that `.vmem`, so every `*_highmem_rom` VCU118 bitstream build bakes it into the ROM |

**Any change to this file needs a new bitstream** (about 3.5 h): the code lives in ROM. Programs
loaded *by* the loader (like `mobilenet_vcu118.elf`) never do.

## Memory it uses

| What | Where | Notes |
|---|---|---|
| Code, constants, banner strings | ROM `0x10000000` | read-only |
| `g_crc_table` (1 KB), `g_buf` (4 KB receive buffer), `g_desc` (DMA descriptor), globals, stack | `LOADER_RAM`, `0x001F0000`–`0x001FFFFF` | top 64 KB of DTCM |

Because its own RAM is inside DTCM, the loader **refuses writes to `0x001F0000` and above**
(`check_range()`). Programs linked with `toolchain/coralnpu_tcm.ld.tpl` put their loaded data at the
bottom of DTCM, so they don't collide. Their stack grows down from the top of DTCM, but only
after GO, when the loader is done.

## Startup (`main()`, line 325)

1. **Trap handler:** `mtvec` → `trap_handler()` (line 104). Any exception prints
   `*** LOADER TRAP ***` with `mcause`, `mepc`, `mtval`, then spins until CPU_RESET. Without this, a
   bad access would just hang silently.
2. `uart_init()` sets up UART1 at 115200.
3. Reads the core clock (`clk_get_main_freq_mhz()`, 35 MHz on this bitstream). All timeouts are
   computed from it in `mcycle` ticks.
4. `crc_init()` builds the 256-entry CRC-32 table.
5. Prints the banner: `CoralNPU ROM UART loader`, version, clock, `waiting for host`.
   **No `Z` in any text:** `Z` is `0x5A`, the response sync byte, and the host scans for it.
6. Sets the timeouts: **200 ms** per byte inside a frame, **100 ms** of quiet line for resyncing.

## The main loop (line 344)

Each pass handles one request frame:

1. **Wait for a byte.** While waiting, if the baud rate was changed and no valid frame has
   arrived for **3 s**, it drops back to 115200 (see "Baud rate" below).
2. **Look for the sync byte `0xA5`.** Anything else is thrown away, so line noise or banner
   echoes don't confuse it.
3. **Read the other 19 header bytes**, each with the 200 ms timeout.
4. **Check the header CRC** (CRC-32 of the first 16 bytes against bytes 16–19).
5. **Run the command** (`switch (cmd)`).
6. **Reply** with an 8-byte response. On any error it first **drains** the line until it has been
   quiet for 100 ms (`uart_drain()`), so leftover payload bytes from a bad frame aren't mistaken
   for the next header. The host waits 0.3 s before retrying for the same reason.

### Frame format (mirrored in `fpga/uart_loader_lib.py`)

```
request:  A5 | cmd | 00 00 | arg0 u32 | arg1 u32 | arg2 u32 | crc32 of the first 16 bytes   [+ payload]
response: 5A | status | 00 00 | value u32
```

All integers are little-endian. The CRC is CRC-32 (IEEE 802.3), the same as Python's
`zlib.crc32`.

### Commands

| Cmd | Args | What the loader does | Response value |
|---|---|---|---|
| `P` PING | – | Nothing | `LOADER_VERSION` (`0x00010000`), bit 31 set if DDR is calibrated |
| `B` BAUD | `arg0` = rate | Checks the rate is possible at this clock, **replies at the old rate**, then switches | the rate |
| `W` WRITE | `arg0` = addr, `arg1` = len (1–4096), `arg2` = CRC of payload | `do_write()`: receive, check, store (below) | `arg2` |
| `C` CRC | `arg0` = addr, `arg1` = len | `crc_memory()`: CRC of the range **as the core reads it back** | the CRC |
| `G` GO | `arg0` = entry | Replies, then `do_go()`: jump (below). Never comes back | `arg0` |

### Status codes

| Code | Name | Meaning | Host retries? |
|---|---|---|---|
| 0 | OK | | |
| 1 | BAD_HEADER_CRC | header corrupted on the wire | yes |
| 2 | BAD_CMD | unknown command byte | no |
| 3 | BAD_RANGE | address range not in a writable region (or GO outside ITCM) | no |
| 4 | BAD_DATA_CRC | payload corrupted on the wire | yes |
| 5 | TIMEOUT | a byte didn't arrive within 200 ms | yes |
| 6 | RX_ERROR | UART overflow, framing, break or parity error | yes |
| 7 | DDR_NOT_READY | DDR access before calibration | no |
| 8 | DMA_ERROR | the DMA reported an error or timed out | no |
| 9 | BAD_ALIGN | ITCM write not word aligned | no |
| 10 | BAD_LEN | WRITE length 0 or over 4096 | no |
| 11 | BAD_BAUD | rate not possible at this clock | no |

The host (`RETRYABLE = {1, 4, 5, 6}` in `uart_loader_lib.py`) retries line errors up to 3 times and
stops on the rest.

## WRITE in detail (`do_write()`, line 230)

1. **Receive the whole payload first** into `g_buf`, computing its CRC on the fly. This happens
   even if the address will turn out to be invalid, so the loader always consumes exactly `len`
   bytes and stays in step with the host.
2. Checks, in order: UART error flags (`RX_ERROR`), payload CRC (`BAD_DATA_CRC`), address range
   (`check_range()`, which also refuses DDR before calibration).
3. **Store**, chosen by destination:

### ITCM → DMA (line 256)

The CPU can't write ITCM itself: the load/store unit raises a fault on any store to ITCM
(`hdl/chisel/src/coralnpu/scalar/Lsu.scala`, `ibusFault`). ITCM is meant to be filled by an
external bus master. So the loader uses the SoC's **DMA engine** (`hdl/chisel/src/bus/DmaEngine.scala`,
registers at `0x40050000`, driver `fpga/sw/dma.c`):

1. Check that `addr` and `len` are multiples of 4 (`BAD_ALIGN`). The DMA moves whole words; the host
   pads ITCM data to 4 bytes.
2. Fill the 32-byte descriptor `g_desc`:
   - `src_addr` = `g_buf` (in DTCM), `dst_addr` = the ITCM address;
   - `len_flags = dma_make_len_flags(len, 2, 0, 0, 0)`: length, transfer width 2^2 = 4 bytes,
     source and destination both incrementing, no polling;
   - no chained descriptor (`next_desc = 0`).
3. `fence`: make sure the descriptor and buffer stores are done before the DMA reads them over
   the bus.
4. `dma_start(&g_desc)`, then `dma_wait_done()`, which polls the status register (bounded at 1 M
   polls) and returns an error or timeout as `DMA_ERROR`.

The data path is DTCM buffer → DMA → `coralnpu_device` port → ITCM. It's the same route the Nexus
flash bootloader (`fpga/sw/rom_boot/main.c`) uses. The DMA engine was already in the RTL; the
loader only had to use it.

### DTCM, SRAM, DDR → plain stores (line 275)

Word stores if `addr` and `len` are both multiples of 4, otherwise byte stores. `volatile`
pointers, so the compiler doesn't merge or drop them.

## CRC read-back (`crc_memory()`, line 291)

Reads the range back with ordinary CPU loads (word loads where aligned, then bytes) and returns
its CRC. The host compares it with the CRC of what it sent. This checks the data **in memory**,
not just on the wire, so it catches problems like DDR corruption from the unmet MIG-side timing
(group B in `vcu118_timing_fixes.md`).

ITCM can be read with CPU loads even though it can't be written: the LSU's ITCM loads share the
instruction-fetch port (`scalar/SCore.scala:563`).

## GO (`do_go()`, line 305)

1. Check the entry is in ITCM and 2-byte aligned (compressed instructions are 2 bytes), else
   `BAD_RANGE`.
2. Send the OK response.
3. Wait for the UART to finish sending, and **switch back to 115200**. Loaded programs call
   `uart_init()` at 115200, and the host's console monitor listens at 115200.
4. **`fence.i`**: ITCM was written by the DMA, behind the instruction fetch unit's back. This makes
   the core fetch the new code instead of anything stale.
5. Call the entry as a function. Programs normally never come back: the crt halts the core at the
   end. If one does return, the loader prints `program returned to loader; press CPU_RESET` and
   spins.

After GO the loader is finished. Its RAM may be overwritten by the program's stack, which is fine.
CPU_RESET re-runs the ROM and brings it back fresh.

## Baud rate (`uart_set_baud()`, line 158)

The OpenTitan UART takes an NCO value, `nco = baud × 2^20 / clk_hz`, which must fit in 16 bits.
`uart_set_baud()` writes it to `CTRL` (with TX and RX enabled), resets the RX FIFO and clears the
error flags.

For BAUD, the loader replies at the old rate and then switches, so the host knows the command
arrived before it changes its own rate. If no valid frame arrives for **3 s** after a change, the
main loop drops back to 115200. A host that dies mid-session therefore can't leave the loader stuck
at an unknown rate. Everything runs at 115200: 921600 was tried on the board on 2026-10-27 and does
not work (`vcu118_uart_loader.md`).

## Other details worth knowing

- **Timeouts use 32-bit `mcycle` differences.** That's safe because no timeout comes near the
  wrap time (~122 s at 35 MHz).
- **DDR safety:** every WRITE and CRC to `0x80000000`+ first checks the calibration bit
  (`gpio_i[0]`, GPIO `DATA_IN` at `0x40030000`). An access before calibration hangs the crossbar,
  and nothing short of a reset recovers it.
- **The banner prints once,** at boot. The host doesn't need it: `connect()` just sends PING. If
  the loader is at another rate after an aborted session, the host tries that rate too.
- **`main()` must never return:** `crt0.S` jumps to it with `tail main` and has nothing after it.
  That's why the loop is `while (1)` and `do_go()` is `noreturn`.
- **`case CMD_GO` has no `break`** after `do_go()`. That's fine because `do_go()` never returns;
  it only falls into `default` syntactically.

## Changing it

| If you want to... | Change | Then |
|---|---|---|
| Add a command | `CMD_*` + a `case` in `main()`, plus the same command in `uart_loader_lib.py` (`Loader.command`) | bitstream rebuild |
| Change the memory map (e.g. smaller SRAM) | `SRAM_END` etc. here **and** the regions in `uart_loader_lib.py` | bitstream rebuild; see `vcu118_image_test_plan.md`, Step 3.1, for all the places |
| Change the default rate | `DEFAULT_BAUD` here and in `uart_loader_lib.py` | bitstream rebuild (user prefers 115200) |
| Test without a bitstream | Run the Verilator FPGA sim with `uart_loader.py --port /dev/pts/N --time-scale 1000` (see `vcu118_uart_loader.md`) | a hello-program load took ~35 min in sim |
