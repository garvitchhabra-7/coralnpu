// Licensed under the Apache License, Version 2.0, see LICENSE for details.
// SPDX-License-Identifier: Apache-2.0

// MobileNet int8 on the VCU118, loaded by fpga/uart_loader.py. Two models,
// chosen at build time:
//
// - MobileNet v1 0.25 224 (default): 1000 classes, the model in ITCM, RVV conv
//   and depthwise kernels.
// - MobileNet v2 1.0 224 (-DMODEL_MOBILENET_V2, Arm ML-Zoo): 1001 classes
//   (index 0 is background), the 4 MB model in DDR (.ddr_data). The RVV build
//   uses the RVV depthwise kernel but the reference conv: the RVV conv only
//   speeds up 4x4 filters, and its Prepare asks for an H x W x Cout int32
//   scratch buffer per conv (up to 4.8 MB here, more than the SRAM).
//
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
// Output: banner, "model:" and "classes:" lines, arena_used_bytes(), image
// count, then per image an "IMAGE <i> OF <n>" line, input CRC32 (zlib),
// Invoke() cycles, top-5 and all scores as "OUT" hex lines (fpga/mobilenet_prep.py decode parses them);
// finally "MOBILENET DONE". Failures print "MOBILENET FAIL: <reason>" before
// "MOBILENET DONE".
//
// Benchmark figures (mcycle/minstret, the only counters the core has): cycles
// of AllocateTensors() and of each image's copy from DDR, instructions retired
// in Invoke(), and one "LAYER <i> <op> <cycles> <instret>" line per operator
// from a TFLM profiler. TFLM only calls the profiler in builds without
// TF_LITE_STRIP_ERROR_STRINGS (--config=opt), so those print no LAYER lines.
// All of it is printed after the measured region.

#include <stdint.h>

#include <cstring>

// RVV-optimized kernels (build with -DSCALAR_ONLY for the reference kernels)
#ifndef SCALAR_ONLY
#ifndef MODEL_MOBILENET_V2
#include "sw/opt/litert-micro/conv.h"
#endif
#include "sw/opt/litert-micro/depthwise_conv.h"
#include "sw/opt/rvv_opt.h"
#endif
#ifdef MODEL_MOBILENET_V2
#include "fpga/mobilenet_v2_1_0_224_int8.h"
#else
#include "demos/npu_image_classification/mobilenet_v1_0_25_224_int8.h"
#endif
#include "fpga/sw/clk.h"
#include "fpga/sw/gpio.h"
#include "fpga/sw/return_to_loader.h"
#include "fpga/sw/uart.h"
#include "tensorflow/lite/core/c/common.h"
#include "tensorflow/lite/micro/micro_interpreter.h"
#include "tensorflow/lite/micro/micro_mutable_op_resolver.h"
#include "tensorflow/lite/micro/micro_profiler_interface.h"

namespace {

// 1 GB into DDR: leaves 0x80000000-0xBFFFFFEF for the program's own DDR
// sections (.ddr_data/.ddr_bss start at 0x80000000).
constexpr uint32_t kImageAddr = 0xC0000000u;
constexpr size_t kImageBytes = 224 * 224 * 3;
constexpr uint32_t kBatchHeaderAddr = kImageAddr - 16;
constexpr uint32_t kBatchMagic = 0x54424E4Du;  // "MNBT"
constexpr uint32_t kMaxImages = 1024;          // 147 MB of DDR
constexpr size_t kTopK = 5;
constexpr uint32_t kDdrCalDoneMask = 1u;
constexpr uint32_t kDdrCalTimeoutSeconds = 5;

// Everything that depends on the model.
#ifdef MODEL_MOBILENET_V2
const unsigned char* const kModelData = g_mobilenet_v2_1_0_224_int8_model_data;
constexpr char kModelName[] = "mobilenet_v2_1.0_224_int8";
constexpr size_t kNumClasses = 1001;
// Peak is ~2.8 MB (estimate: depthwise 56x56x144 plus its RVV scratch); the
// SRAM is 4 MB.
constexpr size_t kTensorArenaSize = 3584 * 1024;
#ifdef SCALAR_ONLY
constexpr char kKernels[] = "scalar reference kernels";
#else
constexpr char kKernels[] = "RVV depthwise, reference conv";
#endif
using MobilenetOpResolver = tflite::MicroMutableOpResolver<6>;
#else
const unsigned char* const kModelData = g_25_224_int8_model_data;
constexpr char kModelName[] = "mobilenet_v1_0.25_224_int8";
constexpr size_t kNumClasses = 1000;
constexpr size_t kTensorArenaSize = 2 * 1024 * 1024;
#ifdef SCALAR_ONLY
constexpr char kKernels[] = "scalar reference kernels";
#else
constexpr char kKernels[] = "RVV kernels";
#endif
using MobilenetOpResolver = tflite::MicroMutableOpResolver<9>;
#endif

#ifndef SCALAR_ONLY
#ifndef MODEL_MOBILENET_V2
using coralnpu_v2::opt::litert_micro::Register_CONV_2D;
#endif
using coralnpu_v2::opt::litert_micro::Register_DEPTHWISE_CONV_2D;
#endif
TfLiteStatus RegisterOps(MobilenetOpResolver& op_resolver) {
#if defined(SCALAR_ONLY) || defined(MODEL_MOBILENET_V2)
  TF_LITE_ENSURE_STATUS(op_resolver.AddConv2D());
#else
  TF_LITE_ENSURE_STATUS(op_resolver.AddConv2D(Register_CONV_2D()));
#endif
#ifdef SCALAR_ONLY
  TF_LITE_ENSURE_STATUS(op_resolver.AddDepthwiseConv2D());
#else
  TF_LITE_ENSURE_STATUS(
      op_resolver.AddDepthwiseConv2D(Register_DEPTHWISE_CONV_2D()));
#endif
  TF_LITE_ENSURE_STATUS(op_resolver.AddReshape());
  TF_LITE_ENSURE_STATUS(op_resolver.AddSoftmax());
#ifdef MODEL_MOBILENET_V2
  TF_LITE_ENSURE_STATUS(op_resolver.AddAdd());
  TF_LITE_ENSURE_STATUS(op_resolver.AddAveragePool2D());
#else
  TF_LITE_ENSURE_STATUS(op_resolver.AddStridedSlice());
  TF_LITE_ENSURE_STATUS(op_resolver.AddPad());
  TF_LITE_ENSURE_STATUS(op_resolver.AddMean());
  TF_LITE_ENSURE_STATUS(op_resolver.AddShape());
  TF_LITE_ENSURE_STATUS(op_resolver.AddPack());
#endif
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

uint64_t ReadMinstret64() {
  uint32_t hi, lo, hi2;
  do {
    asm volatile("csrr %0, minstreth" : "=r"(hi));
    asm volatile("csrr %0, minstret" : "=r"(lo));
    asm volatile("csrr %0, minstreth" : "=r"(hi2));
  } while (hi != hi2);
  return (static_cast<uint64_t>(hi) << 32) | lo;
}

// Cycles and instructions of each operator in one Invoke().
class CycleProfiler : public tflite::MicroProfilerInterface {
 public:
  static constexpr uint32_t kMaxEvents = 128;  // v1 has 31 ops, v2 66.

  struct Event {
    const char* tag;
    uint64_t cycles;
    uint64_t instret;
  };

  void Reset() { count_ = 0; }
  uint32_t count() const { return count_; }
  const Event& event(uint32_t i) const { return events_[i]; }

  uint32_t BeginEvent(const char* tag) override {
    if (count_ == kMaxEvents) return kMaxEvents;  // Dropped.
    Event& e = events_[count_];
    e.tag = tag;
    e.instret = ReadMinstret64();
    e.cycles = ReadMcycle64();
    return count_++;
  }

  void EndEvent(uint32_t handle) override {
    const uint64_t cycles = ReadMcycle64();
    const uint64_t instret = ReadMinstret64();
    if (handle >= count_) return;
    events_[handle].cycles = cycles - events_[handle].cycles;
    events_[handle].instret = instret - events_[handle].instret;
  }

 private:
  Event events_[kMaxEvents];
  uint32_t count_ = 0;
};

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
  uart_puts("top5 (index score):\r\n");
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
// instruction shows up on the UART, then goes back to the ROM loader.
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
  return_to_loader(0xFFFFFFFFu);
}
}

int main(int argc, char** argv) {
  uart_init();
  uart_puts("\r\nMOBILENET VCU118 (");
  uart_puts(kKernels);
  uart_puts(")\r\n");
  uart_puts("model: ");
  uart_puts(kModelName);
  uart_puts("\r\n");
  PutKvDec("classes: ", kNumClasses);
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

  // v2's model is in DDR, so only after calibration.
  const tflite::Model* model = tflite::GetModel(kModelData);
  MobilenetOpResolver op_resolver;
  if (RegisterOps(op_resolver) != kTfLiteOk) return Fail("RegisterOps");

  CycleProfiler profiler;
  tflite::MicroInterpreter interpreter(model, op_resolver, tensor_arena,
                                       kTensorArenaSize, nullptr, &profiler);
  const uint64_t allocate_start = ReadMcycle64();
  if (interpreter.AllocateTensors() != kTfLiteOk) {
    return Fail("AllocateTensors");
  }
  const uint64_t allocate_cycles = ReadMcycle64() - allocate_start;
  PutKvDec("arena used bytes: ", interpreter.arena_used_bytes());
  PutKvDec("allocate cycles: ", allocate_cycles);
#ifndef SCALAR_ONLY
  uint32_t vlenb;
  asm volatile("csrr %0, vlenb" : "=r"(vlenb));
  PutKvDec("vlenb: ", vlenb);
#endif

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
    const uint64_t copy_start = ReadMcycle64();
#ifdef SCALAR_ONLY
    std::memcpy(input->data.data, image, kImageBytes);
#else
    coralnpu_v2::opt::Memcpy(input->data.data, image, kImageBytes);
#endif
    const uint64_t copy_cycles = ReadMcycle64() - copy_start;
    // CRC of the tensor the model sees, to compare with mobilenet_prep.py.
    uart_puts("input crc32: 0x");
    uart_puthex32(Crc32(static_cast<const uint8_t*>(input->data.data),
                        kImageBytes));
    uart_puts("\r\n");

    PutKvDec("copy cycles: ", copy_cycles);

    uart_puts("invoking ...\r\n");
    profiler.Reset();
    const uint64_t start_instret = ReadMinstret64();
    const uint64_t start = ReadMcycle64();
    const TfLiteStatus status = interpreter.Invoke();
    const uint64_t cycles = ReadMcycle64() - start;
    const uint64_t instret = ReadMinstret64() - start_instret;
    if (status != kTfLiteOk) return Fail("Invoke");
    total_cycles += cycles;
    PutKvDec("invoke cycles: ", cycles);
    PutKvDec("invoke ms: ", cycles / (clk_get_main_freq_mhz() * 1000u));
    PutKvDec("invoke instret: ", instret);
    for (uint32_t i = 0; i < profiler.count(); i++) {
      const CycleProfiler::Event& e = profiler.event(i);
      uart_puts("LAYER ");
      PutDec(i);
      uart_puts(" ");
      uart_puts(e.tag != nullptr ? e.tag : "?");
      uart_puts(" ");
      PutDec(e.cycles);
      uart_puts(" ");
      PutDec(e.instret);
      uart_puts("\r\n");
    }

    std::memcpy(inference_output, output->data.data, kNumClasses);
    PrintResults(inference_output);
  }
  PutKvDec("total invoke cycles: ", total_cycles);
  PutKvDec("total invoke ms: ",
           total_cycles / (clk_get_main_freq_mhz() * 1000u));
  uart_puts("MOBILENET DONE\r\n");
  return 0;
}
