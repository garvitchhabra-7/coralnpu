// Licensed under the Apache License, Version 2.0, see LICENSE for details.
// SPDX-License-Identifier: Apache-2.0

// Lets a program loaded by the ROM UART loader (rom_uart_loader.c) hand the
// core back to the loader when it is done, instead of halting. The host can
// then load the next program without pressing CPU_RESET.
//
// Linking the :return_to_loader library is enough for a normal exit: it adds a
// .fini_array entry that the crt runs after main returns. Call
// return_to_loader() yourself from a trap handler.
//
// This is not a reset: anything the program started (DMA, interrupt sources,
// peripherals) is left as it is, and a hung program still needs CPU_RESET.

#ifndef FPGA_SW_RETURN_TO_LOADER_H_
#define FPGA_SW_RETURN_TO_LOADER_H_

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

// Prints the exit code on UART1 and restarts the loader from ROM.
__attribute__((noreturn)) void return_to_loader(uint32_t exit_code);

#ifdef __cplusplus
}
#endif

#endif  // FPGA_SW_RETURN_TO_LOADER_H_
