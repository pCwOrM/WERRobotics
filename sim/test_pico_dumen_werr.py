"""
Automated verification suite for WERR Pico Dumen Hub v2.0.
Tests:
  1. EDNS0-compliant Captive Portal DNS builder (IPv4 A + EDNS0 OPT + IPv6 AAAA)
  2. RFC-6455 WebSocket handshake & framing (short & extended payload)
  3. Wireless UDP throttle packet parser (clamping & reverse switch)
  4. WERR Constant-Storage (O(1) / 24-Byte) polynomial escape kernel
  5. Cadence supercritical pitchfork bifurcation symmetric deadlock breaking
  6. Paper 16 GPS/AIS spoofing isolation filter (clean vs spoofed)
  7. Stillness-gated helm kinematics filter (no spin-tail erosion, zero drift)
"""

import base64
import hashlib
import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'firmware' / 'werr_pico_dumen_hub'
sys.path.insert(0, str(ROOT))

# Mock MicroPython modules so main.py pure helpers can be imported under CPython
for mod_name in ("network", "uasyncio", "machine"):
    if mod_name not in sys.modules:
        m = types.ModuleType(mod_name)
        if mod_name == "machine":
            class _Dummy:
                def __init__(self, *a, **kw): pass
            m.I2C = _Dummy
            m.SoftI2C = _Dummy
            m.Pin = _Dummy
        sys.modules[mod_name] = m

import struct as _struct
import json as _json
sys.modules.setdefault("ustruct", _struct)
sys.modules.setdefault("ujson", _json)
sys.modules.setdefault("uhashlib", hashlib)
_ub = types.ModuleType("ubinascii")
_ub.b2a_base64 = base64.b64encode
sys.modules.setdefault("ubinascii", _ub)

import main as hub_main
import werr_maritime_reflex as wmr


def _make_dns_query(domain: str, qtype: int, with_edns0: bool = False) -> bytes:
    tid = b"\x12\x34"
    arcount = b"\x00\x01" if with_edns0 else b"\x00\x00"
    header = tid + b"\x01\x00\x00\x01\x00\x00\x00\x00" + arcount
    qname = b"".join(bytes([len(p)]) + p.encode() for p in domain.split(".")) + b"\x00"
    question = qname + qtype.to_bytes(2, "big") + b"\x00\x01"
    edns = b"\x00\x00\x29\x04\xd0\x00\x00\x00\x00\x00\x00" if with_edns0 else b""
    return header + question + edns


def test_dns_ipv4_standard_and_edns0():
    # Modern iOS/Android Captive Portal probe WITH trailing EDNS0 OPT record!
    q_edns = _make_dns_query("captive.apple.com", 1, with_edns0=True)
    resp = hub_main.build_dns_response(q_edns)
    assert resp is not None
    assert resp[:2] == b"\x12\x34"
    assert resp[6:8] == b"\x00\x01"  # ANCOUNT == 1
    assert resp[-4:] == bytes([192, 168, 4, 1])

    # IPv6 AAAA query WITH EDNS0 -> must return NOERROR with ANCOUNT == 0
    q_aaaa = _make_dns_query("connectivitycheck.gstatic.com", 28, with_edns0=True)
    resp_aaaa = hub_main.build_dns_response(q_aaaa)
    assert resp_aaaa is not None
    assert resp_aaaa[6:8] == b"\x00\x00"


def test_websocket_rfc6455():
    # RFC 6455 Section 1.3 canonical test vector
    req = (
        b"GET / HTTP/1.1\r\n"
        b"Upgrade: websocket\r\n"
        b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n"
    )
    hs = hub_main.ws_handshake(req)
    assert hs is not None
    assert "Sec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=" in hs

    f_short = hub_main.ws_frame("hello")
    assert f_short[:2] == bytes([0x81, 5])
    f_long = hub_main.ws_frame("a" * 200)
    assert f_long[:4] == bytes([0x81, 126, 0, 200])


def test_throttle_parser():
    assert hub_main.parse_throttle_packet(b'{"throttle": 75.5, "rev": false}') == (75.5, False)
    assert hub_main.parse_throttle_packet(b'{"throttle": 150, "rev": true}') == (100.0, True)
    assert hub_main.parse_throttle_packet(b'{"throttle": -20}') == (0.0, False)
    assert hub_main.parse_throttle_packet(b"not-json") is None


def test_werr_boundary_and_cadence_deadlock():
    q_acc, q_weights, esc = wmr.evaluate_boundary_patch(
        wmr.SEED_MARITIME_SAFETY, state_x=0.3, state_y=-0.2, res=6, max_iter=18
    )
    assert len(q_acc) == 4 and len(q_weights) == 4
    assert 0.0 <= esc <= 1.0

    # Perfectly symmetric head-on reef hazard must break tie cleanly
    tier, steer = wmr.cadence_evasion_steer(0.5, 0.5, 0.7, q_weights)
    assert tier in (1, 2)
    assert abs(steer) >= 18.0

    # Emergency reef dead ahead -> Tier 3
    tier_em, steer_em = wmr.cadence_evasion_steer(0.8, 0.8, 0.92, q_weights)
    assert tier_em == 3 and abs(steer_em) == 72.0


def test_paper16_spoofing_guard():
    # Clean physical turn: gyro = +5.0 deg, gps = +5.4 deg
    alert, res, trust = wmr.maritime_spoofing_guard(5.0, 5.4)
    assert not alert and res < 1.0 and trust > 0.99

    # Injected +44 deg GPS heading spoof while physical gyro = +1.0 deg
    alert2, res2, trust2 = wmr.maritime_spoofing_guard(1.0, 45.0)
    assert alert2 and res2 == 44.0 and trust2 < 0.05


def test_stillness_gated_kinematics_filter():
    flt = wmr.HelmKinematicsFilter(deadband_dps=2.2, still_ms_gate=500)
    flt.reset_calibration(1.0)
    # Rapid hand spin (600 dps — would have clipped at ±250 dps in v1.0!)
    ang, spd = flt.update(601.0, 0.05)
    assert abs(spd - 600.0) < 1e-6 and abs(ang - 30.0) < 1e-6
    # Brief pause (< 500 ms) must NOT erode offset
    flt.update(2.5, 0.1)
    assert flt.offset == 1.0
    # Sustained stillness (>= 500 ms) adapts thermal offset smoothly
    for _ in range(10):
        flt.update(2.0, 0.1)
    assert flt.offset > 1.0


if __name__ == "__main__":
    tests = [
        test_dns_ipv4_standard_and_edns0,
        test_websocket_rfc6455,
        test_throttle_parser,
        test_werr_boundary_and_cadence_deadlock,
        test_paper16_spoofing_guard,
        test_stillness_gated_kinematics_filter,
    ]
    for fn in tests:
        fn()
        print(f"[PASS] {fn.__name__}")
    print(f"ALL {len(tests)}/{len(tests)} TESTS PASSED.")

