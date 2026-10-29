// Licensed under the Apache License, Version 2.0, see LICENSE for details.
// SPDX-License-Identifier: Apache-2.0

#include "fpga/sw/return_to_loader.h"

#include "fpga/sw/uart.h"

// ROM base: rom_boot/crt0.S puts the loader's _start there
// (rom_loader_highmem.ld). The loader sets its own stack, data, bss and mtvec.
#define LOADER_ENTRY 0x10000000u

#define UART_STATUS (UART1_BASE + 0x14)
#define UART_STATUS_TXIDLE (1u << 3)

void return_to_loader(uint32_t exit_code) {
  // No 'Z' in this text: uart_loader.py scans for it as the response sync.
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
  __builtin_unreachable();
}
