// Licensed under the Apache License, Version 2.0, see LICENSE for details.
// SPDX-License-Identifier: Apache-2.0

// A .fini_array entry that sends the core back to the ROM UART loader once
// main has returned, before the crt reaches its mpause/ebreak.
//
// toolchain/crt/coralnpu_start.S keeps main's return value in s2 while it runs
// the .fini_array entries, so it is passed on as the exit code. This entry is
// called straight from that loop, before any C code could touch s2.

        .section .text.return_to_loader_fini, "ax"
        .balign 4
        .type return_to_loader_fini, @function
return_to_loader_fini:
        mv   a0, s2
        tail return_to_loader
        .size return_to_loader_fini, . - return_to_loader_fini

        .section .fini_array, "aw"
        .balign 4
        .word return_to_loader_fini
