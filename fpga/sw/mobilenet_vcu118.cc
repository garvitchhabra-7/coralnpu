// Copyright 2026 Google LLC
// Licensed under the Apache License, Version 2.0, see LICENSE for details.
// SPDX-License-Identifier: Apache-2.0

// MobileNet v1 0.25 224 int8 on the VCU118, loaded by fpga/uart_loader.py.
// Based on demos/npu_image_classification/classify_npu.cc, with these changes:
//
// - Console output goes to UART1 (printf doesn't reach the board UART).
// - Input images are read from DDR (150528 bytes of int8 HWC each, made by
//   fpga/mobilenet_prep.py), back to back from kImageAddr. An optional 16-byte
//   batch header just below them (kBatchHeaderAddr: magic, count, image size,
//   0) gives the count; without it there is one image, so
//   `--data image.bin@0xC0000000` still works. The program clears the magic
//   after reading it, so a stale header from an earlier run (DDR keeps its
//   contents across CPU_RESET) isn't used again. DDR is only touched after
//   calibration.
// - The tensor arena is in .extbss (NOLOAD, SRAM), so it costs nothing to load.
//   Nothing clears .extbss; TFLite Micro doesn't need a zeroed arena.
//
// Output: banner, arena_used_bytes(), image count, then per image an
// "IMAGE <i> OF <n>" line, input CRC32 (zlib), Invoke() cycles, top-5 and all
// 1000 scores as "OUT" hex lines (fpga/mobilenet_prep.py decode parses them);
// finally "MOBILENET DONE". Failures print "MOBILENET FAIL: <reason>" before
// "MOBILENET DONE".

#include <stdint.h>

#include <cstring>

// RVV-optimized kernels (build with -DSCALAR_ONLY for the reference kernels)
#ifndef SCALAR_ONLY
#include "sw/opt/litert-micro/conv.h"
#include "sw/opt/litert-micro/depthwise_conv.h"
#include "sw/opt/rvv_opt.h"
#endif
#include "demos/npu_image_classification/mobilenet_v1_0_25_224_int8.h"
#include "fpga/sw/clk.h"
#include "fpga/sw/gpio.h"
#include "fpga/sw/uart.h"
#include "tensorflow/lite/core/c/common.h"
#include "tensorflow/lite/micro/micro_interpreter.h"
#include "tensorflow/lite/micro/micro_mutable_op_resolver.h"

namespace {

// 1 GB into DDR: leaves 0x80000000-0xBFFFFFEF for the program's own DDR
// sections (.ddr_data/.ddr_bss start at 0x80000000).
constexpr uint32_t kImageAddr = 0xC0000000u;
constexpr size_t kImageBytes = 224 * 224 * 3;
constexpr uint32_t kBatchHeaderAddr = kImageAddr - 16;
constexpr uint32_t kBatchMagic = 0x54424E4Du;  // "MNBT"
constexpr uint32_t kMaxImages = 1024;          // 147 MB of DDR
constexpr size_t kNumClasses = 1000;
constexpr size_t kTopK = 5;
constexpr size_t kTensorArenaSize = 2 * 1024 * 1024;
constexpr uint32_t kDdrCalDoneMask = 1u;
constexpr uint32_t kDdrCalTimeoutSeconds = 5;

using MobilenetOpResolver = tflite::MicroMutableOpResolver<9>;
#ifndef SCALAR_ONLY
using coralnpu_v2::opt::litert_micro::Register_CONV_2D;
using coralnpu_v2::opt::litert_micro::Register_DEPTHWISE_CONV_2D;
#endif
TfLiteStatus RegisterOps(MobilenetOpResolver& op_resolver) {
#ifdef SCALAR_ONLY
  TF_LITE_ENSURE_STATUS(op_resolver.AddConv2D());
  TF_LITE_ENSURE_STATUS(op_resolver.AddDepthwiseConv2D());
#else
  TF_LITE_ENSURE_STATUS(op_resolver.AddConv2D(Register_CONV_2D()));
  TF_LITE_ENSURE_STATUS(
      op_resolver.AddDepthwiseConv2D(Register_DEPTHWISE_CONV_2D()));
#endif
  TF_LITE_ENSURE_STATUS(op_resolver.AddReshape());
  TF_LITE_ENSURE_STATUS(op_resolver.AddSoftmax());
  TF_LITE_ENSURE_STATUS(op_resolver.AddStridedSlice());
  TF_LITE_ENSURE_STATUS(op_resolver.AddPad());
  TF_LITE_ENSURE_STATUS(op_resolver.AddMean());
  TF_LITE_ENSURE_STATUS(op_resolver.AddShape());
  TF_LITE_ENSURE_STATUS(op_resolver.AddPack());
  return kTfLiteOk;
}

uint64_t ReadMcycle64() {
  uint32_t hi, lo, hi2;
  do {
    asm volatile("csrr %0, mcycleh" : "=r"(hi));
    asm volatile("csrr %0, mcycle" : "=r"(lo));
    asm volatile("csrr %0, mcycleh" : "=r"(hi2));
  } while (hi != hi2);
  return (static_cast<uint64_t>(hi) << 32) | lo;
}

void PutDec(uint64_t v) {
  char buf[21];
  int i = sizeof(buf) - 1;
  buf[i] = '\0';
  do {
    buf[--i] = static_cast<char>('0' + v % 10);
    v /= 10;
  } while (v != 0);
  uart_puts(&buf[i]);
}

void PutKvDec(const char* key, uint64_t value) {
  uart_puts(key);
  PutDec(value);
  uart_puts("\r\n");
}

// zlib-compatible CRC32 (same as the loader and Python's zlib.crc32).
uint32_t Crc32(const uint8_t* p, size_t n) {
  uint32_t crc = 0xFFFFFFFFu;
  for (size_t i = 0; i < n; i++) {
    crc ^= p[i];
    for (int b = 0; b < 8; b++) {
      crc = (crc >> 1) ^ (0xEDB88320u & -(crc & 1u));
    }
  }
  return ~crc;
}

bool WaitForDdrCalibration() {
  const uint32_t one_second = clk_get_main_freq_mhz() * 1000000u;
  const uint64_t deadline =
      ReadMcycle64() + static_cast<uint64_t>(one_second) * kDdrCalTimeoutSeconds;
  while (ReadMcycle64() < deadline) {
    if (gpio_read() & kDdrCalDoneMask) return true;
  }
  return false;
}

struct BatchHeader {
  uint32_t magic;
  uint32_t count;
  uint32_t image_bytes;
  uint32_t reserved;
};

void PrintResults(const int8_t* scores) {
  // Top-k by repeated selection; ties go to the lower index.
  bool taken[kNumClasses] = {};
  uart_puts("top5 (index score; label is labels[index + 1]):\r\n");
  for (size_t k = 0; k < kTopK; k++) {
    size_t best = kNumClasses;
    for (size_t i = 0; i < kNumClasses; i++) {
      if (taken[i]) continue;
      if (best == kNumClasses || scores[i] > scores[best]) best = i;
    }
    taken[best] = true;
    uart_puts("  TOP ");
    PutDec(best);
    uart_puts(" ");
    const int score = scores[best];
    if (score < 0) uart_puts("-");
    PutDec(score < 0 ? -score : score);
    uart_puts("\r\n");
  }

  // All scores, 32 per line: "OUT <first index, 4 hex digits> <hex bytes>".
  for (size_t i = 0; i < kNumClasses; i += 32) {
    uart_puts("OUT ");
    uart_puthex8(static_cast<uint8_t>(i >> 8));
    uart_puthex8(static_cast<uint8_t>(i));
    uart_puts(" ");
    for (size_t j = i; j < i + 32 && j < kNumClasses; j++) {
      uart_puthex8(static_cast<uint8_t>(scores[j]));
    }
    uart_puts("\r\n");
  }
  uart_puts("output crc32: 0x");
  uart_puthex32(Crc32(reinterpret_cast<const uint8_t*>(scores), kNumClasses));
  uart_puts("\r\n");
}

int Fail(const char* reason) {
  uart_puts("MOBILENET FAIL: ");
  uart_puts(reason);
  uart_puts("\r\nMOBILENET DONE\r\n");
  return -1;
}

}  // namespace

extern "C" {
uint8_t tensor_arena[kTensorArenaSize]
    __attribute__((section(".extbss"), aligned(16)));
int8_t inference_output[kNumClasses] __attribute__((aligned(16)));

// Replaces the crt's weak handler (an ebreak) so a bus error or illegal
// instruction shows up on the UART.
__attribute__((aligned(4), noreturn)) void coralnpu_exception_handler() {
  uint32_t mcause, mepc, mtval;
  asm volatile("csrr %0, mcause" : "=r"(mcause));
  asm volatile("csrr %0, mepc" : "=r"(mepc));
  asm volatile("csrr %0, mtval" : "=r"(mtval));
  uart_puts("\r\n*** TRAP *** mcause 0x");
  uart_puthex32(mcause);
  uart_puts(" mepc 0x");
  uart_puthex32(mepc);
  uart_puts(" mtval 0x");
  uart_puthex32(mtval);
  uart_puts("\r\nMOBILENET FAIL: trap\r\nMOBILENET DONE\r\n");
  while (1) {
  }
}
}

int main(int argc, char** argv) {
  uart_init();
#ifdef SCALAR_ONLY
  uart_puts("\r\nMOBILENET VCU118 (scalar reference kernels)\r\n");
#else
  uart_puts("\r\nMOBILENET VCU118 (RVV kernels)\r\n");
#endif
  PutKvDec("main clk MHz: ", clk_get_main_freq_mhz());

  uart_puts("waiting for DDR calibration ... ");
  if (!WaitForDdrCalibration()) return Fail("DDR calibration timeout");
  uart_puts("done\r\n");

  volatile BatchHeader* header =
      reinterpret_cast<volatile BatchHeader*>(kBatchHeaderAddr);
  uint32_t count = 1;
  if (header->magic == kBatchMagic) {
    count = header->count;
    if (count == 0 || count > kMaxImages) return Fail("bad image count");
    if (header->image_bytes != kImageBytes) return Fail("bad image size");
    header->magic = 0;
  }

  const tflite::Model* model = tflite::GetModel(g_25_224_int8_model_data);
  MobilenetOpResolver op_resolver;
  if (RegisterOps(op_resolver) != kTfLiteOk) return Fail("RegisterOps");

  tflite::MicroInterpreter interpreter(model, op_resolver, tensor_arena,
                                       kTensorArenaSize);
  if (interpreter.AllocateTensors() != kTfLiteOk) {
    return Fail("AllocateTensors");
  }
  PutKvDec("arena used bytes: ", interpreter.arena_used_bytes());

  TfLiteTensor* input = interpreter.input(0);
  if (input == nullptr || input->bytes != kImageBytes) {
    return Fail("unexpected input tensor");
  }
  TfLiteTensor* output = interpreter.output(0);
  if (output == nullptr || output->bytes != kNumClasses) {
    return Fail("unexpected output tensor");
  }
  PutKvDec("images: ", count);

  uint64_t total_cycles = 0;
  for (uint32_t n = 0; n < count; n++) {
    uart_puts("IMAGE ");
    PutDec(n);
    uart_puts(" OF ");
    PutDec(count);
    uart_puts("\r\n");
    const void* image =
        reinterpret_cast<const void*>(kImageAddr + n * kImageBytes);
#ifdef SCALAR_ONLY
    std::memcpy(input->data.data, image, kImageBytes);
#else
    coralnpu_v2::opt::Memcpy(input->data.data, image, kImageBytes);
#endif
    // CRC of the tensor the model sees, to compare with mobilenet_prep.py.
    uart_puts("input crc32: 0x");
    uart_puthex32(Crc32(static_cast<const uint8_t*>(input->data.data),
                        kImageBytes));
    uart_puts("\r\n");

    uart_puts("invoking ...\r\n");
    const uint64_t start = ReadMcycle64();
    const TfLiteStatus status = interpreter.Invoke();
    const uint64_t cycles = ReadMcycle64() - start;
    if (status != kTfLiteOk) return Fail("Invoke");
    total_cycles += cycles;
    PutKvDec("invoke cycles: ", cycles);
    PutKvDec("invoke ms: ", cycles / (clk_get_main_freq_mhz() * 1000u));

    std::memcpy(inference_output, output->data.data, kNumClasses);
    PrintResults(inference_output);
  }
  PutKvDec("total invoke ms: ",
           total_cycles / (clk_get_main_freq_mhz() * 1000u));
  uart_puts("MOBILENET DONE\r\n");
  return 0;
}
