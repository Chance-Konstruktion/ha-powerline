#include "homeplug.h"

#include <algorithm>
#include <cstdio>
#include <cstring>

namespace esphome {
namespace powerline_probe {
namespace hp {

// ===========================================================================
//  small helpers
// ===========================================================================

static inline uint16_t le16(const uint8_t *p) { return static_cast<uint16_t>(p[0] | (p[1] << 8)); }
static inline uint32_t le32(const uint8_t *p) {
  return static_cast<uint32_t>(p[0]) | (static_cast<uint32_t>(p[1]) << 8) | (static_cast<uint32_t>(p[2]) << 16) |
         (static_cast<uint32_t>(p[3]) << 24);
}

static Mac mac_at(const uint8_t *p) {
  Mac m;
  std::memcpy(m.data(), p, 6);
  return m;
}

std::string mac_to_str(const uint8_t *b) {
  char buf[18];
  std::snprintf(buf, sizeof(buf), "%02X:%02X:%02X:%02X:%02X:%02X", b[0], b[1], b[2], b[3], b[4], b[5]);
  return std::string(buf);
}

bool mac_from_str(const std::string &s, Mac &out) {
  uint8_t digits[12];
  size_t n = 0;
  for (char c : s) {
    if (c == ':' || c == '-' || c == ' ')
      continue;
    int v;
    if (c >= '0' && c <= '9')
      v = c - '0';
    else if (c >= 'a' && c <= 'f')
      v = c - 'a' + 10;
    else if (c >= 'A' && c <= 'F')
      v = c - 'A' + 10;
    else
      return false;
    if (n >= 12)
      return false;
    digits[n++] = static_cast<uint8_t>(v);
  }
  if (n != 12)
    return false;
  for (size_t i = 0; i < 6; i++)
    out[i] = static_cast<uint8_t>((digits[2 * i] << 4) | digits[2 * i + 1]);
  return true;
}

// bytes.decode("ascii", errors="ignore")
static std::string ascii_ignore(const uint8_t *p, size_t n) {
  std::string s;
  s.reserve(n);
  for (size_t i = 0; i < n; i++)
    if (p[i] < 0x80)
      s.push_back(static_cast<char>(p[i]));
  return s;
}

static std::string rstrip_nul(std::string s) {
  while (!s.empty() && s.back() == '\0')
    s.pop_back();
  return s;
}

static bool py_space(char c) {
  return c == ' ' || (c >= '\t' && c <= '\r') || (c >= 0x1c && c <= 0x1f);
}

// s.strip("\x00").strip()
static std::string strip_nul_then_ws(const std::string &in) {
  size_t b = 0, e = in.size();
  while (b < e && in[b] == '\0')
    b++;
  while (e > b && in[e - 1] == '\0')
    e--;
  while (b < e && py_space(in[b]))
    b++;
  while (e > b && py_space(in[e - 1]))
    e--;
  // then keep printable ASCII only, like _hfid_text(): some Broadcom
  // adapters answer the manufacturer HFID with a lone 0x02
  std::string out;
  for (size_t k = b; k < e; k++)
    if (in[k] >= ' ' && in[k] <= '~')
      out += in[k];
  size_t ob = 0, oe = out.size();
  while (ob < oe && out[ob] == ' ')
    ob++;
  while (oe > ob && out[oe - 1] == ' ')
    oe--;
  return out.substr(ob, oe - ob);
}

static const size_t MAX_CACHE_ENTRIES = 128;

template <typename T> static void bounded_push(std::vector<T> &v, const T &value) {
  if (v.size() >= MAX_CACHE_ENTRIES)
    v.erase(v.begin());
  v.push_back(value);
}

const char *chip_name(Chip c) {
  switch (c) {
    case Chip::BROADCOM:
      return "broadcom";
    case Chip::QUALCOMM:
      return "qualcomm";
    default:
      return "unknown";
  }
}

// ===========================================================================
//  frame builders (frames.py)
// ===========================================================================

static void pad_to_min(Bytes &f) {
  if (f.size() < ETH_MIN)
    f.resize(ETH_MIN, 0);
}

static void put_eth(Bytes &f, const Mac &dst, const Mac &src, uint16_t ethertype) {
  f.insert(f.end(), dst.begin(), dst.end());
  f.insert(f.end(), src.begin(), src.end());
  f.push_back(static_cast<uint8_t>(ethertype >> 8));
  f.push_back(static_cast<uint8_t>(ethertype & 0xFF));
}

Bytes build_hpav_frame(const Mac &dst, const Mac &src, uint16_t mmtype, const uint8_t *payload, size_t n) {
  Bytes f;
  f.reserve(std::max<size_t>(ETH_MIN, ETH_HDR + 5 + n));
  put_eth(f, dst, src, ETHERTYPE_HPAV);
  f.push_back(0x01);  // MMV
  f.push_back(static_cast<uint8_t>(mmtype & 0xFF));
  f.push_back(static_cast<uint8_t>(mmtype >> 8));
  f.push_back(0x00);  // FMI
  f.push_back(0x00);
  if (payload != nullptr)
    f.insert(f.end(), payload, payload + n);
  pad_to_min(f);
  return f;
}

Bytes build_qca_frame(const Mac &dst, const Mac &src, uint16_t mmtype, const uint8_t *payload, size_t n) {
  Bytes p = {0x00, 0xB0, 0x52};  // QCA OUI
  if (payload != nullptr)
    p.insert(p.end(), payload, payload + n);
  return build_hpav_frame(dst, src, mmtype, p.data(), p.size());
}

Bytes build_qca_vs0_frame(const Mac &dst, const Mac &src, uint16_t mmtype, const uint8_t *payload, size_t n) {
  Bytes f;
  f.reserve(std::max<size_t>(ETH_MIN, ETH_HDR + 6 + n));
  put_eth(f, dst, src, ETHERTYPE_HPAV);
  f.push_back(0x00);  // MMV 0, no FMI on the wire
  f.push_back(static_cast<uint8_t>(mmtype & 0xFF));
  f.push_back(static_cast<uint8_t>(mmtype >> 8));
  f.push_back(0x00);
  f.push_back(0xB0);
  f.push_back(0x52);
  if (payload != nullptr)
    f.insert(f.end(), payload, payload + n);
  pad_to_min(f);
  return f;
}

Bytes build_mx_frame(const Mac &dst, const Mac &src, uint16_t mmtype, uint8_t seq, const uint8_t *payload, size_t n) {
  Bytes f;
  f.reserve(std::max<size_t>(ETH_MIN, ETH_HDR + 9 + n));
  put_eth(f, dst, src, ETHERTYPE_MEDIAXTREAM);
  f.push_back(0x02);  // version
  f.push_back(static_cast<uint8_t>(mmtype & 0xFF));
  f.push_back(static_cast<uint8_t>(mmtype >> 8));
  f.push_back(0x00);  // FragInfo
  f.push_back(0x00);
  f.push_back(0x00);  // Gigle OUI 00:1f:84
  f.push_back(0x1F);
  f.push_back(0x84);
  f.push_back(seq);
  if (payload != nullptr)
    f.insert(f.end(), payload, payload + n);
  pad_to_min(f);
  return f;
}

// ===========================================================================
//  parsers (parsers.py)
// ===========================================================================

int decode_phy_rate(uint16_t raw) {
  // Bits 11-15 are flags, the rate is the low 11 bits (parsers.py).
  return raw & 0x07FF;
}

std::vector<Station> parse_discover_cnf(const uint8_t *d, size_t n) {
  std::vector<Station> out;
  size_t off = ETH_HDR + HPAV_MME_HDR;
  if (n < off + 1)
    return out;
  unsigned cnt = d[off];
  off += 1;
  for (unsigned i = 0; i < cnt; i++) {
    if (off + 12 > n)
      break;
    static const uint8_t zeros[6] = {0, 0, 0, 0, 0, 0};
    if (std::memcmp(d + off, zeros, 6) == 0)
      break;  // padding of a reply cut short, not a station
    Station s;
    s.mac = mac_at(d + off);
    s.tei = d[off + 6];
    s.same_network = d[off + 7] == 1;
    off += 12;
    out.push_back(s);
  }
  return out;
}

bool parse_mx_discover_cnf(const uint8_t *d, size_t n, MxDiscover &out) {
  size_t off = ETH_HDR + MX_MME_HDR;
  size_t pn = n > off ? n - off : 0;
  const uint8_t *p = d + off;
  if (pn < 2)
    return false;
  out.ethernet = p[0] == 0x01;
  size_t hfid_len = p[1];
  out.hfid.clear();
  if (hfid_len > 0 && pn >= 2 + hfid_len)
    out.hfid = rstrip_nul(ascii_ignore(p + 2, hfid_len));
  return true;
}

// Length of one network record: 19 bytes in the documented layout (then one
// backup CCo MAC per network and zero padding), else 17 (see parsers.py).
static size_t mx_nw_record_size(const uint8_t *p, size_t pn) {
  size_t num_nw = pn > 0 ? p[0] : 0;
  size_t end = 1 + 19 * num_nw;
  if (num_nw == 0 || pn < end)
    return 17;
  for (size_t q = 1; q < end; q += 19)
    if (p[q + 16] > 1 || p[q + 18] > 2)
      return 17;
  for (size_t q = end + 6 * num_nw; q < pn; q++)
    if (p[q] != 0)
      return 17;
  return 19;
}

NwInfo parse_mx_nw_info_cnf(const uint8_t *d, size_t n) {
  NwInfo result;
  size_t off = ETH_HDR + MX_MME_HDR;
  size_t pn = n > off ? n - off : 0;
  const uint8_t *p = d + off;
  if (pn < 1)
    return result;

  unsigned num_nw = p[0];
  size_t q = 1;
  const size_t record_size = mx_nw_record_size(p, pn);
  for (unsigned i = 0; i < num_nw; i++) {
    if (q + record_size > pn)
      break;
    Network nw;
    nw.cco_mac = mac_at(p + q + 10);
    nw.joined = record_size != 19 || p[q + 18] == 0;
    q += record_size;
    result.networks.push_back(nw);
  }

  if (record_size == 19 || q >= pn)
    return result;

  size_t remaining = pn - q;
  bool parse_implicit = false;
  if (remaining > 0) {
    unsigned num_sta = p[q];
    size_t expected_min = q + 1 + static_cast<size_t>(num_sta) * 13;
    static const uint8_t zeros[6] = {0, 0, 0, 0, 0, 0};
    if (num_sta == 0 && remaining >= 6 && std::memcmp(p + q, zeros, 6) != 0) {
      parse_implicit = true;
    } else if (num_sta > 0 && expected_min <= pn) {
      q += 1;
      for (unsigned i = 0; i < num_sta; i++) {
        if (q + 13 > pn)
          break;
        Station s;
        s.mac = mac_at(p + q);
        int tx = 0, rx = 0;
        if (q + 17 <= pn) {
          tx = le16(p + q + 13);
          rx = le16(p + q + 15);
          q += 17;
        } else if (q + 15 <= pn) {
          tx = p[q + 13] * 2;
          rx = p[q + 14] * 2;
          q += 15;
        } else {
          q += 13;
        }
        s.tx_rate = tx;
        s.rx_rate = rx;
        result.stations.push_back(s);
      }
      return result;
    } else {
      parse_implicit = true;
    }
  }

  if (parse_implicit) {
    while (q + 6 <= pn) {
      bool zero = true;
      for (int i = 0; i < 6; i++)
        if (p[q + i] != 0)
          zero = false;
      if (zero)
        break;
      Station s;
      s.mac = mac_at(p + q);
      result.stations.push_back(s);
      size_t step = (q + 13 <= pn) ? 13 : 6;
      q += step;
    }
  }
  return result;
}

Bytes parse_mx_get_param_cnf(const uint8_t *d, size_t n) {
  size_t off = ETH_HDR + MX_MME_HDR;
  size_t pn = n > off ? n - off : 0;
  const uint8_t *p = d + off;
  if (pn < 3)
    return Bytes();
  unsigned octets = p[0];
  unsigned num = le16(p + 1);
  if (octets != 1 && octets != 2 && octets != 4)
    return Bytes();
  if (num == 0 || num > 2000)
    return Bytes();
  size_t end = 3 + static_cast<size_t>(octets) * num;
  if (end > pn)
    return Bytes();
  return Bytes(p + 3, p + end);
}

std::vector<Station> parse_mx_nw_stats_cnf(const uint8_t *d, size_t n) {
  std::vector<Station> out;
  size_t off = ETH_HDR + MX_MME_HDR;
  size_t pn = n > off ? n - off : 0;
  const uint8_t *p = d + off;
  if (pn < 1)
    return out;
  // The first record is usually the responder itself (its rated capability,
  // not a link): skip any record carrying the responder's MAC.
  Mac responder = mac_at(d + 6);
  unsigned cnt = p[0];
  size_t q = 1;
  for (unsigned i = 0; i < cnt; i++) {
    if (q + 10 > pn)
      break;
    Mac mac = mac_at(p + q);
    uint16_t tx_raw = le16(p + q + 6);
    uint16_t rx_raw = le16(p + q + 8);
    q += 10;
    if (mac == responder)
      continue;
    Station s;
    s.mac = mac;
    s.tx_rate = decode_phy_rate(tx_raw);
    s.rx_rate = decode_phy_rate(rx_raw);
    out.push_back(s);
  }
  return out;
}

bool parse_mx_status_ind(const uint8_t *d, size_t n, StatusInd &out) {
  size_t off = ETH_HDR + MX_MME_HDR;
  size_t pn = n > off ? n - off : 0;
  const uint8_t *p = d + off;
  if (pn < 8)
    return false;
  out.mac = mac_at(d + 6);
  out.tx_rate = le16(p + 4) * 2;
  out.rx_rate = le16(p + 6) * 2;
  return true;
}

std::vector<Station> parse_qca_nw_stats_cnf(const uint8_t *d, size_t n) {
  std::vector<Station> out;
  size_t off = ETH_HDR + HPAV_MME_HDR + 3;
  if (n < off + 1)
    return out;
  unsigned cnt = d[off];
  off += 1;
  for (unsigned i = 0; i < cnt; i++) {
    if (off + 10 > n)
      break;
    Station s;
    s.mac = mac_at(d + off);
    s.tx_rate = le16(d + off + 6);
    s.rx_rate = le16(d + off + 8);
    off += 10;
    out.push_back(s);
  }
  return out;
}

bool parse_qca_nw_info_cnf(const uint8_t *d, size_t n, int &tx, int &rx) {
  if (n <= ETH_HDR)
    return false;
  const uint8_t *p = d + ETH_HDR;
  size_t pn = n - ETH_HDR;
  if (pn < 8)
    return false;
  uint32_t t = le32(p + pn - 8);
  uint32_t r = le32(p + pn - 4);
  if (t > 5000 || r > 5000 || (t == 0 && r == 0))
    return false;
  tx = static_cast<int>(t * 21 / 16);
  rx = static_cast<int>(r * 21 / 16);
  return true;
}

std::vector<std::pair<Mac, std::pair<int, int>>> parse_qca_nw_info_stations(const uint8_t *d, size_t n,
                                                                          const std::vector<Mac> &peers) {
  std::vector<std::pair<Mac, std::pair<int, int>>> out;
  if (n <= ETH_HDR)
    return out;
  const uint8_t *p = d + ETH_HDR;
  size_t pn = n - ETH_HDR;
  for (const Mac &peer : peers) {
    // rfind: the last occurrence is the station entry
    long pos = -1;
    if (pn >= 6) {
      for (long i = static_cast<long>(pn) - 6; i >= 0; i--) {
        if (std::memcmp(p + i, peer.data(), 6) == 0) {
          pos = i;
          break;
        }
      }
    }
    if (pos < 0 || static_cast<size_t>(pos) + 24 > pn)
      continue;
    unsigned tx = le16(p + pos + 16);
    unsigned rx = le16(p + pos + 20);
    if ((tx || rx) && tx <= 5000 && rx <= 5000)
      out.push_back({peer, {static_cast<int>(tx * 21 / 16), static_cast<int>(rx * 21 / 16)}});
  }
  return out;
}

bool parse_qca_nw_info_cco(const uint8_t *d, size_t n, Mac &out) {
  if (n <= ETH_HDR)
    return false;
  const uint8_t *p = d + ETH_HDR;
  size_t pn = n - ETH_HDR;
  if (pn < 36)
    return false;
  bool all0 = true, allff = true;
  for (int i = 0; i < 6; i++) {
    if (p[30 + i] != 0)
      all0 = false;
    if (p[30 + i] != 0xFF)
      allff = false;
  }
  if (all0 || allff)
    return false;
  out = mac_at(p + 30);
  return true;
}

// ===========================================================================
//  engine
// ===========================================================================

Engine::Engine(Transport *t) : t_(t) { rx_.resize(MAX_FRAME); }

Device &Engine::DevList::setdefault(const Mac &m) {
  for (auto &d : v)
    if (d.mac == m)
      return d;
  Device d;
  d.mac = m;
  v.push_back(d);
  return v.back();
}

Device *Engine::DevList::find(const Mac &m) {
  for (auto &d : v)
    if (d.mac == m)
      return &d;
  return nullptr;
}

uint8_t Engine::next_seq() {
  uint8_t s = seq_;
  seq_ = static_cast<uint8_t>((seq_ % 255) + 1);
  return s;
}

bool Engine::budget_left() const { return static_cast<int32_t>(deadline_ms_ - t_->now_ms()) > 0; }

Engine::InfoCacheEntry *Engine::find_info_cache(const Mac &m) {
  for (auto &e : info_cache_)
    if (e.mac == m)
      return &e;
  return nullptr;
}

bool Engine::info_attempted(const Mac &m) const {
  return std::find(info_attempted_.begin(), info_attempted_.end(), m) != info_attempted_.end();
}

void Engine::mark_info_attempted(const Mac &m) {
  if (!info_attempted(m))
    bounded_push(info_attempted_, m);
}

Chip Engine::mac_chipset(const Mac &m) const {
  for (auto &e : chipset_by_mac_)
    if (e.first == m)
      return e.second;
  return Chip::UNKNOWN;
}

void Engine::mark_chipset(const Mac &m, Chip c) {
  for (auto &e : chipset_by_mac_) {
    if (e.first == m) {
      e.second = c;
      return;
    }
  }
  bounded_push(chipset_by_mac_, {m, c});
}

// _send_recv: send, then collect until the deadline. Frames not from
// expected_src are dropped (unicast commands); stop_on ends the wait after the
// first frame with that MMTYPE.
void Engine::send_recv(uint16_t ethertype, const Bytes &frame, uint32_t timeout_ms, const Mac *expected_src,
                       int stop_on, const FrameFn &fn) {
  if (!t_->send(frame.data(), frame.size()))
    tx_failed_ = true;
  uint32_t start = t_->now_ms();
  uint32_t deadline = start + timeout_ms;
  while (static_cast<int32_t>(deadline - t_->now_ms()) > 0) {
    uint32_t remaining = deadline - t_->now_ms();
    size_t n = t_->recv(ethertype, rx_.data(), rx_.size(), std::max<uint32_t>(50, remaining));
    if (n == 0)
      break;  // timeout (socket.timeout in the Python code)
    if (n < ETH_HDR + 3)
      continue;
    uint16_t mmtype = le16(rx_.data() + ETH_HDR + 1);
    Mac src = mac_at(rx_.data() + 6);
    if (expected_src != nullptr && src != *expected_src)
      continue;
    fn(mmtype, src, rx_.data(), n);
    if (stop_on >= 0 && mmtype == stop_on)
      break;
  }
}

// _listen: collect without sending.
void Engine::listen(uint16_t ethertype, uint32_t timeout_ms, const FrameFn &fn) {
  uint32_t deadline = t_->now_ms() + timeout_ms;
  while (static_cast<int32_t>(deadline - t_->now_ms()) > 0) {
    uint32_t remaining = deadline - t_->now_ms();
    size_t n = t_->recv(ethertype, rx_.data(), rx_.size(), std::max<uint32_t>(50, remaining));
    if (n == 0)
      break;
    if (n < ETH_HDR + 3)
      continue;
    uint16_t mmtype = le16(rx_.data() + ETH_HDR + 1);
    Mac src = mac_at(rx_.data() + 6);
    fn(mmtype, src, rx_.data(), n);
  }
}

void Engine::note_link(std::vector<Link> &links, const Mac &responder, const Mac &peer, int tx, int rx) {
  if (responder == peer)
    return;
  if (tx <= 0 && rx <= 0)
    return;
  for (auto &l : links) {
    if (l.src == responder && l.dst == peer) {
      l.tx_rate = tx;
      l.rx_rate = rx;
      return;
    }
  }
  links.push_back({responder, peer, tx, rx});
}

// ---------------------------------------------------------------------------
//  discovery (discovery.py)
// ---------------------------------------------------------------------------

void Engine::discover(double timeout_s, std::vector<Device> &out_devices, std::vector<Link> &links) {
  tx_failed_ = false;
  t_->open(ETHERTYPE_HPAV);
  t_->open(ETHERTYPE_MEDIAXTREAM);
  src_mac_ = t_->own_mac();

  DevList devices;
  links.clear();

  // Step 1: CC_DISCOVER_LIST on 0x88E1 (works on all chipsets)
  {
    Bytes frame = build_hpav_frame(BROADCAST_MAC, src_mac_, CC_DISCOVER_LIST_REQ);
    uint32_t ms = static_cast<uint32_t>(std::min(timeout_s, 3.0) * 1000.0);
    send_recv(ETHERTYPE_HPAV, frame, ms, nullptr, -1, [&](uint16_t mmtype, const Mac &src, const uint8_t *d, size_t n) {
      if (mmtype != CC_DISCOVER_LIST_CNF)
        return;
      // The Ethernet source that answered our broadcast is the adapter on
      // this LAN: positive local-membership evidence (discovery.py step 1).
      // It keeps any same_network a previous response already gave it.
      Device &responder = devices.setdefault(src);
      responder.local_responder = true;
      for (const Station &sta : parse_discover_cnf(d, n)) {
        Device &dv = devices.setdefault(sta.mac);
        dv.same_network = sta.same_network ? Device::SameNet::TRUE_ : Device::SameNet::FALSE_;
        dv.has_tei = true;
        dv.tei = sta.tei;
      }
    });
  }

  // Step 2: MEDIAXTREAM Discover on 0x8912 (Broadcom only)
  {
    Bytes frame = build_mx_frame(BROADCAST_MAC, src_mac_, MX_DISCOVER_REQ, next_seq());
    send_recv(ETHERTYPE_MEDIAXTREAM, frame, 2000, nullptr, -1,
              [&](uint16_t mmtype, const Mac &src, const uint8_t *d, size_t n) {
                if (mmtype != MX_DISCOVER_CNF)
                  return;
                chipset_ = Chip::BROADCOM;
                mark_chipset(src, Chip::BROADCOM);
                Device &dv = devices.setdefault(src);
                dv.broadcom_discovered = true;
                MxDiscover info;
                if (parse_mx_discover_cnf(d, n, info)) {
                  if (!info.hfid.empty())
                    dv.model = info.hfid;
                  dv.has_interface = true;
                  dv.interface = info.ethernet ? "ethernet" : "plc";
                }
              });
  }

  deadline_ms_ = t_->now_ms() + 18000;  // DISCOVERY_RATE_BUDGET
  fetch_rates(devices, links);        // Step 3
  fetch_device_info(devices);         // Step 4
  fetch_network_roles(devices);       // Step 5

  // _annotate_capabilities
  for (auto &dv : devices.v) {
    Chip cs = mac_chipset(dv.mac);
    dv.chipset = cs != Chip::UNKNOWN ? cs : chipset_;
    dv.cap_vendor_mx = (cs == Chip::BROADCOM || cs == Chip::UNKNOWN);
    dv.cap_vendor_qca = (cs == Chip::QUALCOMM || cs == Chip::UNKNOWN);
    dv.cap_rate_polling = dv.tx_rate > 0 || dv.rx_rate > 0;
  }

  t_->close();
  out_devices = std::move(devices.v);
}

bool Engine::parse_station_rates(const uint8_t *d, size_t n, DevList &devices) {
  size_t off = ETH_HDR + MX_MME_HDR;
  size_t pn = n > off ? n - off : 0;
  const uint8_t *p = d + off;
  bool found = false;
  std::vector<Mac> macs;
  for (auto &dv : devices.v)
    macs.push_back(dv.mac);
  for (const Mac &mac : macs) {
    long idx = -1;
    if (pn >= 6) {
      for (size_t i = 0; i + 6 <= pn; i++) {
        if (std::memcmp(p + i, mac.data(), 6) == 0) {
          idx = static_cast<long>(i);
          break;
        }
      }
    }
    if (idx >= 0 && static_cast<size_t>(idx) + 10 <= pn) {
      unsigned tx = le16(p + idx + 6);
      unsigned rx = le16(p + idx + 8);
      if (tx > 1 && tx < 3000 && rx > 1 && rx < 3000) {
        Device *dv = devices.find(mac);
        dv->tx_rate = static_cast<int>(tx);
        dv->rx_rate = static_cast<int>(rx);
        found = true;
      }
    }
  }
  return found;
}

bool Engine::fetch_rates(DevList &devices, std::vector<Link> &links) {
  bool found = false;

  auto snapshot = [&]() {
    std::vector<Mac> macs;
    for (auto &dv : devices.v)
      macs.push_back(dv.mac);
    return macs;
  };

  // Q: Qualcomm VS_NW_INFO (0xA038)
  bool qca = false;
  for (const Mac &mac : snapshot()) {
    if (!budget_left())
      break;
    Bytes frame = build_qca_frame(mac, src_mac_, VS_NW_INFO_REQ);
    send_recv(ETHERTYPE_HPAV, frame, 1500, &mac, VS_NW_INFO_CNF,
              [&](uint16_t mmtype, const Mac &src, const uint8_t *d, size_t n) {
                if (mmtype != VS_NW_INFO_CNF)
                  return;
                chipset_ = Chip::QUALCOMM;
                mark_chipset(src, Chip::QUALCOMM);
                qca = true;
                Mac cco;
                Device *self = devices.find(src);
                if (parse_qca_nw_info_cco(d, n, cco) && self != nullptr) {
                  self->has_cco = true;
                  self->cco_mac = cco;
                }
                std::vector<Mac> peers;
                for (auto &dv : devices.v)
                  if (dv.mac != src)
                    peers.push_back(dv.mac);
                auto per_peer = parse_qca_nw_info_stations(d, n, peers);
                bool have_rates = false;
                int tx = 0, rx = 0;
                if (!per_peer.empty()) {
                  for (auto &pp : per_peer)
                    note_link(links, src, pp.first, pp.second.first, pp.second.second);
                  // fastest link (first one wins a tie, like Python's max())
                  size_t best = 0;
                  for (size_t i = 1; i < per_peer.size(); i++) {
                    int a = per_peer[i].second.first + per_peer[i].second.second;
                    int b = per_peer[best].second.first + per_peer[best].second.second;
                    if (a > b)
                      best = i;
                  }
                  tx = per_peer[best].second.first;
                  rx = per_peer[best].second.second;
                  have_rates = true;
                }
                if (!have_rates)
                  have_rates = parse_qca_nw_info_cnf(d, n, tx, rx);
                if (have_rates && self != nullptr) {
                  self->tx_rate = tx;
                  self->rx_rate = rx;
                  found = true;
                }
              });
  }
  if (qca) {
    bool all_qca = true;
    for (auto &dv : devices.v)
      if (mac_chipset(dv.mac) != Chip::QUALCOMM)
        all_qca = false;
    if (all_qca) {
      if (devices.v.size() == 2) {
        Device &a = devices.v[0];
        Device &b = devices.v[1];
        int ab = a.tx_rate ? a.tx_rate : b.rx_rate;
        int ba = a.rx_rate ? a.rx_rate : b.tx_rate;
        if (ab || ba) {
          a.tx_rate = ab;
          a.rx_rate = ba;
          b.tx_rate = ba;
          b.rx_rate = ab;
          found = true;
        }
      }
      return found;
    }
    // mixed network: fall through to the Broadcom methods
  }

  // Shared handling of one station record from NW_STATS / LINK_STATS / NW_INFO.
  auto apply_station = [&](const Mac &src, const Station &sta, bool mirror) {
    if (sta.tx_rate > 0 || sta.rx_rate > 0) {
      Device &dv = devices.setdefault(sta.mac);
      dv.tx_rate = sta.tx_rate;
      dv.rx_rate = sta.rx_rate;
      if (mirror) {
        // _mirror_link_rate: the responder gets the rate too if it has none
        Device *r = devices.find(src);
        if (r != nullptr && src != sta.mac && r->tx_rate == 0 && r->rx_rate == 0) {
          r->tx_rate = sta.tx_rate;
          r->rx_rate = sta.rx_rate;
        }
      }
      note_link(links, src, sta.mac, sta.tx_rate, sta.rx_rate);
      found = true;
    }
  };

  // A: MX NW_STATS (0xA02C), unicast to each non-QCA adapter
  for (const Mac &mac : snapshot()) {
    if (!budget_left())
      break;
    if (mac_chipset(mac) == Chip::QUALCOMM)
      continue;
    Bytes frame = build_mx_frame(mac, src_mac_, MX_NW_STATS_REQ, next_seq());
    send_recv(ETHERTYPE_MEDIAXTREAM, frame, 2000, nullptr, -1,
              [&](uint16_t mmtype, const Mac &src, const uint8_t *d, size_t n) {
                if (mmtype != MX_NW_STATS_CNF)
                  return;
                chipset_ = Chip::BROADCOM;
                mark_chipset(src, Chip::BROADCOM);
                for (const Station &sta : parse_mx_nw_stats_cnf(d, n))
                  apply_station(src, sta, true);
              });
  }

  // P: passive 0x6046 listening (Broadcom) -- after the active queries, as
  // in discovery.py: some adapters broadcast rates every 2-5s and answer no
  // query at all. Listen only while a non-QCA adapter still has no rate (or
  // nothing has been found at all), so a network that answers does not pay
  // the 2s window on every poll. A broadcast must not overwrite a rate the
  // live query already delivered, and a found rate ends the hunt here.
  {
    bool missing = false;
    for (auto &dv : devices.v) {
      if (mac_chipset(dv.mac) != Chip::QUALCOMM && dv.tx_rate == 0 && dv.rx_rate == 0)
        missing = true;
    }
    if (missing || !found) {
      listen(ETHERTYPE_MEDIAXTREAM, 2000,
             [&](uint16_t mmtype, const Mac &, const uint8_t *d, size_t n) {
               if (mmtype != MX_STATUS_IND)
                 return;
               StatusInd info;
               if (!parse_mx_status_ind(d, n, info))
                 return;
               Device &dv = devices.setdefault(info.mac);
               mark_chipset(info.mac, Chip::BROADCOM);
               if (dv.tx_rate != 0 || dv.rx_rate != 0)
                 return;  // the live query is the better source
               if (info.tx_rate > 0 || info.rx_rate > 0) {
                 dv.tx_rate = info.tx_rate;
                 dv.rx_rate = info.rx_rate;
                 found = true;
                 chipset_ = Chip::BROADCOM;
               }
             });
    }
  }
  if (found)
    return true;
  if (!budget_left())
    return found;

  if (!found) {
    Bytes frame = build_mx_frame(BROADCAST_MAC, src_mac_, MX_NW_STATS_REQ, next_seq());
    send_recv(ETHERTYPE_MEDIAXTREAM, frame, 3000, nullptr, -1,
              [&](uint16_t mmtype, const Mac &src, const uint8_t *d, size_t n) {
                if (mmtype != MX_NW_STATS_CNF)
                  return;
                chipset_ = Chip::BROADCOM;
                for (const Station &sta : parse_mx_nw_stats_cnf(d, n))
                  apply_station(src, sta, true);
              });
  }
  if (found)
    return true;
  if (!budget_left())
    return found;

  // B: MX LINK_STATS (0xA032), unicast
  for (const Mac &mac : snapshot()) {
    if (!budget_left())
      break;
    Bytes frame = build_mx_frame(mac, src_mac_, MX_LINK_STATS_REQ, next_seq());
    send_recv(ETHERTYPE_MEDIAXTREAM, frame, 2000, nullptr, -1,
              [&](uint16_t mmtype, const Mac &src, const uint8_t *d, size_t n) {
                if (mmtype != MX_LINK_STATS_CNF)
                  return;
                chipset_ = Chip::BROADCOM;
                for (const Station &sta : parse_mx_nw_stats_cnf(d, n))
                  apply_station(src, sta, false);
              });
  }
  if (found)
    return true;
  if (!budget_left())
    return found;

  // C: MX GET_STATION_INFO (0xA04C), unicast
  for (const Mac &mac : snapshot()) {
    if (!budget_left())
      break;
    Bytes frame = build_mx_frame(mac, src_mac_, MX_GET_STATION_REQ, next_seq());
    send_recv(ETHERTYPE_MEDIAXTREAM, frame, 2000, nullptr, -1,
              [&](uint16_t mmtype, const Mac &, const uint8_t *d, size_t n) {
                if (mmtype == MX_GET_STATION_CNF && parse_station_rates(d, n, devices))
                  found = true;
              });
  }
  if (found)
    return true;
  if (!budget_left())
    return found;

  // D: MX NW_INFO (0xA028), unicast; E: broadcast
  static const uint8_t nw_info_payload[2] = {0x00, 0x01};
  auto nw_info_handler = [&](uint16_t mmtype, const Mac &src, const uint8_t *d, size_t n) {
    if (mmtype != MX_NW_INFO_CNF)
      return;
    chipset_ = Chip::BROADCOM;
    NwInfo info = parse_mx_nw_info_cnf(d, n);
    for (const Station &sta : info.stations)
      apply_station(src, sta, false);
  };
  for (const Mac &mac : snapshot()) {
    if (!budget_left())
      break;
    Bytes frame = build_mx_frame(mac, src_mac_, MX_NW_INFO_REQ, next_seq(), nw_info_payload, 2);
    send_recv(ETHERTYPE_MEDIAXTREAM, frame, 2000, nullptr, -1, nw_info_handler);
  }
  if (found)
    return true;
  if (!budget_left())
    return found;
  {
    Bytes frame = build_mx_frame(BROADCAST_MAC, src_mac_, MX_NW_INFO_REQ, next_seq(), nw_info_payload, 2);
    send_recv(ETHERTYPE_MEDIAXTREAM, frame, 3000, nullptr, -1, nw_info_handler);
  }
  if (found)
    return true;
  if (!budget_left())
    return found;

  // F: Qualcomm VS_NW_STATS (0xA048) on 0x88E1, broadcast (fallback)
  {
    Bytes frame = build_qca_frame(BROADCAST_MAC, src_mac_, VS_NW_STATS_REQ);
    send_recv(ETHERTYPE_HPAV, frame, 3000, nullptr, -1,
              [&](uint16_t mmtype, const Mac &src, const uint8_t *d, size_t n) {
                if (mmtype != VS_NW_STATS_CNF)
                  return;
                chipset_ = Chip::QUALCOMM;
                for (const Station &sta : parse_qca_nw_stats_cnf(d, n)) {
                  Device *dv = devices.find(sta.mac);
                  if (dv != nullptr) {
                    dv->tx_rate = sta.tx_rate;
                    dv->rx_rate = sta.rx_rate;
                    note_link(links, src, sta.mac, sta.tx_rate, sta.rx_rate);
                    found = true;
                  }
                }
              });
  }
  return found;
}

void Engine::fetch_network_roles(DevList &devices) {
  static const uint8_t payload[2] = {0x00, 0x01};
  std::vector<Mac> macs;
  for (auto &dv : devices.v)
    macs.push_back(dv.mac);
  for (const Mac &mac : macs) {
    if (!budget_left())
      break;
    if (mac_chipset(mac) == Chip::QUALCOMM)
      continue;
    if (std::find(roles_attempted_.begin(), roles_attempted_.end(), mac) != roles_attempted_.end())
      continue;
    bounded_push(roles_attempted_, mac);
    Bytes frame = build_mx_frame(mac, src_mac_, MX_NW_INFO_REQ, next_seq(), payload, 2);
    send_recv(ETHERTYPE_MEDIAXTREAM, frame, 1500, nullptr, -1,
              [&](uint16_t mmtype, const Mac &src, const uint8_t *d, size_t n) {
                if (mmtype != MX_NW_INFO_CNF)
                  return;
                NwInfo info = parse_mx_nw_info_cnf(d, n);
                for (const Network &nw : info.networks) {
                  static const Mac zero = {0, 0, 0, 0, 0, 0};
                  if (!nw.joined || nw.cco_mac == zero)
                    continue;
                  bool set = false;
                  for (auto &e : cco_by_mac_) {
                    if (e.first == src) {
                      e.second = nw.cco_mac;
                      set = true;
                    }
                  }
                  if (!set)
                    bounded_push(cco_by_mac_, {src, nw.cco_mac});
                }
              });
  }
  for (auto &dv : devices.v) {
    for (auto &e : cco_by_mac_) {
      if (e.first == dv.mac) {
        dv.has_cco = true;
        dv.cco_mac = e.second;
      }
    }
  }
}

// vs_sw_ver confirmation body as avm_info.parse_confirmation/version_text:
// only a complete, printable version of the declared length counts.
static bool parse_vs_sw_ver_cnf(const uint8_t *d, size_t n, uint8_t mmv, std::string &out) {
  if (mmv > 1)
    return false;
  size_t base = ETH_HDR + 3 + (mmv == 1 ? 2 : 0);
  if (n < base + 6)
    return false;
  if (d[14] != mmv || d[15] != 0x01 || d[16] != 0xA0)
    return false;
  if (mmv == 1 && d[17] != 0)
    return false;
  if (d[base] != 0x00 || d[base + 1] != 0xB0 || d[base + 2] != 0x52 || d[base + 3] != 0)
    return false;
  size_t body = base + 4;
  size_t bn = n - body;
  if (bn < 2)
    return false;
  size_t ver_len = d[body + 1];
  if (ver_len == 0 || ver_len > bn - 2)
    return false;
  size_t end = ver_len;
  while (end > 0 && d[body + 2 + end - 1] == 0)
    end--;
  if (end == 0)
    return false;
  for (size_t i = 0; i < end; i++) {
    uint8_t c = d[body + 2 + i];
    if (c < 32 || c > 126)
      return false;
  }
  size_t b = 0, e = end;
  while (b < e && d[body + 2 + b] == ' ')
    b++;
  while (e > b && d[body + 2 + e - 1] == ' ')
    e--;
  if (b == e)
    return false;
  out.assign(reinterpret_cast<const char *>(d + body + 2 + b), e - b);
  return true;
}

void Engine::fetch_device_info(DevList &devices) {
  static const uint32_t DEVICE_INFO_MAX_AGE_MS = 3600000;
  const uint32_t now = t_->now_ms();
  std::vector<Mac> macs;
  for (auto &dv : devices.v)
    macs.push_back(dv.mac);
  for (const Mac &mac : macs) {
    Device *dev = devices.find(mac);
    InfoCacheEntry *known = find_info_cache(mac);
    bool reused = false;
    if (known != nullptr && static_cast<uint32_t>(now - known->at_ms) < DEVICE_INFO_MAX_AGE_MS) {
      if (dev->model.empty())
        dev->model = known->model;
      if (dev->firmware_ver.empty())
        dev->firmware_ver = known->firmware_ver;
      reused = true;
    }
    Chip cs = mac_chipset(mac);
    bool skip = info_attempted(mac) && !dev->firmware_ver.empty() &&
                (!dev->model.empty() || cs != Chip::BROADCOM);
    if (!skip) {
      if (!budget_left())
        break;
      mark_info_attempted(mac);

      if (cs == Chip::BROADCOM || cs == Chip::UNKNOWN) {
        // MX Get Parameter: manufacturer HFID -> model
        if (dev->model.empty()) {
          uint8_t pl[2] = {PARAM_MANUFACTURER_HFID & 0xFF, PARAM_MANUFACTURER_HFID >> 8};
          Bytes frame = build_mx_frame(mac, src_mac_, MX_GET_PARAM_REQ, next_seq(), pl, 2);
          send_recv(ETHERTYPE_MEDIAXTREAM, frame, 1500, nullptr, -1,
                    [&](uint16_t mmtype, const Mac &, const uint8_t *d, size_t n) {
                      if (mmtype != MX_GET_PARAM_CNF)
                        return;
                      Bytes val = parse_mx_get_param_cnf(d, n);
                      std::string s = strip_nul_then_ws(ascii_ignore(val.data(), val.size()));
                      if (!s.empty())
                        dev->model = s;
                    });
        }
        // MX Get Parameter: user HFID -> firmware/name
        if (dev->firmware_ver.empty()) {
          uint8_t pl[2] = {PARAM_USER_HFID & 0xFF, PARAM_USER_HFID >> 8};
          Bytes frame = build_mx_frame(mac, src_mac_, MX_GET_PARAM_REQ, next_seq(), pl, 2);
          send_recv(ETHERTYPE_MEDIAXTREAM, frame, 1500, nullptr, -1,
                    [&](uint16_t mmtype, const Mac &, const uint8_t *d, size_t n) {
                      if (mmtype != MX_GET_PARAM_CNF)
                        return;
                      Bytes val = parse_mx_get_param_cnf(d, n);
                      std::string s = strip_nul_then_ws(ascii_ignore(val.data(), val.size()));
                      if (!s.empty())
                        dev->firmware_ver = s;
                    });
        }
      }

      if (cs == Chip::QUALCOMM || cs == Chip::UNKNOWN) {
        if (dev->firmware_ver.empty()) {
          auto query_sw_ver = [&](uint8_t mmv) {
            Bytes frame = mmv == 1 ? build_qca_frame(mac, src_mac_, VS_SW_VER_REQ)
                                   : build_qca_vs0_frame(mac, src_mac_, VS_SW_VER_REQ, nullptr, 0);
            bool heard = false;
            send_recv(ETHERTYPE_HPAV, frame, 1500, &mac, -1,
                      [&](uint16_t mmtype, const Mac &, const uint8_t *d, size_t n) {
                        if (mmtype != VS_SW_VER_CNF)
                          return;
                        heard = true;
                        std::string ver;
                        if (parse_vs_sw_ver_cnf(d, n, mmv, ver) && dev->firmware_ver.empty())
                          dev->firmware_ver = ver;
                      });
            return heard;
          };
          // Like avm_info.query: MMV 0 only after MMV 1 stayed completely silent.
          if (!query_sw_ver(1) && dev->firmware_ver.empty())
            query_sw_ver(0);
        }
      }
    }
    if (!dev->firmware_ver.empty()) {
      InfoCacheEntry *entry = find_info_cache(mac);
      uint32_t at = (reused && entry != nullptr) ? entry->at_ms : now;
      std::string model = !dev->model.empty() ? dev->model : (entry != nullptr ? entry->model : "");
      if (entry == nullptr) {
        bounded_push(info_cache_, {mac, at, model, dev->firmware_ver});
      } else {
        entry->at_ms = at;
        entry->model = model;
        entry->firmware_ver = dev->firmware_ver;
      }
    }
    known = find_info_cache(mac);
    if (known != nullptr) {
      if (dev->model.empty())
        dev->model = known->model;
      if (dev->firmware_ver.empty())
        dev->firmware_ver = known->firmware_ver;
    }
  }
}

// ---------------------------------------------------------------------------
//  state queries (state.py, pib.py read path, av1300.py read path)
// ---------------------------------------------------------------------------

static bool is_fritz_mac(const Mac &m) {
  static const char *const prefixes[] = {"5C:49:79", "F0:B0:14", "9C:C7:A6", "38:10:D5",
                                         "C0:25:06", "E0:28:6D", "00:04:0E"};
  std::string text = mac_to_str(m);
  for (const char *prefix : prefixes)
    if (text.compare(0, 8, prefix) == 0)
      return true;
  return false;
}

// Module-op read (0xA0B0, op 0x0100) of one PIB chunk.
bool Engine::qca_read_chunk(const Mac &mac, uint32_t offset, uint32_t clen, Bytes &out) {
  // _QCA_HDR_READ[:21] with the length at 17 and the offset at 19 patched in
  uint8_t hdr[21] = {0, 0, 0, 0, 0x01, 0, 0, 0x12, 0, 0, 0, 0, 0, 0x02, 0x70, 0, 0, 0x78, 0x05, 0, 0};
  hdr[17] = static_cast<uint8_t>(clen & 0xFF);
  hdr[18] = static_cast<uint8_t>((clen >> 8) & 0xFF);
  hdr[19] = static_cast<uint8_t>(offset & 0xFF);
  hdr[20] = static_cast<uint8_t>((offset >> 8) & 0xFF);
  Bytes frame = build_qca_vs0_frame(mac, src_mac_, VS_MOD_OP_REQ, hdr, sizeof(hdr));
  bool got = false;
  send_recv(ETHERTYPE_HPAV, frame, 2000, &mac, VS_MOD_OP_CNF,
            [&](uint16_t mmtype, const Mac &, const uint8_t *d, size_t n) {
              if (mmtype != VS_MOD_OP_CNF || got)
                return;
              if (n < ETH_HDR + 6 + 27)
                return;  // a cut-short confirmation has no payload
              const uint8_t *pl = d + ETH_HDR + 6;  // after MMV + MMTYPE + OUI
              size_t pn = n - (ETH_HDR + 6);
              if (le32(pl + 23) != offset)
                return;
              size_t take = std::min<size_t>(clen, pn - 27);
              out.assign(pl + 27, pl + 27 + take);
              got = true;
            });
  return got && !out.empty();
}

bool Engine::pib_readable(const Mac &mac, uint32_t offset) {
  Bytes chunk;
  return qca_read_chunk(mac, offset, 16, chunk) && chunk.size() == 16;
}

uint32_t Engine::pib_size(const Mac &mac) {
  for (auto &e : pib_size_by_mac_)
    if (e.first == mac)
      return e.second;
  uint32_t size = QCA_PIB_SIZE;
  bool conclusive = true;
  for (uint32_t candidate : {AV1300_PIB_SIZE, AVM_PIB_SIZE}) {
    if (candidate <= QCA_PIB_SIZE)
      continue;
    // accepted only if a read just below succeeds and a read at it fails
    bool bigger = pib_readable(mac, candidate - 16) && !pib_readable(mac, candidate);
    if (bigger) {
      size = candidate;
      break;
    }
  }
  if (size == QCA_PIB_SIZE && conclusive) {
    // Only remember the generic size when the adapter actually answered
    // inside it; a silent adapter is probed again next time.
    conclusive = pib_readable(mac, QCA_PIB_SIZE - 16);
  }
  if (conclusive)
    bounded_push(pib_size_by_mac_, {mac, size});
  return size;
}

// Reads the whole PIB in chunks (so a read failure anywhere aborts, as in
// Python) but keeps only the bytes at the requested offsets: the 22 KB AV1300
// PIB never has to fit into RAM.
bool Engine::read_pib_samples(const Mac &mac, uint32_t size, std::vector<std::pair<uint32_t, uint8_t>> &samples) {
  uint32_t offset = 0;
  Bytes chunk;
  while (offset < size) {
    uint32_t clen = std::min(QCA_PIB_CHUNK, size - offset);
    chunk.clear();
    if (!qca_read_chunk(mac, offset, clen, chunk) || chunk.size() < clen)
      return false;
    for (auto &s : samples)
      if (s.first >= offset && s.first < offset + clen)
        s.second = chunk[s.first - offset];
    offset += clen;
  }
  return true;
}

bool Engine::get_param_value(const Mac &mac, uint16_t param_id, Bytes &out) {
  uint8_t pl[2] = {static_cast<uint8_t>(param_id & 0xFF), static_cast<uint8_t>(param_id >> 8)};
  Bytes frame = build_mx_frame(mac, src_mac_, MX_GET_PARAM_REQ, next_seq(), pl, 2);
  bool got = false;
  send_recv(ETHERTYPE_MEDIAXTREAM, frame, 1500, &mac, MX_GET_PARAM_CNF,
            [&](uint16_t mmtype, const Mac &, const uint8_t *d, size_t n) {
              if (mmtype != MX_GET_PARAM_CNF || got)
                return;
              Bytes val = parse_mx_get_param_cnf(d, n);
              if (!val.empty()) {
                out = std::move(val);
                got = true;
              }
            });
  return got;
}

static bool is_1220e_mac(const Mac &m) { return m[0] == 0xF0 && m[1] == 0xB0 && m[2] == 0x14; }

static uint32_t pib_checksum32(const uint8_t *p, size_t n) {
  uint32_t fold = 0;
  for (size_t i = 0; i + 3 < n; i += 4)
    fold ^= le32(p + i);
  return ~fold;
}

static bool valid_section_1220e(const uint8_t *pib, uint32_t start, uint32_t end) {
  const uint32_t data = start + 96;
  const uint8_t *header = pib + start;
  static const uint8_t hdr_magic[4] = {0x01, 0x00, 0x01, 0x00};
  return std::memcmp(header, hdr_magic, 4) == 0 && le32(header + 8) == data && le32(header + 16) == end - data &&
         le32(header + 28) == (end < AV1300_PIB_SIZE ? end : 0xFFFFFFFFu) && pib_checksum32(header, 92) == le32(header + 92) &&
         pib_checksum32(pib + data, end - data) == le32(header + 20);
}

static Tri led_state_1220e(const uint8_t *pib, size_t n, const Mac &mac) {
  static const char fw_marker[] = "PIB-QCA7500-3.1.0.0000-";
  static const char hfid_marker[] = "AVM Powerline 1220E\0";
  static const char model_marker[] = "FRITZ!Powerline 1220E\0";
  static const uint32_t LED_OFFSETS_1220E[7] = {0x2567, 0x2597, 0x259F, 0x25A7, 0x25AF, 0x25B7, 0x25BF};
  if (n != AV1300_PIB_SIZE || std::memcmp(pib + 0x3CC, mac.data(), 6) != 0 ||
      std::memcmp(pib + 0x200, fw_marker, sizeof(fw_marker) - 1) != 0 ||
      std::memcmp(pib + 0x3E4, hfid_marker, sizeof(hfid_marker) - 1) != 0 ||
      std::memcmp(pib + 0x434, model_marker, sizeof(model_marker) - 1) != 0 || !valid_section_1220e(pib, 0, 0x360) ||
      !valid_section_1220e(pib, 0x360, AV1300_PIB_SIZE))
    return Tri::NONE;
  bool all0 = true, all1 = true;
  for (uint32_t off : LED_OFFSETS_1220E) {
    if (pib[off] != 0)
      all0 = false;
    if (pib[off] != 1)
      all1 = false;
  }
  if (all0)
    return Tri::TRUE_;
  if (all1)
    return Tri::FALSE_;
  return Tri::NONE;
}

bool Engine::exchange_1220e(const Mac &mac, uint8_t op, const Bytes &body, uint32_t timeout_ms, Bytes &reply) {
  uint16_t len = static_cast<uint16_t>(body.size() + 4);
  Bytes request(4, 0);
  request.push_back(1);
  request.push_back(op);
  request.push_back(0);
  request.push_back(static_cast<uint8_t>(len & 0xFF));
  request.push_back(static_cast<uint8_t>((len >> 8) & 0xFF));
  request.insert(request.end(), body.begin(), body.end());
  Bytes frame = build_qca_vs0_frame(mac, src_mac_, VS_MOD_OP_REQ, request.data(), request.size());
  bool got = false, bad = false;
  static const uint8_t suffix[8] = {0x88, 0xE1, 0x00, 0xB1, 0xA0, 0x00, 0xB0, 0x52};
  static const uint8_t zeros[4] = {0, 0, 0, 0};
  send_recv(ETHERTYPE_HPAV, frame, timeout_ms, &mac, VS_MOD_OP_CNF,
            [&](uint16_t mmtype, const Mac &, const uint8_t *d, size_t n) {
              if (mmtype != VS_MOD_OP_CNF || got || bad)
                return;
              if (n < 33 || std::memcmp(d, src_mac_.data(), 6) != 0 || std::memcmp(d + 6, mac.data(), 6) != 0 ||
                  std::memcmp(d + 12, suffix, 8) != 0) {
                bad = true;
                return;
              }
              const uint8_t *p = d + 20;
              size_t pn = n - 20;
              if (std::memcmp(p, zeros, 4) != 0 || p[8] != 1 || p[9] != op || p[10] != 0) {
                bad = true;
                return;
              }
              size_t size = le16(p + 11);
              if (size < 4 || pn < size + 9) {
                bad = true;
                return;
              }
              reply.assign(p + 13, p + 9 + size);
              got = true;
            });
  return got && !bad;
}

Tri Engine::read_1220e_led(const Mac &mac) {
  static const uint8_t module[4] = {0x02, 0x70, 0x00, 0x00};
  static const uint8_t zeros[4] = {0, 0, 0, 0};
  static const char hfid_marker[] = "AVM Powerline 1220E\0";
  Bytes image;
  image.reserve(AV1300_PIB_SIZE);
  for (uint32_t offset = 0; offset < AV1300_PIB_SIZE; offset += QCA_PIB_CHUNK) {
    uint32_t length = std::min<uint32_t>(QCA_PIB_CHUNK, AV1300_PIB_SIZE - offset);
    Bytes body(4, 0);
    body.insert(body.end(), module, module + 4);
    body.push_back(static_cast<uint8_t>(QCA_PIB_CHUNK & 0xFF));
    body.push_back(static_cast<uint8_t>((QCA_PIB_CHUNK >> 8) & 0xFF));
    for (int i = 0; i < 4; i++)
      body.push_back(static_cast<uint8_t>((offset >> (8 * i)) & 0xFF));
    Bytes reply;
    if (!exchange_1220e(mac, 0, body, 1000, reply))
      return Tri::NONE;
    if (reply.size() != 14 + length || std::memcmp(reply.data(), zeros, 4) != 0 ||
        std::memcmp(reply.data() + 4, module, 4) != 0 || le16(reply.data() + 8) != length ||
        le32(reply.data() + 10) != offset)
      return Tri::NONE;
    image.insert(image.end(), reply.begin() + 14, reply.end());
    if (offset == 0 && (image.size() < 0x3E4 + sizeof(hfid_marker) - 1 ||
                        std::memcmp(image.data() + 0x3E4, hfid_marker, sizeof(hfid_marker) - 1) != 0))
      return Tri::NONE;
  }
  if (image.size() != AV1300_PIB_SIZE)
    return Tri::NONE;
  return led_state_1220e(image.data(), image.size(), mac);
}

static const uint32_t QCA_LED_OFFSETS[10] = {0x1ED3, 0x1EFB, 0x1F03, 0x1F1B, 0x1F23,
                                             0x1F2B, 0x1F43, 0x1F4B, 0x1F53, 0x1F6B};
static const uint32_t AV1300_LED_OFFSETS[11] = {0x255F, 0x2587, 0x258F, 0x2597, 0x259F, 0x25A7,
                                                0x25AF, 0x25B7, 0x25BF, 0x25C7, 0x25CF};
static const uint32_t QCA_QOS_OFFSET = 0x0ADC;
static const uint32_t QCA_POWERSAVE_PROBE = 0x21EA;
static const struct {
  uint32_t off;
  uint8_t on;
} AV1300_POWERSAVE[5] = {{0x27D5, 0x08}, {0x27D6, 0x96}, {0x287E, 0x01}, {0x28F8, 0x01}, {0x2907, 0x02}};

std::vector<std::pair<std::string, DeviceState>> Engine::query_states(const std::vector<std::string> &macs) {
  tx_failed_ = false;
  auto is_fritz = [&](const Mac &m) {
    if (is_fritz_mac(m))
      return true;
    InfoCacheEntry *entry = find_info_cache(m);
    if (entry == nullptr)
      return false;
    std::string fw = entry->firmware_ver;
    for (auto &c : fw)
      c = static_cast<char>(std::toupper(static_cast<unsigned char>(c)));
    return fw.find("FRITZ") != std::string::npos || fw.find("AVM") != std::string::npos;
  };
  std::vector<std::pair<std::string, DeviceState>> states;
  std::vector<std::pair<std::string, Mac>> qca_macs, mx_macs;
  for (const std::string &s : macs) {
    bool dup = false;
    for (auto &e : states)
      if (e.first == s)
        dup = true;
    if (dup)
      continue;
    states.push_back({s, DeviceState()});
    Mac m;
    if (!mac_from_str(s, m))
      continue;  // callers validate first; never reached from the HTTP layer
    (mac_chipset(m) == Chip::QUALCOMM || is_1220e_mac(m) ? qca_macs : mx_macs).push_back({s, m});
  }
  auto state_of = [&](const std::string &key) -> DeviceState & {
    for (auto &e : states)
      if (e.first == key)
        return e.second;
    return states.front().second;  // unreachable
  };

  src_mac_ = t_->own_mac();

  // Qualcomm: read the real state straight from the PIB.
  if (!qca_macs.empty()) {
    t_->open(ETHERTYPE_HPAV);
    for (auto &e : qca_macs) {
      const Mac &mac = e.second;
      DeviceState &st = state_of(e.first);
      if (is_1220e_mac(mac)) {
        st.led = read_1220e_led(mac);
        continue;
      }
      uint32_t size = pib_size(mac);
      bool av1300 = size == AV1300_PIB_SIZE;

      std::vector<std::pair<uint32_t, uint8_t>> samples;
      if (av1300) {
        for (uint32_t o : AV1300_LED_OFFSETS)
          samples.push_back({o, 0});
        for (auto &p : AV1300_POWERSAVE)
          samples.push_back({p.off, 0});
      } else {
        for (uint32_t o : QCA_LED_OFFSETS)
          samples.push_back({o, 0});
        samples.push_back({QCA_POWERSAVE_PROBE, 0});
        if (size == AVM_PIB_SIZE && is_fritz(mac)) {
          samples.push_back({0x1F0B, 0});
          samples.push_back({0x1F13, 0});
        }
      }
      samples.push_back({QCA_QOS_OFFSET, 0});
      samples.push_back({QCA_QOS_OFFSET + 1, 0});
      if (!read_pib_samples(mac, size, samples))
        continue;
      auto at = [&](uint32_t off) -> uint8_t {
        for (auto &s : samples)
          if (s.first == off)
            return s.second;
        return 0;
      };

      if (av1300) {
        // led_state_av1300: all 0x00 = on, all 0x01 = off, else unknown
        bool all0 = true, all1 = true;
        for (uint32_t o : AV1300_LED_OFFSETS) {
          if (at(o) != 0x00)
            all0 = false;
          if (at(o) != 0x01)
            all1 = false;
        }
        st.led = all0 ? Tri::TRUE_ : (all1 ? Tri::FALSE_ : Tri::NONE);
      } else if (size == AVM_PIB_SIZE && is_fritz(mac)) {
        static const uint32_t FRITZ_LED_OFFSETS[7] = {0x1ED3, 0x1EFB, 0x1F03, 0x1F0B,
                                                      0x1F13, 0x1F1B, 0x1F23};
        bool plausible = true;
        for (uint32_t o : FRITZ_LED_OFFSETS)
          if (at(o) != 0x00 && at(o) != 0x01)
            plausible = false;
        if (plausible)
          st.led = at(FRITZ_LED_OFFSETS[0]) == 0x00 ? Tri::TRUE_ : Tri::FALSE_;
      } else {
        bool plausible = true;
        for (uint32_t o : QCA_LED_OFFSETS)
          if (at(o) != 0x00 && at(o) != 0x01)
            plausible = false;
        if (plausible)
          st.led = at(QCA_LED_OFFSETS[0]) == 0x00 ? Tri::TRUE_ : Tri::FALSE_;
      }

      unsigned qv = at(QCA_QOS_OFFSET) | (at(QCA_QOS_OFFSET + 1) << 8);
      if (qv == 0x0000)
        st.qos = "internet";
      else if (qv == 0xFA41)
        st.qos = "gaming";
      else if (qv == 0xFA42)
        st.qos = "audio_video";
      else if (qv == 0xFA43)
        st.qos = "voip";

      if (av1300) {
        // power_saving_state_av1300: all "on" values = on, all zero = off
        bool all_on = true, all_off = true;
        for (auto &p : AV1300_POWERSAVE) {
          if (at(p.off) != p.on)
            all_on = false;
          if (at(p.off) != 0x00)
            all_off = false;
        }
        st.power_saving = all_on ? Tri::TRUE_ : (all_off ? Tri::FALSE_ : Tri::NONE);
      } else if (size == AVM_PIB_SIZE && is_fritz(mac)) {
        st.power_saving = Tri::NONE;
      } else {
        st.power_saving = at(QCA_POWERSAVE_PROBE) == 0x01 ? Tri::TRUE_ : Tri::FALSE_;
      }
    }
    t_->close();
  }

  // Broadcom (and not yet identified): MEDIAXTREAM Get Parameter.
  if (!mx_macs.empty()) {
    t_->open(ETHERTYPE_MEDIAXTREAM);
    for (auto &e : mx_macs) {
      const Mac &mac = e.second;
      DeviceState &st = state_of(e.first);
      Bytes v;
      if (get_param_value(mac, PARAM_LED_OPTIONS, v) && v.size() >= 4)
        st.led = (v[3] & 0x10) ? Tri::TRUE_ : Tri::FALSE_;
      v.clear();
      if (get_param_value(mac, PARAM_POWER_STANDBY, v) && v.size() >= 2)
        st.power_saving = (le16(v.data()) & 0x8000) ? Tri::TRUE_ : Tri::FALSE_;
      v.clear();
      static const size_t cap_offsets[8] = {2, 27, 52, 77, 102, 127, 152, 177};
      static const struct {
        const char *mode;
        uint8_t caps[8];
      } cap_map[4] = {
          {"internet", {0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18}},
          {"audio_video", {0x58, 0x18, 0x18, 0x38, 0x58, 0x58, 0x78, 0x78}},
          {"gaming", {0x38, 0x18, 0x18, 0x38, 0x58, 0x58, 0x78, 0x78}},
          {"voip", {0x78, 0x18, 0x18, 0x38, 0x58, 0x58, 0x78, 0x78}},
      };
      if (get_param_value(mac, PARAM_QOS_PRIORITY_MAP, v) && v.size() > cap_offsets[7]) {
        for (auto &m : cap_map) {
          bool eq = true;
          for (int i = 0; i < 8; i++)
            if (v[cap_offsets[i]] != m.caps[i])
              eq = false;
          if (eq) {
            st.qos = m.mode;
            break;
          }
        }
      }
    }
    t_->close();
  }
  return states;
}

// ---------------------------------------------------------------------------
//  JSON
// ---------------------------------------------------------------------------

static void json_str(std::string &o, const std::string &s) {
  // json.dumps(ensure_ascii=True)
  o.push_back('"');
  for (unsigned char c : s) {
    switch (c) {
      case '"':
        o += "\\\"";
        break;
      case '\\':
        o += "\\\\";
        break;
      case '\n':
        o += "\\n";
        break;
      case '\r':
        o += "\\r";
        break;
      case '\t':
        o += "\\t";
        break;
      case '\b':
        o += "\\b";
        break;
      case '\f':
        o += "\\f";
        break;
      default:
        if (c < 0x20 || c > 0x7F) {
          char buf[8];
          std::snprintf(buf, sizeof(buf), "\\u%04x", c);
          o += buf;
        } else {
          o.push_back(static_cast<char>(c));
        }
    }
  }
  o.push_back('"');
}

static void json_bool(std::string &o, bool b) { o += b ? "true" : "false"; }

std::string Engine::info_json(const std::string &interface) {
  std::string o = "{\"probe\": \"powerline\", \"version\": \"1\", \"interface\": ";
  json_str(o, interface);
  o += "}";
  return o;
}

std::string Engine::discover_json(const std::vector<Device> &devices, const std::vector<Link> &links) {
  std::string o = "{\"devices\": [";
  bool first = true;
  for (const Device &d : devices) {
    if (!first)
      o += ", ";
    first = false;
    std::string mac = mac_to_str(d.mac);
    o += "{\"mac\": ";
    json_str(o, mac);
    o += ", \"plcmac\": ";
    json_str(o, mac);
    o += ", \"model\": ";
    json_str(o, d.model);
    o += ", \"firmware_ver\": ";
    json_str(o, d.firmware_ver);
    o += ", \"tx_rate\": " + std::to_string(d.tx_rate);
    o += ", \"rx_rate\": " + std::to_string(d.rx_rate);
    // membership.py decides by these markers which adapters are ours, so the
    // probe has to report them just like the Python discovery does.
    if (d.local_responder)
      o += ", \"_local_responder\": true";
    if (d.broadcom_discovered)
      o += ", \"_broadcom_discovered\": true";
    o += ", \"same_network\": ";
    if (d.same_network == Device::SameNet::UNKNOWN)
      o += "null";
    else
      json_bool(o, d.same_network == Device::SameNet::TRUE_);
    if (d.has_tei)
      o += ", \"tei\": " + std::to_string(d.tei);
    if (d.has_interface) {
      o += ", \"_interface\": ";
      json_str(o, d.interface);
    }
    if (d.has_cco) {
      o += ", \"cco_mac\": ";
      json_str(o, mac_to_str(d.cco_mac));
    }
    o += ", \"chipset\": ";
    json_str(o, chip_name(d.chipset));
    o += ", \"capabilities\": {\"supports_standard_discovery\": true, \"supports_vendor_mx\": ";
    json_bool(o, d.cap_vendor_mx);
    o += ", \"supports_vendor_qca\": ";
    json_bool(o, d.cap_vendor_qca);
    o += ", \"supports_rate_polling\": ";
    json_bool(o, d.cap_rate_polling);
    o += ", \"supports_led_control\": false}}";
  }
  o += "], \"plc_links\": [";
  first = true;
  for (const Link &l : links) {
    if (!first)
      o += ", ";
    first = false;
    o += "[";
    json_str(o, mac_to_str(l.src));
    o += ", ";
    json_str(o, mac_to_str(l.dst));
    o += ", {\"tx_rate\": " + std::to_string(l.tx_rate) + ", \"rx_rate\": " + std::to_string(l.rx_rate) + "}]";
  }
  o += "]}";
  return o;
}

std::string Engine::states_json(const std::vector<std::pair<std::string, DeviceState>> &states) {
  std::string o = "{";
  bool first = true;
  for (auto &e : states) {
    if (!first)
      o += ", ";
    first = false;
    json_str(o, e.first);
    o += ": {\"led\": ";
    o += e.second.led == Tri::NONE ? "null" : (e.second.led == Tri::TRUE_ ? "true" : "false");
    o += ", \"qos\": ";
    if (e.second.qos == nullptr)
      o += "null";
    else
      json_str(o, e.second.qos);
    o += ", \"power_saving\": ";
    o += e.second.power_saving == Tri::NONE ? "null" : (e.second.power_saving == Tri::TRUE_ ? "true" : "false");
    o += "}";
  }
  o += "}";
  return o;
}

}  // namespace hp
}  // namespace powerline_probe
}  // namespace esphome
