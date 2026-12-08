# Boot and the UART Loader

How the core starts on the VCU118, and how the boot ROM's UART loader gets programs and data onto
the board.

## Files

| File | What |
|---|---|
| `fpga/rtl/autoboot.sv` | Hardware state machine that starts the core after reset |
| `fpga/rtl/coralnpu_soc.sv` | Instantiates autoboot and the boot ROM |
| `fpga/sw/rom_uart_loader.c` | The loader (runs from ROM) |
| `fpga/sw/rom_boot/crt0.S` | Loader startup code |
| `fpga/sw/rom_boot/rom_loader_highmem.ld` | Loader linker script |
| `fpga/uart_loader_lib.py` | Host side: serial port, protocol client, ELF parsing |
| `fpga/uart_loader.py` | Host command line (`//fpga:uart_loader`) |
| `fpga/sw/return_to_loader.c`, `return_to_loader_fini.S` | Sends a finished program back to the loader |

## 1. Boot sequence

From FPGA configured to the loader waiting for the host:

1. The FPGA finishes configuring, the MMCM locks, and the reset button is released. The SoC
   leaves reset through a two-flop synchronizer.
2. **Autoboot** writes the core's control register (`CsrBaseAddr`, `0x00200000` for highmem)
   over the bus: first `0x1`, which releases the clock gate, then `0x0`, which releases the core
   from reset.
3. The core starts at the boot address, `0x10000000`: the boot ROM.
4. `crt0.S` sets the stack, copies `.data` into RAM, clears `.bss` and calls the loader's `main`.
5. The loader prints its banner on UART1 and waits for the host.

**Build flags** that turn this on for the `_rom` targets, in `fpga/BUILD` (`_VCU118_NAME_MAP`):
```python
"--EnableAutoboot=1",
"--MemInitFile=" + _VCU118_ROM_VMEM[m["name"]][1],
"--BootAddr=268435456",  # 0x10000000
```

**The two autoboot writes**, `fpga/rtl/autoboot.sv`:
```systemverilog
WriteClkGate: begin
  a_valid  = 1'b1;
  a_opcode = PutFullData;
  a_addr   = CsrBaseAddr;
  a_data   = 32'h1;  // Release clock gate (bit 1=0, bit 0=1)
  ...
WriteReset: begin
  a_valid  = 1'b1;
  a_opcode = PutFullData;
  a_addr   = CsrBaseAddr;
  a_data   = 32'h0;  // Release reset (bit 1=0, bit 0=0)
```

**Control register address**, `fpga/rtl/coralnpu_soc.sv`:
```systemverilog
localparam logic [31:0] CsrBaseAddr = (ItcmSizeKBytes == 8 && DtcmSizeKBytes == 32) ? 32'h00030000 : 32'h00200000;
```

**Reset synchronizer declared before autoboot**, `fpga/rtl/coralnpu_soc.sv`:
```systemverilog
// Must be declared before gen_autoboot uses it: a forward reference from
// inside a generate block makes Vivado create an undriven implicit net
// (gen_autoboot.rst_main_nqq), leaving autoboot without a reset.
logic rst_main_nq, rst_main_nqq;
```
- **The bug this fixed** (2026-09-29 build):
  - **Symptom:** the first ROM bitstream was silent. No UART output, LED0 and LED1 off, though the
    same ROM image printed fine in the Verilator sim.
  - **Cause:** `gen_autoboot` used `rst_main_nqq` about 300 lines before its declaration. Vivado
    doesn't resolve that forward reference: it made an undriven implicit net
    (`WARNING: [Synth 8-3848] Net gen_autoboot.rst_main_nqq ... does not have driver`), saw the
    FSM held in reset forever, and removed it. The core was never released. Verilator resolves the
    name to the real signal, which is why the sim worked.
  - **Fix:** move the declaration and its synchronizer above `gen_autoboot` (commit `97cb6196`).
    `chip_nexus` uses the same file, so the Nexus build had the same bug.
  - **Lesson:** a Verilator pass doesn't prove Vivado built the same logic. Check synthesis logs
    for `Synth 8-3848`.
- Two wrong conclusions from the hunt:
  - LED0 off doesn't mean the core is running: LED0 is `io_halted`, and a core held in reset shows
    it off too.
  - "The ROM is missing from the bitstream" was also wrong: with few non-zero words, Vivado builds
    the ROM from LUTs, so no BRAM shows up in the utilization report.

**Loader startup**, `fpga/sw/rom_boot/crt0.S`:
```asm
_start:
  la sp, _stack_top
  la a0, _data_load      # copy .data from ROM to RAM
  la a1, _data_start
  la a2, _data_end
  ...                    # then clear .bss
  tail main              # main never returns
```

### Why boot from ROM

- **ITCM boot** (the upstream default) starts the core at `0x0` with an empty ITCM. Something
  external has to load the first program, and neither external path (SPI adapter, JTAG adapter)
  was available.
- **The upstream ROM image** is a bootloader that copies a program from SPI flash. No flash is
  wired to the SoC on the VCU118.
- So the ROM itself holds a program. Three are available for the `_highmem_rom` build:

  | ROM program | Source | Image target | What it does |
  |---|---|---|---|
  | UART loader (**default**) | `fpga/sw/rom_uart_loader.c` | `//fpga:rom_uart_loader_highmem_vmem` | Loads programs and data from the host (this doc) |
  | Hello test | `fpga/sw/rom_hello_test.c` | `//fpga:rom_hello_highmem_vmem` | Prints a banner, the clock, then `alive N` once a second |
  | DDR test | `fpga/sw/rom_ddr_test.c` | `//fpga:rom_ddr_test_highmem_vmem` | Waits for calibration, runs DDR read/write tests, prints `DDR PASS` or `DDR FAIL` |

- To use another one, point the `vector_highmem` entry of `_VCU118_ROM_VMEM` in `fpga/BUILD`
  (section 2) at its image target, in both the label and the `$(location ...)`, and build a new
  bitstream.

## 2. The boot ROM

- **Size and address:** 32 KB at `0x10000000` (`prim_rom_adv` in `coralnpu_soc.sv`).
- **Contents:** baked into the bitstream at synthesis from a `.vmem` file. `fpga/BUILD` picks the
  image per memory configuration:
  ```python
  _VCU118_ROM_VMEM = {
      "vector_normal": (":rom_test_vmem", "$(location :rom_test_vmem)"),
      "vector_highmem": (":rom_uart_loader_highmem_vmem", "$(location :rom_uart_loader_highmem_vmem)"),
  }
  ```
  - Only `_highmem_rom` gets the loader. The small-memory `_rom` build (8 KB / 32 KB TCMs) still
    gets the upstream SPI flash bootloader, which can't boot on the VCU118.
- **Consequence:** any change to the loader needs a new bitstream (~4 h). Programs loaded *by*
  the loader never do.
- **Implementation:** with only a few hundred non-zero words, Vivado builds the ROM from LUTs, not
  block RAM, so no ROM BRAM appears in the utilization report. That's normal.

## 3. Why a UART loader

| Option | Result |
|---|---|
| SPI slave + FTDI adapter (`nexus_loader`, the upstream path) | No adapter and wires available |
| JTAG-to-AXI master in the DDR block design | Needs a block design change, and Vivado for every load |
| Bake each program into the ROM | A ~4 h bitstream build per software change |
| **UART loader in the ROM (chosen)** | No extra hardware: uses the USB-UART already used for the console. One bitstream, then any number of programs |

## 4. Memory the loader uses

- **Code and constants:** in ROM.
- **RAM** (globals, stack, 4 KB receive buffer, 1 KB CRC table, DMA descriptor): the top 64 KB
  of DTCM, `0x001F0000`–`0x001FFFFF`.

`fpga/sw/rom_boot/rom_loader_highmem.ld`:
```ld
MEMORY {
    ROM(rx) : ORIGIN = 0x10000000, LENGTH = 32K
    LOADER_RAM(rw) : ORIGIN = 0x001F0000, LENGTH = 64K
}
```

- **Why that region:** programs linked with the default TCM linker script put their loadable data
  at the bottom of DTCM. Their stack grows down from the top, but only after GO, when the loader
  is finished.
- **Protected:** the loader refuses writes to its own RAM. `fpga/sw/rom_uart_loader.c`:
  ```c
  static uint32_t check_range(uint32_t addr, uint32_t len) {
    if (is_itcm(addr, len) || in_range(addr, len, DTCM_BASE, LOADER_RAM_BASE) ||
        in_range(addr, len, SRAM_BASE, SRAM_END)) {
      return ST_OK;
    }
    if (in_range(addr, len, DDR_BASE, DDR_END)) {
      return ddr_ready() ? ST_OK : ST_DDR_NOT_READY;
    }
    return ST_BAD_RANGE;
  }
  ```
  The host checks the same ranges before sending anything.

## 5. Protocol

A custom protocol written for this port, not a standard one: sync byte, header with CRC-32,
optional payload, 8-byte status response. Full description, with an example:
[Appendix 4A: UART Loader Protocol](04a-loader-protocol.md).

- **Five commands:** PING, BAUD, WRITE (up to 4 KB per frame), CRC (read-back check), GO.
- **The host retries line errors** (bad CRC, timeout, UART error) up to 3 times, and stops on
  any other error.

## 6. How data gets written

### ITCM: by DMA

- **What:** each ITCM chunk lands in the loader's DTCM buffer, and the SoC's DMA engine copies it
  into ITCM.
- **Why:** the core's load/store unit faults on any store to ITCM (`ibusFault` in
  `hdl/chisel/src/coralnpu/scalar/Lsu.scala`). ITCM is meant to be filled by a bus master. The
  upstream flash bootloader (`fpga/sw/rom_boot/main.c`) uses the same route.

`fpga/sw/rom_uart_loader.c`, `do_write()`:
```c
if (is_itcm(addr, len)) {
  // The DMA moves whole words; the host pads ITCM data to 4 bytes.
  if ((addr | len) & 3) {
    return ST_BAD_ALIGN;
  }
  g_desc.src_addr = (uint32_t)(uintptr_t)g_buf;
  g_desc.dst_addr = addr;
  g_desc.len_flags = dma_make_len_flags(len, 2, 0, 0, 0);
  ...
  // The DMA reads the descriptor and g_buf from DTCM over the bus.
  asm volatile("fence" ::: "memory");
  dma_start((uint32_t)(uintptr_t)&g_desc);
  return dma_wait_done() == 0 ? ST_OK : ST_DMA_ERROR;
}
```

### DTCM, SRAM and DDR: plain stores

- Word stores when address and length are word-aligned, byte stores otherwise.
- **DDR is refused until calibrated** (`check_range()` above, which reads GPIO bit 0). An access
  before calibration hangs the bus, and only a reset recovers it.

### Read-back CRC

- **What:** after each region, the host asks for a CRC of the range, which the core computes with
  ordinary loads, and compares it with the CRC of what it sent.
- **Why:** it checks the data in memory, not just on the wire. That would catch DDR corruption
  from the DDR-side timing failures.
- ITCM can be read with loads even though it can't be written with stores.

`fpga/uart_loader_lib.py`, `Loader.write()`:
```python
for off in range(0, len(data), MAX_WRITE_BYTES):
    chunk = data[off:off + MAX_WRITE_BYTES]
    self.command("W", addr + off, len(chunk), zlib.crc32(chunk), chunk, timeout=1.0)
...
crc = self.command("C", addr, len(data), timeout=2.0 + len(data) / 50e3)
if crc != zlib.crc32(data):
    raise LoaderError("read-back CRC mismatch at 0x%08x: ...")
```

## 7. Host side

- **`fpga/uart_loader_lib.py`:** serial port, protocol client, region table, ELF parsing, console
  monitor. Used by `uart_loader.py` and by the MobileNet runner.
- **`fpga/uart_loader.py`:** the command line. Loads an ELF's loadable segments (`--elf`) and raw
  files (`--data file@addr`), starts the program, shows its output.
- **Standard library only.** Why: it runs with any `python3`, without Bazel.
- **Load order** (`load()` and `go()` in `uart_loader_lib.py`):
  1. PING: checks the loader answers; reports whether DDR is calibrated.
  2. For each region: 4 KB WRITE chunks, then one CRC check of the whole region.
  3. GO with the ELF's entry point.
- **ITCM padding:** ITCM data is padded to a multiple of 4 bytes, since the DMA moves whole
  words.

## 8. Baud rate

- **Fixed at 115200**, about 11 KB/s. A 300 KB program takes about 30 s, a 4 MB model about
  6 minutes.
- **921600 was tried** on the board on 2026-10-27 (`uart_loader_hello_run -- --baud 921600`) and
  failed. Why it failed wasn't investigated; loads stay at 115200.
- **The BAUD command is still there, but unused:** the host only sends it for a rate other than
  115200. If no valid frame arrives within 3 s after a change, the loader drops back to 115200,
  so a failed switch costs only those 3 s. Details: Appendix 4A.
- **Limit:** the UART takes an NCO value that must fit in 16 bits. `fpga/sw/rom_uart_loader.c`:
  ```c
  #define DEFAULT_BAUD 115200u
  #define BAUD_FALLBACK_SECONDS 3u

  static int uart_set_baud(uint32_t baud) {
    const uint64_t nco = ((uint64_t)baud << 20) / g_clk_hz;
    if (nco == 0 || nco > 0xFFFF) {
      return 0;
    }
  ```

## 9. GO and getting back

### GO

- The entry point must be in ITCM and 2-byte aligned, otherwise `BAD_RANGE`.
- Before jumping, the loader switches the UART back to 115200, because programs call
  `uart_init()` at that rate. Then `fence.i`, because ITCM was written by the DMA behind the
  instruction fetch unit's back.

`fpga/sw/rom_uart_loader.c`, `do_go()`:
```c
uart_wait_tx_idle();
uart_set_baud(DEFAULT_BAUD);
// ITCM was written behind the fetch unit's back.
asm volatile("fence.i" ::: "memory");
void (*fn)(void) = (void (*)(void))(uintptr_t)entry;
fn();
```

### Returning to the loader

- **What:** programs that link `//fpga:return_to_loader` jump back to the loader at `0x10000000`
  when `main` returns. The loader starts fresh: new banner, ready for the next load.
- **How:** a `.fini_array` entry runs after `main`, before the crt would halt the core. It passes
  main's return value as the exit code. `fpga/sw/return_to_loader_fini.S`:
  ```asm
  return_to_loader_fini:
          mv   a0, s2              # main's return value, kept in s2 by the crt
          tail return_to_loader

          .section .fini_array, "aw"
          .word return_to_loader_fini
  ```
- `fpga/sw/return_to_loader.c`:
  ```c
  void return_to_loader(uint32_t exit_code) {
    uart_puts("\r\nexit code 0x");
    uart_puthex32(exit_code);
    uart_puts(", back to the ROM loader\r\n");
    // The loader reprograms the UART; let this line finish first.
    while (!(*(volatile uint32_t*)UART_STATUS & UART_STATUS_TXIDLE)) {
    }
    // The loader polls and has no trap handling for interrupts.
    asm volatile("csrci mstatus, 0x8");
    asm volatile("csrw mie, zero");
    asm volatile("fence" ::: "memory");
    ((void (*)(void))(uintptr_t)LOADER_ENTRY)();
  ```
- **Why:** before this, every program halted the core at the end, and someone had to press
  CPU_RESET before the next load.
- **Not a reset:** a hung program never reaches the `.fini_array`. It still needs CPU_RESET, or
  programming the FPGA again.

### Traps

- The loader's trap handler prints `*** LOADER TRAP ***` with `mcause`, `mepc` and `mtval`, then
  waits for CPU_RESET.
- A program without `return_to_loader` that returns from `main` lands back in `do_go()`, which
  prints `program returned to loader; press CPU_RESET`.

## 10. Changing the loader

Every change to `rom_uart_loader.c` needs a new bitstream. Most changes also need the matching
change on the host side.

| To | Change in `fpga/sw/rom_uart_loader.c` | And in `fpga/uart_loader_lib.py` |
|---|---|---|
| Add a command | A `CMD_*` define and a `case` in `main()` | The command in `Loader` |
| Change the memory map (e.g. a smaller SRAM) | `SRAM_END` and the other region bounds | The region table (`REGIONS`) |
| Change the default rate | `DEFAULT_BAUD` | `DEFAULT_BAUD` |
