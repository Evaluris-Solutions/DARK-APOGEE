"""
CCSDS Space Packet Protocol — CCSDS 133.0-B-2
Real protocol used by ISS, NOAA, NASA, ESA missions.

Reused from ORBITAL-EXPLOIT (shared/ccsds.py), with one extension for DARK APOGEE:
the telemetry builders take an optional ``apid_base`` so each satellite in the fleet
(alpha / bravo / charlie) emits a distinct APID range. The dashboard uses the top byte
of the APID to tell the three spacecraft apart on a shared/relayed downlink. With the
default ``apid_base`` the byte layout is byte-for-byte identical to ORBITAL-EXPLOIT.

Packet structure:
  [Primary Header 6B][Secondary Header 8B][Data][CRC-16 2B]
"""
import struct
import time

# ── Packet Types ──────────────────────────────────────────────────
TM = 0   # Telemetry  (satellite → ground)
TC = 1   # Telecommand (ground → satellite)

# ── APIDs (Application Process IDs) ──────────────────────────────
# Default (single-satellite / ORBITAL-EXPLOIT compatible) stream offsets.
APID_HK  = 0x001   # Housekeeping telemetry   (= apid_base + OFF_HK)
APID_POS = 0x002   # Position / orbital state (= apid_base + OFF_POS)
APID_ATT = 0x003   # Attitude (roll/pitch/yaw)(= apid_base + OFF_ATT)
APID_CMD = 0x064   # Telecommand (decimal 100)

# Per-stream offsets added on top of a satellite's apid_base.
OFF_HK  = 0x01
OFF_POS = 0x02
OFF_ATT = 0x03

# DARK APOGEE fleet apid bases (see docker-compose env SAT_APID_BASE).
APID_BASE_ALPHA   = 0x100   # HK=0x101 POS=0x102 ATT=0x103
APID_BASE_BRAVO   = 0x200   # HK=0x201 POS=0x202 ATT=0x203
APID_BASE_CHARLIE = 0x300   # HK=0x301 POS=0x302 ATT=0x303


def sat_from_apid(apid: int):
    """Map a received APID back to ('alpha'|'bravo'|'charlie', 'HK'|'POS'|'ATT')."""
    base = apid & 0xF00
    off  = apid & 0x0FF
    sat = {0x100: "alpha", 0x200: "bravo", 0x300: "charlie"}.get(base)
    typ = {OFF_HK: "HK", OFF_POS: "POS", OFF_ATT: "ATT"}.get(off)
    return sat, typ


# ── Telecommand Function Codes ────────────────────────────────────
TC_SWITCH_POWER      = 0x01   # args: rail(1B) state(1B)
TC_SET_MODE          = 0x02   # args: mode(1B)
TC_RESET             = 0x03   # args: none
TC_MEMORY_DUMP       = 0x04   # args: address(4B) length(2B)  ← leaks key passphrase
TC_DISABLE_SAFE_MODE = 0x05   # args: none

# ── Satellite Modes ───────────────────────────────────────────────
MODE_NOMINAL   = 0
MODE_SAFE      = 1
MODE_EMERGENCY = 2
MODE_NAMES = {0: "NOMINAL", 1: "SAFE", 2: "EMERGENCY"}


# ══════════════════════════════════════════════════════════════════
#  CRC-16/CCITT-FALSE  (poly=0x1021, init=0xFFFF)
#  Used for error detection — NOT authentication
# ══════════════════════════════════════════════════════════════════
def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


# ══════════════════════════════════════════════════════════════════
#  Primary Header  (6 bytes)
# ══════════════════════════════════════════════════════════════════
def build_primary_header(apid: int, pkt_type: int, seq_count: int, data_len: int) -> bytes:
    """
    data_len = bytes AFTER primary header (sec_hdr + payload + crc)
    """
    w0 = (0b000 << 13) | (pkt_type << 12) | (0b1 << 11) | (apid & 0x7FF)
    w1 = (0b11  << 14) | (seq_count & 0x3FFF)
    w2 = data_len - 1   # CCSDS: length field = octets after primary hdr - 1
    return struct.pack(">HHH", w0, w1, w2)


def parse_primary_header(data: bytes) -> dict:
    if len(data) < 6:
        raise ValueError(f"Packet too short ({len(data)}B) for CCSDS primary header")
    w0, w1, w2 = struct.unpack(">HHH", data[:6])
    return {
        "version"   : (w0 >> 13) & 0x7,
        "type"      : (w0 >> 12) & 0x1,    # 0=TM, 1=TC
        "sec_hdr"   : (w0 >> 11) & 0x1,
        "apid"      : w0 & 0x7FF,
        "seq_flags" : (w1 >> 14) & 0x3,
        "seq_count" : w1 & 0x3FFF,
        "data_len"  : w2 + 1,              # octets after primary header
    }


# ══════════════════════════════════════════════════════════════════
#  Telemetry Builders
# ══════════════════════════════════════════════════════════════════
def _wrap(apid, seq, body):
    hdr = build_primary_header(apid, TM, seq, len(body) + 2)
    return hdr + body + struct.pack(">H", crc16(hdr + body))


def build_tm_hk(seq: int, sub: dict, apid_base: int = 0) -> bytes:
    ts      = int(time.time() * 1000) & 0xFFFFFFFFFFFFFFFF
    sec_hdr = struct.pack(">Q", ts)
    rails        = sub.get("power_rails", [True, True, True])
    rail_bitmask = sum((1 << i) for i, r in enumerate(rails) if r)
    solar_raw    = min(65535, int(sub.get("solar_power", 0.0) * 10))  # 0.1 W units
    payload = struct.pack(">BBHhHHBBBH",
        sub["mode"],
        min(255, max(0, int(sub["battery_soc"]))),
        int(sub["battery_voltage"] * 1000),   # mV
        int(sub["temperature"] * 10),          # 0.1°C, signed
        int(sub["bus_voltage"]  * 1000),       # mV
        int(sub["bus_current"]  * 1000),       # mA
        1 if sub["in_sunlight"] else 0,
        sub.get("flags", 0),
        rail_bitmask,                           # bits 0-2: rail 0/1/2 live
        solar_raw,                              # solar power in 0.1 W units
    )
    return _wrap((apid_base + OFF_HK) if apid_base else APID_HK, seq, sec_hdr + payload)


def build_tm_pos(seq: int, lat, lon, alt, vx, vy, vz, apid_base: int = 0) -> bytes:
    ts      = int(time.time() * 1000) & 0xFFFFFFFFFFFFFFFF
    sec_hdr = struct.pack(">Q", ts)
    payload = struct.pack(">ffffff", lat, lon, alt, vx, vy, vz)
    return _wrap((apid_base + OFF_POS) if apid_base else APID_POS, seq, sec_hdr + payload)


def build_tm_att(seq: int, roll, pitch, yaw, apid_base: int = 0) -> bytes:
    ts      = int(time.time() * 1000) & 0xFFFFFFFFFFFFFFFF
    sec_hdr = struct.pack(">Q", ts)
    payload = struct.pack(">fff", roll, pitch, yaw)
    return _wrap((apid_base + OFF_ATT) if apid_base else APID_ATT, seq, sec_hdr + payload)


# ══════════════════════════════════════════════════════════════════
#  Telemetry Parsers  (APID-range aware: work for any apid_base)
# ══════════════════════════════════════════════════════════════════
def parse_tm_hk(data: bytes) -> dict:
    hdr = parse_primary_header(data)
    ts  = struct.unpack(">Q", data[6:14])[0]
    mode, bat_soc, bat_v, temp, bus_v, bus_i, solar, flags, rail_mask, solar_raw = \
        struct.unpack(">BBHhHHBBBH", data[14:29])
    return {
        "apid": hdr["apid"], "seq": hdr["seq_count"],
        "ts_ms": ts,
        "mode": mode, "mode_name": MODE_NAMES.get(mode, "UNKNOWN"),
        "battery_soc": bat_soc,
        "battery_voltage": bat_v / 1000.0,
        "temperature": temp / 10.0,
        "bus_voltage": bus_v / 1000.0,
        "bus_current": bus_i / 1000.0,
        "in_sunlight": bool(solar),
        "flags": flags,
        "power_rails": [bool(rail_mask & (1 << i)) for i in range(3)],
        "solar_power": round(solar_raw / 10.0, 1),
    }


def parse_tm_pos(data: bytes) -> dict:
    hdr = parse_primary_header(data)
    ts  = struct.unpack(">Q", data[6:14])[0]
    lat, lon, alt, vx, vy, vz = struct.unpack(">ffffff", data[14:38])
    return {
        "apid": hdr["apid"], "seq": hdr["seq_count"],
        "ts_ms": ts,
        "lat": round(lat, 4), "lon": round(lon, 4), "alt": round(alt, 2),
        "vel_x": vx, "vel_y": vy, "vel_z": vz,
        "speed": round((vx**2 + vy**2 + vz**2)**0.5, 3),
    }


def parse_tm_att(data: bytes) -> dict:
    hdr = parse_primary_header(data)
    ts  = struct.unpack(">Q", data[6:14])[0]
    roll, pitch, yaw = struct.unpack(">fff", data[14:26])
    return {
        "apid": hdr["apid"], "seq": hdr["seq_count"],
        "ts_ms": ts,
        "roll": round(roll, 2), "pitch": round(pitch, 2), "yaw": round(yaw, 2),
    }


def apid_stream(apid: int) -> str:
    """Return 'HK' | 'POS' | 'ATT' | 'CMD' | '?' for any apid_base."""
    off = apid & 0x0FF
    if off == OFF_HK:  return "HK"
    if off == OFF_POS: return "POS"
    if off == OFF_ATT: return "ATT"
    if off == APID_CMD: return "CMD"
    return "?"


# ══════════════════════════════════════════════════════════════════
#  Telecommand Builder / Parser
# ══════════════════════════════════════════════════════════════════
def build_tc_packet(seq: int, fn_code: int, args: bytes = b"") -> bytes:
    ts      = int(time.time() * 1000) & 0xFFFFFFFFFFFFFFFF
    sec_hdr = struct.pack(">Q", ts)
    payload = bytes([fn_code]) + args
    body    = sec_hdr + payload
    hdr     = build_primary_header(APID_CMD, TC, seq, len(body) + 2)
    return hdr + body + struct.pack(">H", crc16(hdr + body))


def parse_tc_packet(data: bytes) -> dict:
    hdr       = parse_primary_header(data)
    ts        = struct.unpack(">Q", data[6:14])[0]
    fn_code   = data[14]
    args      = data[15:-2]
    recv_crc  = struct.unpack(">H", data[-2:])[0]
    calc_crc  = crc16(data[:-2])
    return {
        "header": hdr,
        "ts_ms": ts,
        "fn_code": fn_code,
        "args": args,
        "crc_ok": recv_crc == calc_crc,
        "raw": data.hex(),
    }


def verify_packet(data: bytes) -> bool:
    if len(data) < 8:
        return False
    recv = struct.unpack(">H", data[-2:])[0]
    return recv == crc16(data[:-2])


def annotate_packet(data: bytes) -> list:
    """Return list of {bytes, label, color} for UI hex display."""
    out = []
    if len(data) < 6:
        return [{"hex": data.hex(), "label": "raw", "color": "gray"}]
    out.append({"hex": data[0:6].hex(" "),  "label": "Primary Header", "color": "cyan"})
    if len(data) >= 14:
        out.append({"hex": data[6:14].hex(" "), "label": "Timestamp",     "color": "yellow"})
    if len(data) >= 15:
        out.append({"hex": data[14:15].hex(" "), "label": "Fn Code",      "color": "orange"})
    if len(data) > 17:
        out.append({"hex": data[15:-2].hex(" "), "label": "Arguments",    "color": "white"})
    if len(data) >= 2:
        out.append({"hex": data[-2:].hex(" "),   "label": "CRC-16",       "color": "green"})
    return out
