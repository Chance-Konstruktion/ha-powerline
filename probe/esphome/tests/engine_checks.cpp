// Additional host checks for the HomePlug engine (built with ASan/UBSan).
//
//   engine_checks <check>
//
// Each check exits 0 when the engine behaves as the Python implementation does.
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <string>
#include <utility>
#include <vector>

#define private public
#include "homeplug.h"
#undef private

using namespace esphome::powerline_probe::hp;

static Bytes from_hex(const std::string &h) {
  Bytes out;
  for (size_t i = 0; i + 1 < h.size(); i += 2)
    out.push_back(static_cast<uint8_t>(std::stoi(h.substr(i, 2), nullptr, 16)));
  return out;
}

struct Queued {
  uint32_t avail;
  uint64_t order;
  Bytes frame;
};

struct TestTransport : Transport {
  Mac own{};
  uint32_t clock = 1000;
  uint64_t order = 0;
  std::vector<Queued> queue;
  std::function<void(TestTransport &, const uint8_t *, size_t)> on_send;

  TestTransport() {
    if (!mac_from_str("02:00:00:00:00:99", own))
      std::abort();
  }
  void open(uint16_t) override {}
  void close() override { queue.clear(); }
  Mac own_mac() override { return own; }
  uint32_t now_ms() override { return clock; }
  void enqueue(uint32_t delay, const Bytes &f) { queue.push_back({clock + delay, order++, f}); }
  bool send(const uint8_t *frame, size_t len) override {
    if (on_send)
      on_send(*this, frame, len);
    return true;
  }
  size_t recv(uint16_t, uint8_t *buf, size_t cap, uint32_t timeout_ms) override {
    int best = -1;
    for (size_t i = 0; i < queue.size(); i++) {
      if (best < 0 || queue[i].avail < queue[best].avail ||
          (queue[i].avail == queue[best].avail && queue[i].order < queue[best].order))
        best = static_cast<int>(i);
    }
    if (best >= 0 && queue[best].avail <= clock + timeout_ms) {
      if (queue[best].avail > clock)
        clock = queue[best].avail;
      Bytes f = queue[best].frame;
      queue.erase(queue.begin() + best);
      size_t n = f.size() < cap ? f.size() : cap;
      if (n)
        std::memcpy(buf, f.data(), n);
      return n;
    }
    clock += timeout_ms;
    return 0;
  }
};

static int check_short_modop() {
  TestTransport t;
  Mac adapter;
  if (!mac_from_str("AA:BB:CC:DD:EE:FF", adapter))
    return 2;
  t.on_send = [&](TestTransport &tt, const uint8_t *frame, size_t len) {
    if (len < 17)
      return;
    uint16_t mmtype = static_cast<uint16_t>(frame[15] | (frame[16] << 8));
    if (mmtype != VS_MOD_OP_REQ)
      return;
    // A cut-short module-op confirmation (17 bytes: eth header + 3 bytes).
    tt.enqueue(0, from_hex("020000000099aabbccddeeff88e100b1a0"));
  };
  Engine engine(&t);
  Bytes out;
  if (engine.qca_read_chunk(adapter, 0, 16, out)) {
    std::fprintf(stderr, "short module-op reply was accepted as a PIB chunk (%zu bytes)\n", out.size());
    return 1;
  }
  return 0;
}

int main(int argc, char **argv) {
  if (argc < 2) {
    std::fprintf(stderr, "usage: engine_checks <check>\n");
    return 2;
  }
  std::string check = argv[1];
  if (check == "short-modop")
    return check_short_modop();
  std::fprintf(stderr, "unknown check: %s\n", check.c_str());
  return 2;
}
