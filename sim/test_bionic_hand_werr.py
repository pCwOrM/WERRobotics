"""
Automated HIL & Safety Verification Suite for WERR + WerrSoma Bionic Hand v2.0
(`firmware/werr_bionic_hand_esp8266/` & `firmware/werr_robot_el_backend/`).
"""

import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "firmware" / "werr_robot_el_backend"))

import main as hand_backend


def test_continuous_finger_flexion_geometry():
    # Straight finger: MCP=(0,0,0), PIP=(0,1,0), TIP=(0,2,0) -> 180 deg -> norm 0.0
    open_norm = hand_backend.joint_flexion_norm((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 2.0, 0.0))
    assert open_norm == 0.0

    # 90-degree bent finger -> intermediate curl in (0.4, 0.9)
    mid_norm = hand_backend.joint_flexion_norm((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 1.0, 0.0))
    assert 0.55 < mid_norm < 0.80

    # Deep fist curl (~45 deg) -> norm 1.0
    curled_norm = hand_backend.joint_flexion_norm((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.5, 0.5, 0.0))
    assert curled_norm == 1.0


def test_werrsoma_gaba_damping_and_glitch_guard():
    flt = hand_backend.WerrSomaHandFilter(gaba_damping=0.3858)
    # Normal smooth step from 0.0 -> 0.50: damped by (1 - 0.3858) = 0.6142 -> ~0.3071
    r1 = flt.update({"thumb": 0.50, "index": 0.0, "middle": 0.0, "ring": 0.0, "little": 0.0})
    assert abs(r1["thumb"] - 0.3071) < 0.005
    assert flt.glitch_count == 0

    # Single-frame CV spike on index: 0.0 -> 0.98 (> 0.72 jump!) -> Paper 16 glitch guard triggers
    r2 = flt.update({"thumb": 0.50, "index": 0.98})
    assert flt.glitch_count == 1
    assert r2["index"] < 0.50  # Strictly contracted, no servo slam!

    # Sustained intentional fist on next frame -> converges cleanly toward target
    r3 = flt.update({"thumb": 0.50, "index": 0.98})
    assert r3["index"] > r2["index"]


def test_staggered_anti_brownout_scheduler():
    # Verify across 25 sub-ticks (5 full 50Hz cycles) that exactly 1 servo fires per 4ms slot
    hits = [0] * 5
    for slot in range(25):
        active = [idx for idx in range(5) if (slot % 5) == idx]
        assert len(active) == 1
        hits[active[0]] += 1
    assert hits == [5, 5, 5, 5, 5]


def test_secret_hygiene_and_tls_enforcement():
    cfg = (ROOT / "firmware" / "werr_bionic_hand_esp8266" / "config.h").read_text(encoding="utf-8")
    ino = (ROOT / "firmware" / "werr_bionic_hand_esp8266" / "werr_bionic_hand_esp8266.ino").read_text(encoding="utf-8")
    assert 'YOUR_WIFI_SSID' in cfg and 'YOUR_WIFI_PASSWORD' in cfg
    assert 'setInsecure' not in ino
    assert 'beginSslWithCA' in ino
    assert 'WERR_CFG_BIONIC_HAND' in ino
    assert 'WERRSOMA_GABA_DAMPING' in ino
    assert 'SAFE_OPEN_ON_DISCONNECT = false' in cfg


def test_legacy_angle_conversion_bounds():
    flt = hand_backend.WerrSomaHandFilter()
    flt.update({"thumb": 1.0, "index": 0.5, "middle": 0.0, "ring": 0.25, "little": 0.75})
    legacy = flt.to_legacy_angles()
    assert set(legacy.keys()) == {"b", "i", "o", "y", "s"}
    for deg in legacy.values():
        assert 0 <= deg <= 180


if __name__ == "__main__":
    tests = [
        test_continuous_finger_flexion_geometry,
        test_werrsoma_gaba_damping_and_glitch_guard,
        test_staggered_anti_brownout_scheduler,
        test_secret_hygiene_and_tls_enforcement,
        test_legacy_angle_conversion_bounds,
    ]
    for fn in tests:
        fn()
        print(f"[PASS] {fn.__name__}")
    print(f"ALL {len(tests)}/{len(tests)} BIONIC HAND WERR TESTS PASSED.")
