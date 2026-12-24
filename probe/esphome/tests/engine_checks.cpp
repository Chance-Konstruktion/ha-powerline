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
  std::function<void(TestTransport &, uint16_t)> on_open;

  TestTransport() {
    if (!mac_from_str("02:00:00:00:00:99", own))
      std::abort();
  }
  void open(uint16_t ethertype) override {
    if (on_open)
      on_open(*this, ethertype);
  }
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

static void serve_pib(TestTransport &tt, const uint8_t *frame, size_t len,
                      const Mac &mac, const Bytes &pib, bool enabled) {
  if (!enabled || len < 41)
    return;
  if (frame[12] != 0x88 || frame[13] != 0xE1 || frame[14] != 0x00)
    return;
  uint16_t mmtype = static_cast<uint16_t>(frame[15] | (frame[16] << 8));
  if (mmtype != VS_MOD_OP_REQ || std::memcmp(frame, mac.data(), 6) != 0)
    return;
  const uint8_t *hdr = frame + 20;
  uint32_t clen = static_cast<uint32_t>(hdr[17] | (hdr[18] << 8));
  uint32_t off = static_cast<uint32_t>(hdr[19] | (hdr[20] << 8));
  if (off + clen > pib.size())
    return;
  Bytes r;
  r.insert(r.end(), tt.own.begin(), tt.own.end());
  r.insert(r.end(), mac.begin(), mac.end());
  Bytes head = from_hex("88e100b1a000b052");
  r.insert(r.end(), head.begin(), head.end());
  Bytes pl(27, 0);
  pl[23] = static_cast<uint8_t>(off & 0xFF);
  pl[24] = static_cast<uint8_t>((off >> 8) & 0xFF);
  pl[25] = static_cast<uint8_t>((off >> 16) & 0xFF);
  pl[26] = static_cast<uint8_t>((off >> 24) & 0xFF);
  r.insert(r.end(), pl.begin(), pl.end());
  r.insert(r.end(), pib.begin() + off, pib.begin() + off + clen);
  tt.enqueue(0, r);
}

static int check_pib_size_retry() {
  TestTransport t;
  Mac mac;
  if (!mac_from_str("3C:52:A1:A9:1C:4F", mac))
    return 2;
  bool enabled = false;
  Bytes pib(22344, 0);
  static const uint32_t led_offsets[11] = {0x255F, 0x2587, 0x258F, 0x2597, 0x259F, 0x25A7,
                                           0x25AF, 0x25B7, 0x25BF, 0x25C7, 0x25CF};
  for (uint32_t o : led_offsets)
    pib[o] = 0x01;  // LEDs off
  t.on_send = [&](TestTransport &tt, const uint8_t *frame, size_t len) {
    serve_pib(tt, frame, len, mac, pib, enabled);
  };
  Engine engine(&t);
  engine.mark_chipset(mac, Chip::QUALCOMM);
  // First state query while the adapter is silent: nothing may be cached.
  auto first = engine.query_states({"3C:52:A1:A9:1C:4F"});
  (void)first;
  enabled = true;
  auto second = engine.query_states({"3C:52:A1:A9:1C:4F"});
  if (second.size() != 1 || second[0].second.led != Tri::FALSE_) {
    std::fprintf(stderr, "AV1300 LED state was not read after the silent poll\n");
    return 1;
  }
  return 0;
}

static int check_time_budget() {
  TestTransport t;
  std::vector<Mac> macs(3);
  if (!mac_from_str("3C:52:A1:A9:1C:4F", macs[0]) || !mac_from_str("9C:A2:F4:B0:E7:C0", macs[1]) ||
      !mac_from_str("5C:E9:31:55:0C:92", macs[2]))
    return 2;
  t.on_send = [&](TestTransport &tt, const uint8_t *frame, size_t len) {
    if (len < 17)
      return;
    uint16_t mmtype = static_cast<uint16_t>(frame[15] | (frame[16] << 8));
    if (mmtype != CC_DISCOVER_LIST_REQ)
      return;
    for (const Mac &m : macs) {
      Bytes r;
      r.insert(r.end(), tt.own.begin(), tt.own.end());
      r.insert(r.end(), m.begin(), m.end());
      Bytes head = from_hex("88e1011500000000");
      r.insert(r.end(), head.begin(), head.end());
      tt.enqueue(0, r);
    }
  };
  Engine engine(&t);
  std::vector<Device> devices;
  std::vector<Link> links;
  engine.discover(5.0, devices, links);
  uint32_t elapsed = t.clock - 1000;
  if (devices.size() != 3) {
    std::fprintf(stderr, "expected 3 adapters, got %zu\n", devices.size());
    return 1;
  }
  if (elapsed > 27000) {
    std::fprintf(stderr, "silent discovery took %u ms (client timeout is 30000 ms)\n", elapsed);
    return 1;
  }
  return 0;
}

static int check_device_info_cache() {
  TestTransport t;
  Mac ba;
  if (!mac_from_str("B0:19:21:F5:DB:A7", ba))
    return 2;
  bool enabled = true;
  int param_queries = 0;
  t.on_send = [&](TestTransport &tt, const uint8_t *frame, size_t len) {
    if (len < 25)
      return;
    uint16_t mmtype = static_cast<uint16_t>(frame[15] | (frame[16] << 8));
    if (mmtype != MX_GET_PARAM_REQ)
      return;
    param_queries++;
    if (!enabled)
      return;
    uint16_t param = static_cast<uint16_t>(frame[23] | (frame[24] << 8));
    std::string value;
    if (param == PARAM_MANUFACTURER_HFID)
      value = "TL-PA7017";
    else if (param == PARAM_USER_HFID)
      value = "1.2.3";
    if (value.empty())
      return;
    Bytes r;
    r.insert(r.end(), tt.own.begin(), tt.own.end());
    r.insert(r.end(), ba.begin(), ba.end());
    Bytes head = from_hex("8912025da00000001f8401");
    r.insert(r.end(), head.begin(), head.end());
    r.push_back(0x01);
    r.push_back(static_cast<uint8_t>(value.size()));
    r.push_back(0x00);
    r.insert(r.end(), value.begin(), value.end());
    tt.enqueue(0, r);
  };
  Engine engine(&t);
  engine.deadline_ms_ = t.clock + 100000;
  Engine::DevList first;
  first.setdefault(ba);
  engine.fetch_device_info(first);
  Device *dev = first.find(ba);
  if (dev == nullptr || dev->model != "TL-PA7017" || dev->firmware_ver != "1.2.3") {
    std::fprintf(stderr, "first poll did not read model/firmware\n");
    return 1;
  }
  int queries_after_first = param_queries;

  enabled = false;
  engine.deadline_ms_ = t.clock + 100000;
  Engine::DevList second;
  second.setdefault(ba);
  engine.fetch_device_info(second);
  dev = second.find(ba);
  if (dev == nullptr || dev->model != "TL-PA7017" || dev->firmware_ver != "1.2.3") {
    std::fprintf(stderr, "model/firmware lost after a silent poll\n");
    return 1;
  }
  if (param_queries != queries_after_first) {
    std::fprintf(stderr, "cached model/firmware was queried again within the hour\n");
    return 1;
  }

  t.clock += 3600001;
  engine.deadline_ms_ = t.clock + 100000;
  Engine::DevList third;
  third.setdefault(ba);
  engine.fetch_device_info(third);
  dev = third.find(ba);
  if (dev == nullptr || dev->model != "TL-PA7017" || dev->firmware_ver != "1.2.3") {
    std::fprintf(stderr, "model/firmware lost while refreshing after an hour\n");
    return 1;
  }
  if (param_queries <= queries_after_first) {
    std::fprintf(stderr, "cached model/firmware was not refreshed after an hour\n");
    return 1;
  }
  return 0;
}

static int check_memory_bound() {
  {
    TestTransport t;
    Mac ba;
    if (!mac_from_str("B0:19:21:F5:DB:A7", ba))
      return 2;
    Bytes discover_reply;
    discover_reply.insert(discover_reply.end(), t.own.begin(), t.own.end());
    discover_reply.insert(discover_reply.end(), ba.begin(), ba.end());
    Bytes head = from_hex("88e1011500000000");
    discover_reply.insert(discover_reply.end(), head.begin(), head.end());
    t.on_open = [&](TestTransport &tt, uint16_t et) {
      if (et != ETHERTYPE_MEDIAXTREAM)
        return;
      for (unsigned i = 0; i < 300; i++) {
        Bytes r;
        r.insert(r.end(), tt.own.begin(), tt.own.end());
        for (int k = 0; k < 4; k++)
          r.push_back(0x02);
        r.push_back(static_cast<uint8_t>(i >> 8));
        r.push_back(static_cast<uint8_t>(i & 0xFF));
        Bytes h = from_hex("89120246600000001f84010000000000000000");
        r.insert(r.end(), h.begin(), h.end());
        tt.enqueue(9000, r);
      }
    };
    t.on_send = [&](TestTransport &tt, const uint8_t *frame, size_t len) {
      if (len < 17)
        return;
      uint16_t mmtype = static_cast<uint16_t>(frame[15] | (frame[16] << 8));
      if (mmtype == CC_DISCOVER_LIST_REQ)
        tt.enqueue(0, discover_reply);
    };
    Engine engine(&t);
    std::vector<Device> devices;
    std::vector<Link> links;
    engine.discover(5.0, devices, links);
    if (engine.chipset_by_mac_.size() > 128) {
      std::fprintf(stderr, "chipset cache grew to %zu entries\n", engine.chipset_by_mac_.size());
      return 1;
    }
  }
  {
    TestTransport t;
    t.on_send = [&](TestTransport &tt, const uint8_t *frame, size_t len) {
      if (len < 41 || frame[12] != 0x88 || frame[13] != 0xE1 || frame[14] != 0x00)
        return;
      uint16_t mmtype = static_cast<uint16_t>(frame[15] | (frame[16] << 8));
      if (mmtype != VS_MOD_OP_REQ)
        return;
      Mac adapter{};
      std::memcpy(adapter.data(), frame, 6);
      const uint8_t *hdr = frame + 20;
      uint32_t clen = static_cast<uint32_t>(hdr[17] | (hdr[18] << 8));
      uint32_t off = static_cast<uint32_t>(hdr[19] | (hdr[20] << 8));
      if (off + clen > 9072)
        return;
      Bytes r;
      r.insert(r.end(), tt.own.begin(), tt.own.end());
      r.insert(r.end(), adapter.begin(), adapter.end());
      Bytes h = from_hex("88e100b1a000b052");
      r.insert(r.end(), h.begin(), h.end());
      Bytes pl(27, 0);
      pl[23] = static_cast<uint8_t>(off & 0xFF);
      pl[24] = static_cast<uint8_t>((off >> 8) & 0xFF);
      r.insert(r.end(), pl.begin(), pl.end());
      r.insert(r.end(), clen, 0);
      tt.enqueue(0, r);
    };
    Engine engine(&t);
    for (unsigned i = 0; i < 200; i++) {
      Mac m = {0x02, 0x00, 0x00, 0x00, static_cast<uint8_t>(i >> 8), static_cast<uint8_t>(i & 0xFF)};
      (void)engine.pib_size(m);
    }
    if (engine.pib_size_by_mac_.size() > 128) {
      std::fprintf(stderr, "PIB size cache grew to %zu entries\n", engine.pib_size_by_mac_.size());
      return 1;
    }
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
  if (check == "pib-size-retry")
    return check_pib_size_retry();
  if (check == "time-budget")
    return check_time_budget();
  if (check == "device-info-cache")
    return check_device_info_cache();
  if (check == "memory-bound")
    return check_memory_bound();
  std::fprintf(stderr, "unknown check: %s\n", check.c_str());
  return 2;
}
