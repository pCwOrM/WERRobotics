"""
WERRobotics End-to-End Functional, UX & Developer Experience (DX) Test Suite
=============================================================================
Covers BOTH:
  - `firmware/werr_bionic_hand_esp8266/` + `firmware/werr_robot_el_backend/`
  - `firmware/werr_pico_dumen_hub/` (main.py, index.html, throttle_node.py, bridges/)

Run:
    python sim/test_e2e_ux_dx_suite.py
"""

import ast
import asyncio
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import types
import struct
import hashlib
import base64

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BIONIC_FW_DIR = os.path.join(REPO_ROOT, "firmware", "werr_bionic_hand_esp8266")
BIONIC_BE_DIR = os.path.join(REPO_ROOT, "firmware", "werr_robot_el_backend")
PICO_DIR = os.path.join(REPO_ROOT, "firmware", "werr_pico_dumen_hub")


def _mask_ws_frame(opcode: int, payload: bytes, mask_key: bytes = b"\x12\x34\x56\x78") -> bytes:
    """Builds a real RFC-6455 masked client-to-server WebSocket frame."""
    plen = len(payload)
    if plen <= 125:
        hdr = bytes([0x80 | opcode, 0x80 | plen])
    else:
        hdr = bytes([0x80 | opcode, 0x80 | 126, (plen >> 8) & 0xFF, plen & 0xFF])
    masked = bytes(payload[i] ^ mask_key[i & 3] for i in range(plen))
    return hdr + mask_key + masked


class _FakeAsyncReader:
    def __init__(self, data: bytes):
        self._buf = bytearray(data)

    async def read(self, n: int) -> bytes:
        chunk = bytes(self._buf[:n])
        del self._buf[:n]
        return chunk


def _load_pico_main_module():
    """Imports MicroPython pico-dumen-hub/main.py safely in CPython using stubs."""
    # Install lightweight MicroPython module shims only for import
    sys.modules["ustruct"] = struct
    sys.modules["ujson"] = json
    sys.modules["uasyncio"] = asyncio
    sys.modules["uhashlib"] = hashlib
    ubinascii = types.ModuleType("ubinascii")
    ubinascii.b2a_base64 = lambda b: base64.b64encode(b) + b"\n"
    sys.modules["ubinascii"] = ubinascii
    sys.modules["network"] = types.ModuleType("network")
    machine = types.ModuleType("machine")
    machine.I2C = lambda *a, **kw: None
    machine.SoftI2C = lambda *a, **kw: None
    machine.Pin = lambda *a, **kw: None
    sys.modules["machine"] = machine

    if PICO_DIR not in sys.path:
        sys.path.insert(0, PICO_DIR)
    import importlib
    if "main" in sys.modules:
        del sys.modules["main"]
    return importlib.import_module("main")


def _load_bionic_backend_module():
    if BIONIC_BE_DIR not in sys.path:
        sys.path.insert(0, BIONIC_BE_DIR)
    import importlib
    for name in list(sys.modules):
        if name == "main":
            del sys.modules[name]
    mod = importlib.import_module("main")
    # Reset mutable globals cleanly between test runs
    mod.robot_clients.clear()
    mod.web_clients.clear()
    mod.seq_counter = 0
    mod.hand_filter = mod.WerrSomaHandFilter()
    return mod


def _check_js_with_node(js_code: str, label: str):
    p = os.path.join(tempfile.gettempdir(), f"werr_js_check_{label}.js")
    try:
        with open(p, "w", encoding="utf-8") as f:
            f.write(js_code)
        res = subprocess.run(["node", "--check", p], capture_output=True, text=True)
        assert res.returncode == 0, f"JS syntax error in {label}: {res.stderr}"
    finally:
        if os.path.exists(p):
            os.remove(p)


# ============================================================================
# PART A: BIONIC HAND FUNCTIONAL, PROTOCOL, UX & DX TESTS
# ============================================================================

def test_bionic_backend_http_ux_and_health():
    from starlette.testclient import TestClient

    be = _load_bionic_backend_module()
    client = TestClient(be.app)

    r_root = client.get("/")
    assert r_root.status_code == 200, f"GET / returned {r_root.status_code}"
    html = r_root.text
    assert "WERR + WerrSoma Biyonik El Yerel Test Konsolu" in html
    assert "Paper 16 Glitch Testi" in html
    assert "REKREATIF_HAND_V1" in html
    # Zero external CDN dependencies in offline bench UI
    assert "https://" not in html and "http://" not in html

    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)
    assert len(scripts) == 1
    _check_js_with_node(scripts[0], "bionic_bench_ui")

    r_health = client.get("/health")
    assert r_health.status_code == 200
    h = r_health.json()
    assert h["ok"] is True
    assert h["protocol"] == "REKREATIF_HAND_V1"
    assert set(h["fingers"].keys()) == {"thumb", "index", "middle", "ring", "little"}
    print("[PASS] test_bionic_backend_http_ux_and_health")


def test_bionic_backend_nan_inf_and_malformed_resilience():
    from starlette.testclient import TestClient

    be = _load_bionic_backend_module()
    filt = be.WerrSomaHandFilter()

    # Feed adversarial inputs: NaN, +Inf, -Inf, string, None, out-of-range
    out = filt.update({
        "thumb": float("nan"),
        "index": float("inf"),
        "middle": float("-inf"),
        "ring": "invalid_str",
        "little": 5.0,
    })
    assert "thumb" not in out and "index" not in out and "middle" not in out and "ring" not in out
    assert math.isfinite(filt.state["thumb"]) and filt.state["thumb"] == 0.0
    assert math.isfinite(filt.state["index"]) and filt.state["index"] == 0.0
    assert 0.0 < filt.state["little"] <= 1.0

    # WebSocket malformed message resilience (must return error, NOT drop socket!)
    client = TestClient(be.app)
    with client.websocket_connect("/ws/hand") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"

        ws.send_text("{broken json")
        e1 = ws.receive_json()
        assert e1["type"] == "error" and e1["message"] == "invalid_json"

        ws.send_text("[1, 2, 3]")
        e2 = ws.receive_json()
        assert e2["type"] == "error" and e2["message"] == "expected_json_object"

        ws.send_json({"type": "register", "role": "web", "marker": "WRONG_MARKER"})
        e3 = ws.receive_json()
        assert e3["type"] == "error" and e3["message"] == "invalid_marker"

        # Socket must still be alive and accept a valid register right after errors!
        ws.send_json({"type": "register", "role": "web", "marker": "REKREATIF_HAND_V1"})
        ok = ws.receive_json()
        assert ok["type"] == "registered"
    print("[PASS] test_bionic_backend_nan_inf_and_malformed_resilience")


def test_bionic_backend_e2e_multi_client_and_status_broadcast():
    from starlette.testclient import TestClient

    be = _load_bionic_backend_module()
    client = TestClient(be.app)

    with client.websocket_connect("/ws/hand") as ws_robot:
        assert ws_robot.receive_json()["type"] == "hello"
        ws_robot.send_json({"type": "register", "role": "robot", "marker": "REKREATIF_HAND_V1"})
        reg = ws_robot.receive_json()
        assert reg["type"] == "registered"
        snap = ws_robot.receive_json()
        assert snap["type"] == "hand-motion" and snap["sequence"] == 0
        st0 = ws_robot.receive_json()
        assert st0["type"] == "status" and st0["status"]["robotClients"] == 1

        with client.websocket_connect("/ws/hand") as ws_web:
            assert ws_web.receive_json()["type"] == "hello"
            ws_web.send_json({"type": "register", "role": "web", "marker": "REKREATIF_HAND_V1"})
            assert ws_web.receive_json()["type"] == "registered"
            assert ws_web.receive_json()["type"] == "status"

            # Robot receives status update showing webClients == 1
            st_join = ws_robot.receive_json()
            assert st_join["type"] == "status" and st_join["status"]["webClients"] == 1

            # Web sends continuous motion -> Robot receives WerrSoma-damped motion
            ws_web.send_json({
                "type": "hand-motion",
                "marker": "REKREATIF_HAND_V1",
                "fingers": {"thumb": 0.4, "index": 0.9, "middle": 0.5, "ring": 0.2, "little": 0.0},
            })
            pkt = ws_robot.receive_json()
            assert pkt["type"] == "hand-motion" and pkt["sequence"] == 1
            assert 0.0 < pkt["fingers"]["thumb"] < 0.4
            assert 0.0 < pkt["fingers"]["index"] < 0.9

        # After web disconnects, robot must receive status with webClients == 0
        st_leave = ws_robot.receive_json()
        assert st_leave["type"] == "status" and st_leave["status"]["webClients"] == 0

    # Legacy ESP32-CAM /ws endpoint responds cleanly even when cv2/mediapipe absent
    with client.websocket_connect("/ws") as ws_cam:
        ws_cam.send_bytes(b"\xff\xd8\xff\xe0dummy_jpeg")
        angles = ws_cam.receive_json()
        assert set(angles.keys()) == {"b", "i", "o", "y", "s"}
        for v in angles.values():
            assert 0 <= v <= 180
    print("[PASS] test_bionic_backend_e2e_multi_client_and_status_broadcast")


def test_bionic_firmware_dx_and_timing_invariants():
    cfg = open(os.path.join(BIONIC_FW_DIR, "config.h"), encoding="utf-8").read()
    ino = open(os.path.join(BIONIC_FW_DIR, "werr_bionic_hand_esp8266.ino"), encoding="utf-8").read()
    req_path = os.path.join(BIONIC_BE_DIR, "requirements.txt")
    assert os.path.isfile(req_path), "Missing requirements.txt in werr_robot_el_backend"

    # Extract key timing constants to prove refractory gate >= 2 full 5-finger cycles
    sub_m = re.search(r"SERVO_SUBTICK_MS\s*=\s*(\d+)", cfg)
    ref_m = re.search(r"WERRSOMA_REFRACT_MS\s*=\s*(\d+)", cfg)
    assert sub_m and ref_m
    subtick = int(sub_m.group(1))
    refract = int(ref_m.group(1))
    full_cycle_ms = subtick * 5
    assert refract >= 2 * full_cycle_ms, (
        f"Refractory window ({refract}ms) must be >= 2 full cycles ({2 * full_cycle_ms}ms) to gate ping-pong reversals!"
    )

    assert "WS_USE_TLS = true" in cfg
    assert 'WIFI_SSID = "YOUR_WIFI_SSID"' in cfg
    assert 'WIFI_PASS = "YOUR_WIFI_PASSWORD"' in cfg
    assert "SAFE_OPEN_ON_DISCONNECT = false" in cfg
    assert "ESP.getResetReason()" in ino
    assert "beginSslWithCA" in ino
    assert "webSocket.begin(WS_HOST, WS_PORT, WS_PATH)" in ino
    assert "setInsecure" not in ino
    print("[PASS] test_bionic_firmware_dx_and_timing_invariants")


# ============================================================================
# PART B: PICO-DUMEN-HUB FUNCTIONAL, PROTOCOL, UX, BRIDGE & DX TESTS
# ============================================================================

def test_pico_rfc6455_masked_frame_reader_edge_cases():
    pico = _load_pico_main_module()

    async def _run():
        # Chain 5 consecutive client frames into a single TCP stream:
        # 1) Masked 0-byte Ping (formerly corrupted TCP stream!)
        # 2) Masked Ping with payload "hi"
        # 3) Masked Text command {"cmd":"recenter"}
        # 4) Masked 16-bit extended-length Text (140 bytes)
        # 5) Masked Close frame
        long_msg = ("X" * 140).encode("utf-8")
        stream = (
            _mask_ws_frame(0x09, b"", b"\xAA\xBB\xCC\xDD")
            + _mask_ws_frame(0x09, b"hi", b"\x11\x22\x33\x44")
            + _mask_ws_frame(0x01, b'{"cmd":"recenter"}', b"\x55\x66\x77\x88")
            + _mask_ws_frame(0x01, long_msg, b"\x01\x02\x03\x04")
            + _mask_ws_frame(0x08, b"\x03\xe8", b"\x99\x88\x77\x66")
        )
        reader = _FakeAsyncReader(stream)

        op1, p1 = await pico.read_ws_client_frame(reader)
        assert op1 == 0x09 and p1 == b"", f"Empty masked Ping failed: {(op1, p1)}"

        op2, p2 = await pico.read_ws_client_frame(reader)
        assert op2 == 0x09 and p2 == b"hi", f"Ping payload failed: {(op2, p2)}"

        op3, p3 = await pico.read_ws_client_frame(reader)
        assert op3 == 0x01 and json.loads(p3.decode()) == {"cmd": "recenter"}

        op4, p4 = await pico.read_ws_client_frame(reader)
        assert op4 == 0x01 and p4 == long_msg, f"Extended 126-byte frame failed: len={len(p4)}"

        op5, _ = await pico.read_ws_client_frame(reader)
        assert op5 == 0x08

        # Pong framing helper check
        pong = pico.ws_frame(p2, opcode=0x8A)
        assert pong == b"\x8A\x02hi"

    asyncio.run(_run())
    print("[PASS] test_pico_rfc6455_masked_frame_reader_edge_cases")


def test_pico_index_html_js_syntax_and_ux_contracts():
    html = open(os.path.join(PICO_DIR, "index.html"), encoding="utf-8").read()
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)
    assert len(scripts) == 1
    js = scripts[0]
    _check_js_with_node(js, "pico_dumen_index")

    # Offline Captive Portal safety: no external CDN script/style links
    assert not re.search(r'<script[^>]+src="https?://', html)
    assert not re.search(r'<link[^>]+href="https?://', html)

    # UX contract checks
    assert "bDist>1200" in js, "Buoys must respawn when sailed past!"
    assert "isTypingElement" in js, "Keyboard listener must not hijack input fields!"
    assert "-webkit-overflow-scrolling:touch" in html, "Mobile hub scrolling must be enabled!"
    assert "localStorage.getItem('dumen_lamp_ip')" in js, "Lamp IP must persist across reloads!"
    assert "werrEn" in html and "werrEnergy" in js, "Live werr_energy telemetry must display in HUD!"
    assert '{"cmd":"recenter"}' in js, "zero() must sync recenter with Pico hub!"
    assert "Escape" in js and "KeyR" in js, "Keyboard UX shortcuts Escape & R must exist!"
    print("[PASS] test_pico_index_html_js_syntax_and_ux_contracts")


def test_pico_teknosanat_bridge_runtime_in_node():
    ts_src = open(os.path.join(PICO_DIR, "bridges", "teknosanat_helm_bridge.ts"), encoding="utf-8").read()

    # Strip TypeScript-only syntax cleanly to execute the exact bridge class in Node.js
    js_src = re.sub(r"export interface[\s\S]*?\n\}\n", "", ts_src)
    js_src = js_src.replace("export class TeknosanatHelmBridge", "class TeknosanatHelmBridge")
    js_src = re.sub(r"\b(private|public|readonly)\s+", "", js_src)
    js_src = re.sub(r":\s*(WebSocket \| null|ReturnType<typeof setTimeout> \| null|TeknosanatEngineLike|HelmBridgeOptions|HelmTelemetry|MessageEvent|number|boolean|string|void)(\s*=\s*[^;,\)]+)?", r"\2", js_src)
    js_src = re.sub(r"onTelemetry\?:\s*\([^)]*\)\s*=>\s*void;", "", js_src)
    js_src = re.sub(r"onStatusChange\?:\s*\([^)]*\)\s*=>\s*void;", "", js_src)
    js_src = re.sub(r"\s+as\s+HelmTelemetry", "", js_src)
    # Remove bare field declarations without initializer
    js_src = re.sub(r"^\s*(wsUrl|reconnectMs|invert|engine|onTelemetry|onStatusChange);\s*$", "", js_src, flags=re.M)

    harness = js_src + r"""
let sockets = [];
class MockWebSocket {
  constructor(url) {
    this.url = url;
    this.readyState = 1;
    this.sent = [];
    this.closed = false;
    sockets.push(this);
  }
  send(msg) { this.sent.push(msg); }
  close() {
    if (!this.closed) {
      this.closed = true;
      this.readyState = 3;
      if (this.onclose) this.onclose();
    }
  }
}
globalThis.WebSocket = MockWebSocket;

const engine = {
  viewMode: 'exterior',
  shipGroup: { rotation: { y: 0 } },
  camera: { rotation: { y: 0 } },
  updates: 0,
  controls: { update() { engine.updates++; } }
};

let statusLog = [];
const bridge = new TeknosanatHelmBridge(engine, {
  reconnectMs: 50,
  onStatusChange: (s) => statusLog.push(s)
});

// 1. Connect twice -> must close first socket cleanly (no leak!)
bridge.connect();
const s1 = sockets[0];
bridge.connect();
const s2 = sockets[1];
if (!s1.closed) throw new Error('Duplicate connect leaked first socket!');

// 2. Exterior mode yaw + NaN resilience
s2.onopen();
s2.onmessage({ data: JSON.stringify({ angle: 90, speed: 12 }) });
const expectedExt = (90 * Math.PI / 180) * 0.5;
if (Math.abs(engine.shipGroup.rotation.y - expectedExt) > 1e-6) {
  throw new Error('Exterior rotation mismatch');
}
s2.onmessage({ data: JSON.stringify({ angle: "NaN", speed: 0 }) });
if (Math.abs(engine.shipGroup.rotation.y - expectedExt) > 1e-6) {
  throw new Error('NaN corrupted exterior rotation');
}

// 3. Walkthrough mode yaw
engine.viewMode = 'walkthrough';
s2.onmessage({ data: JSON.stringify({ angle: 60, speed: 5 }) });
const expectedWalk = -(60 * Math.PI / 180) * 0.35;
if (Math.abs(engine.camera.rotation.y - expectedWalk) > 1e-6) {
  throw new Error('Walkthrough camera yaw mismatch');
}

// 4. Recenter sends WS command
bridge.recenter();
if (s2.sent[0] !== '{"cmd":"recenter"}') {
  throw new Error('Recenter did not send WS cmd');
}

// 5. Dispose closes socket and prevents reconnect
bridge.dispose();
if (!s2.closed) throw new Error('Dispose did not close socket');
console.log('NODE_BRIDGE_OK');
"""
    p = os.path.join(tempfile.gettempdir(), "werr_bridge_runtime_test.js")
    try:
        with open(p, "w", encoding="utf-8") as f:
            f.write(harness)
        res = subprocess.run(["node", p], capture_output=True, text=True)
        assert res.returncode == 0 and "NODE_BRIDGE_OK" in res.stdout, (
            f"Bridge runtime test failed: rc={res.returncode} out={res.stdout} err={res.stderr}"
        )
    finally:
        if os.path.exists(p):
            os.remove(p)
    print("[PASS] test_pico_teknosanat_bridge_runtime_in_node")


def test_pico_throttle_node_dx_and_protocol_parity():
    for fn in ("main.py", "werr_maritime_reflex.py", "throttle_node.py"):
        src = open(os.path.join(PICO_DIR, fn), encoding="utf-8").read()
        ast.parse(src, filename=fn)

    main_src = open(os.path.join(PICO_DIR, "main.py"), encoding="utf-8").read()
    thr_src = open(os.path.join(PICO_DIR, "throttle_node.py"), encoding="utf-8").read()

    assert 'AP_SSID        = "Dumen-Sim"' in main_src and 'AP_SSID   = "Dumen-Sim"' in thr_src
    assert 'AP_PASS        = "12345678"' in main_src and 'AP_PASS   = "12345678"' in thr_src
    assert "THROTTLE_PORT  = 9000" in main_src and "HUB_PORT  = 9000" in thr_src
    assert 'HUB_IP    = "192.168.4.1"' in thr_src
    assert "GET /api/status" in main_src and "GET /api/recenter" in main_src
    print("[PASS] test_pico_throttle_node_dx_and_protocol_parity")


if __name__ == "__main__":
    test_bionic_backend_http_ux_and_health()
    test_bionic_backend_nan_inf_and_malformed_resilience()
    test_bionic_backend_e2e_multi_client_and_status_broadcast()
    test_bionic_firmware_dx_and_timing_invariants()
    test_pico_rfc6455_masked_frame_reader_edge_cases()
    test_pico_index_html_js_syntax_and_ux_contracts()
    test_pico_teknosanat_bridge_runtime_in_node()
    test_pico_throttle_node_dx_and_protocol_parity()
    print("ALL 8/8 E2E FUNCTIONAL + UX + DX TESTS PASSED.")
