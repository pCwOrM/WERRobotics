"""
WERR + WerrSoma Bionic Hand Vision Backend v2.1 (FastAPI + MediaPipe)
=====================================================================
Upgrades `raw/robot_el_backend/main.py` from binary all-open/all-closed (0/180)
to continuous per-finger 21-landmark flexion estimation with:
  - WerrSoma 38.58% GABAergic temporal smoothing (TR 2026/016633)
  - Paper 16 single-frame landmark glitch contraction (TR 2026/020266)
  - NaN / Inf / malformed JSON / invalid marker hardening
  - Built-in local 5-finger Bench Test Console at `GET /` + telemetry at `GET /health`
  - Dual WebSocket endpoints:
      * `/ws`      : Legacy ESP32-CAM frame upload -> continuous 0..180 deg {"b","i","o","y","s"}
      * `/ws/hand` : Local `REKREATIF_HAND_V1` hub (hello -> register -> snapshot -> hand-motion -> status)
                     directly compatible with `firmware/werr_bionic_hand_esp8266/`
"""

import json
import math
from typing import Dict, List, Tuple

try:
    import cv2
    import numpy as np
    import mediapipe as mp
    HAS_CV_STACK = True
except ImportError:
    HAS_CV_STACK = False

try:
    from fastapi import FastAPI, WebSocket, WebSocketDisconnect
    from fastapi.responses import HTMLResponse
    HAS_FASTAPI = True
except ImportError:
    HAS_FASTAPI = False


WS_MARKER = "REKREATIF_HAND_V1"
WERRSOMA_GABA_DAMPING = 0.3858
GLITCH_JUMP_THRESHOLD = 0.72
HOLD_POSE_WHEN_NO_HAND = True  # Kameradan el ciktiginda mevcut pozu koru (ani acilmayi onler)

# MediaPipe 21-landmark indices: (MCP, PIP, TIP) per finger
FINGER_LANDMARK_TRIPLETS = {
    "thumb":  (2, 3, 4),
    "index":  (5, 6, 8),
    "middle": (9, 10, 12),
    "ring":   (13, 14, 16),
    "little": (17, 18, 20),
}
LEGACY_KEY_MAP = {
    "thumb":  "b",
    "index":  "i",
    "middle": "o",
    "ring":   "y",
    "little": "s",
}


def clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    if not isinstance(v, (int, float)) or not math.isfinite(v):
        return lo
    return lo if v < lo else (hi if v > hi else float(v))


def joint_flexion_norm(p_mcp: Tuple[float, float, float],
                       p_pip: Tuple[float, float, float],
                       p_tip: Tuple[float, float, float]) -> float:
    """
    Computes continuous finger curl in [0.0 (straight/open) .. 1.0 (fully curled)]
    from 3D MediaPipe landmark coordinates (MCP, PIP, TIP).
    """
    v1 = (p_mcp[0] - p_pip[0], p_mcp[1] - p_pip[1], p_mcp[2] - p_pip[2])
    v2 = (p_tip[0] - p_pip[0], p_tip[1] - p_pip[1], p_tip[2] - p_pip[2])
    n1 = math.sqrt(v1[0] * v1[0] + v1[1] * v1[1] + v1[2] * v1[2])
    n2 = math.sqrt(v2[0] * v2[0] + v2[1] * v2[1] + v2[2] * v2[2])
    if n1 < 1e-6 or n2 < 1e-6:
        return 0.0
    cos_a = clamp((v1[0] * v2[0] + v1[1] * v2[1] + v1[2] * v2[2]) / (n1 * n2), -1.0, 1.0)
    angle_deg = math.degrees(math.acos(cos_a))
    # Straight finger ~ 170 deg -> 0.0; Curled fist ~ 55 deg -> 1.0
    return clamp((170.0 - angle_deg) / (170.0 - 55.0), 0.0, 1.0)


class WerrSomaHandFilter:
    """
    Applies WerrSoma 38.58% GABAergic temporal smoothing and Paper 16
    single-frame landmark glitch contraction to 5 continuous finger norms.
    Strictly rejects NaN, Infinity, and non-numeric inputs without state poisoning.
    """

    def __init__(self, gaba_damping: float = WERRSOMA_GABA_DAMPING):
        self.gaba = clamp(gaba_damping, 0.0, 0.99)
        self.state: Dict[str, float] = {k: 0.0 for k in FINGER_LANDMARK_TRIPLETS}
        self.pending: Dict[str, float] = {k: 0.0 for k in FINGER_LANDMARK_TRIPLETS}
        self.glitch_count: int = 0

    def update(self, raw_norms: Dict[str, float]) -> Dict[str, float]:
        if not isinstance(raw_norms, dict):
            return {}
        pass_through = 1.0 - self.gaba  # 0.6142
        out: Dict[str, float] = {}
        for name, val in raw_norms.items():
            if name not in self.state:
                continue
            try:
                fv = float(val)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(fv):
                continue

            nv = clamp(fv, 0.0, 1.0)
            prev = self.state[name]
            delta = nv - prev

            # Paper 16 single-frame landmark glitch guard
            if abs(delta) > GLITCH_JUMP_THRESHOLD and abs(nv - self.pending[name]) > 0.25:
                target = clamp(prev + delta * pass_through, 0.0, 1.0)
                self.glitch_count += 1
            else:
                target = nv

            self.pending[name] = nv
            # WerrSoma GABAergic smooth contraction
            smoothed = prev + (target - prev) * pass_through
            self.state[name] = round(clamp(smoothed, 0.0, 1.0), 4)
            out[name] = self.state[name]
        return out

    def to_legacy_angles(self) -> Dict[str, int]:
        return {
            LEGACY_KEY_MAP[k]: int(round(v * 180.0))
            for k, v in self.state.items()
        }


def extract_finger_norms(landmarks: List[Tuple[float, float, float]]) -> Dict[str, float]:
    """Extracts 5 normalized finger flexions from a 21-point landmark list."""
    res: Dict[str, float] = {}
    for name, (i_mcp, i_pip, i_tip) in FINGER_LANDMARK_TRIPLETS.items():
        res[name] = joint_flexion_norm(landmarks[i_mcp], landmarks[i_pip], landmarks[i_tip])
    return res


BENCH_CONSOLE_HTML = """<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>WERR + WerrSoma Biyonik El Yerel Test Konsolu</title>
<style>
  *{box-sizing:border-box;margin:0;padding:0;font-family:system-ui,-apple-system,sans-serif}
  body{background:#071318;color:#f8fafc;min-height:100vh;padding:20px;display:flex;justify-content:center}
  .wrap{width:100%;max-width:620px;display:flex;flex-direction:column;gap:16px}
  .card{background:#0f252c;border:1px solid rgba(56,189,248,.28);border-radius:14px;padding:18px;display:flex;flex-direction:column;gap:12px}
  h1{font-size:1.2rem;color:#38bdf8}
  .meta{font-size:.82rem;color:#94a3b8;display:flex;gap:12px;flex-wrap:wrap}
  .pill{padding:3px 10px;border-radius:999px;background:rgba(16,185,129,.15);border:1px solid rgba(16,185,129,.4);color:#6ee7b7;font-family:monospace;font-size:.78rem}
  .row{display:grid;grid-template-columns:96px 1fr 56px;align-items:center;gap:10px}
  input[type=range]{width:100%;accent-color:#38bdf8}
  .btns{display:flex;gap:8px;flex-wrap:wrap}
  button{background:#0e7490;color:#fff;border:none;border-radius:8px;padding:8px 12px;font-weight:600;cursor:pointer;font-size:.82rem}
  button:hover{background:#0284c7}
  .warn{background:#b45309}
  pre{background:#061014;padding:10px;border-radius:8px;font-size:.75rem;color:#7dd3fc;overflow-x:auto}
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h1>WERR + WerrSoma Biyonik El Yerel Test Konsolu</h1>
    <div class="meta">
      <span id="wsSt" class="pill">Baglaniyor...</span>
      <span id="robSt" class="pill">Robot: 0</span>
      <span id="seqSt" class="pill">Seq: 0</span>
    </div>
  </div>
  <div class="card" id="sliders"></div>
  <div class="card">
    <div class="btns">
      <button onclick="preset({thumb:0,index:0,middle:0,ring:0,little:0})">Acik El (0.0)</button>
      <button onclick="preset({thumb:1,index:1,middle:1,ring:1,little:1})">Yumruk (1.0)</button>
      <button onclick="preset({thumb:0.9,index:0,middle:0,ring:1,little:1})">Zafer</button>
      <button onclick="preset({thumb:0.85,index:0,middle:1,ring:1,little:1})">Isaret</button>
      <button class="warn" onclick="glitchTest()">Paper 16 Glitch Testi</button>
    </div>
    <pre id="log">Hazir.</pre>
  </div>
</div>
<script>
const NAMES=[['thumb','Basparmak'],['index','Isaret'],['middle','Orta'],['ring','Yuzuk'],['little','Serce']];
const state={thumb:0,index:0,middle:0,ring:0,little:0};
const box=document.getElementById('sliders');
NAMES.forEach(([k,label])=>{
  const d=document.createElement('div'); d.className='row';
  d.innerHTML=`<label>${label}</label><input id="s_${k}" type="range" min="0" max="1" step="0.01" value="0"><span id="v_${k}">0.00</span>`;
  box.appendChild(d);
  d.querySelector('input').addEventListener('input',e=>{
    state[k]=parseFloat(e.target.value);
    document.getElementById('v_'+k).innerText=state[k].toFixed(2);
    sendMotion();
  });
});
let ws=null, seq=0;
function connect(){
  const proto=location.protocol==='https:'?'wss':'ws';
  ws=new WebSocket(`${proto}://${location.host}/ws/hand`);
  ws.onopen=()=>{document.getElementById('wsSt').innerText='WS Acik';};
  ws.onmessage=ev=>{
    const m=JSON.parse(ev.data);
    if(m.type==='hello'){ws.send(JSON.stringify({type:'register',role:'web',marker:m.marker}));}
    if(m.status){document.getElementById('robSt').innerText='Robot: '+(m.status.robotClients||0);}
    document.getElementById('log').innerText=JSON.stringify(m);
  };
  ws.onclose=()=>{document.getElementById('wsSt').innerText='Yeniden baglaniyor...';setTimeout(connect,2000);};
}
function sendMotion(){
  if(!ws||ws.readyState!==1)return;
  seq++;
  document.getElementById('seqSt').innerText='Seq: '+seq;
  ws.send(JSON.stringify({type:'hand-motion',marker:'REKREATIF_HAND_V1',sequence:seq,fingers:state}));
}
function preset(p){
  Object.keys(p).forEach(k=>{state[k]=p[k];document.getElementById('s_'+k).value=p[k];document.getElementById('v_'+k).innerText=p[k].toFixed(2);});
  sendMotion();
}
function glitchTest(){
  preset({thumb:0,index:0,middle:0,ring:0,little:0});
  setTimeout(()=>preset({thumb:1,index:1,middle:1,ring:1,little:1}),25);
  setTimeout(()=>preset({thumb:0,index:0,middle:0,ring:0,little:0}),55);
}
connect();
</script>
</body>
</html>"""


if HAS_FASTAPI:
    app = FastAPI(title="WERR + WerrSoma Bionic Hand Vision Backend v2.1")
    hand_filter = WerrSomaHandFilter()
    robot_clients: List[WebSocket] = []
    web_clients: List[WebSocket] = []
    seq_counter = 0

    hands_model = None
    if HAS_CV_STACK:
        mp_hands = mp.solutions.hands
        hands_model = mp_hands.Hands(
            static_image_mode=False,
            max_num_hands=1,
            min_detection_confidence=0.55,
            min_tracking_confidence=0.55,
        )

    async def _broadcast_status():
        pkt = {
            "type": "status",
            "marker": WS_MARKER,
            "status": {
                "webClients": len(web_clients),
                "robotClients": len(robot_clients),
            },
        }
        for group in (robot_clients, web_clients):
            dead = []
            for client in list(group):
                try:
                    await client.send_json(pkt)
                except Exception:
                    dead.append(client)
            for client in dead:
                if client in group:
                    group.remove(client)

    @app.get("/", response_class=HTMLResponse)
    async def bench_console():
        return BENCH_CONSOLE_HTML

    @app.get("/health")
    async def health():
        return {
            "ok": True,
            "protocol": WS_MARKER,
            "cv_stack": HAS_CV_STACK,
            "web_clients": len(web_clients),
            "robot_clients": len(robot_clients),
            "sequence": seq_counter,
            "glitch_count": hand_filter.glitch_count,
            "fingers": dict(hand_filter.state),
        }

    @app.websocket("/ws/hand")
    async def rekreatif_hand_hub(websocket: WebSocket):
        """Local REKREATIF_HAND_V1 compatible hub for direct offline ESP8266 testing."""
        global seq_counter
        await websocket.accept()
        await websocket.send_json({"type": "hello", "marker": WS_MARKER})
        role = "unknown"
        try:
            while True:
                raw_text = await websocket.receive_text()
                try:
                    msg = json.loads(raw_text)
                except (ValueError, TypeError):
                    await websocket.send_json({"type": "error", "message": "invalid_json"})
                    continue

                if not isinstance(msg, dict):
                    await websocket.send_json({"type": "error", "message": "expected_json_object"})
                    continue

                mtype = msg.get("type", "")
                marker = msg.get("marker", "")
                if marker != WS_MARKER:
                    await websocket.send_json({"type": "error", "message": "invalid_marker"})
                    continue

                if mtype == "register":
                    role = msg.get("role", "web")
                    if role == "robot":
                        if websocket not in robot_clients:
                            robot_clients.append(websocket)
                    else:
                        role = "web"
                        if websocket not in web_clients:
                            web_clients.append(websocket)

                    await websocket.send_json({
                        "type": "registered",
                        "marker": WS_MARKER,
                        "status": {
                            "webClients": len(web_clients),
                            "robotClients": len(robot_clients),
                        },
                    })
                    if role == "robot":
                        await websocket.send_json({
                            "type": "hand-motion",
                            "marker": WS_MARKER,
                            "sequence": 0,
                            "fingers": dict(hand_filter.state),
                        })
                    await _broadcast_status()
                elif mtype == "hand-motion":
                    fingers = msg.get("fingers")
                    if not isinstance(fingers, dict):
                        await websocket.send_json({"type": "error", "message": "invalid_fingers"})
                        continue
                    filtered = hand_filter.update(fingers)
                    if not filtered:
                        continue
                    seq_counter += 1
                    pkt = {
                        "type": "hand-motion",
                        "marker": WS_MARKER,
                        "sequence": seq_counter,
                        "fingers": filtered,
                    }
                    dead = []
                    for rc in list(robot_clients):
                        try:
                            await rc.send_json(pkt)
                        except Exception:
                            dead.append(rc)
                    for rc in dead:
                        if rc in robot_clients:
                            robot_clients.remove(rc)
                else:
                    await websocket.send_json({"type": "error", "message": "unknown_type"})
        except WebSocketDisconnect:
            pass
        finally:
            changed = False
            if websocket in robot_clients:
                robot_clients.remove(websocket)
                changed = True
            if websocket in web_clients:
                web_clients.remove(websocket)
                changed = True
            if changed:
                await _broadcast_status()

    @app.websocket("/ws")
    async def esp32_cam_vision_endpoint(websocket: WebSocket):
        """Upgraded continuous 5-finger MediaPipe + WerrSoma endpoint for ESP32-CAM."""
        global seq_counter
        await websocket.accept()
        try:
            while True:
                bytes_data = await websocket.receive_bytes()
                if not HAS_CV_STACK or hands_model is None:
                    await websocket.send_json(hand_filter.to_legacy_angles())
                    continue

                np_arr = np.frombuffer(bytes_data, np.uint8)
                frame = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
                if frame is not None:
                    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    results = hands_model.process(rgb)
                    if results.multi_hand_landmarks:
                        lms = [(lm.x, lm.y, lm.z) for lm in results.multi_hand_landmarks[0].landmark]
                        raw_norms = extract_finger_norms(lms)
                    elif HOLD_POSE_WHEN_NO_HAND:
                        raw_norms = dict(hand_filter.state)
                    else:
                        raw_norms = {k: 0.0 for k in FINGER_LANDMARK_TRIPLETS}

                    filtered = hand_filter.update(raw_norms)
                    await websocket.send_json(hand_filter.to_legacy_angles())

                    # Mirror to any connected REKREATIF_HAND_V1 ESP8266 robot clients
                    if robot_clients:
                        seq_counter += 1
                        pkt = {
                            "type": "hand-motion",
                            "marker": WS_MARKER,
                            "sequence": seq_counter,
                            "fingers": filtered,
                        }
                        for rc in list(robot_clients):
                            try:
                                await rc.send_json(pkt)
                            except Exception:
                                if rc in robot_clients:
                                    robot_clients.remove(rc)
        except WebSocketDisconnect:
            pass


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
