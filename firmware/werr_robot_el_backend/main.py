"""
WERR + WerrSoma Bionic Hand Vision Backend v2.0 (FastAPI + MediaPipe)
=====================================================================
Upgrades `raw/robot_el_backend/main.py` from binary all-open/all-closed (0/180)
to continuous per-finger 21-landmark flexion estimation with:
  - WerrSoma 38.58% GABAergic temporal smoothing (TR 2026/016633)
  - Paper 16 single-frame landmark glitch contraction (TR 2026/020266)
  - Dual WebSocket endpoints:
      * `/ws`      : Legacy ESP32-CAM frame upload -> continuous 0..180 deg {"b","i","o","y","s"}
      * `/ws/hand` : Local `REKREATIF_HAND_V1` hub (hello -> register -> snapshot -> hand-motion)
                     directly compatible with `firmware/werr_bionic_hand_esp8266/`
"""

import math
from typing import Dict, List, Optional, Tuple

try:
    import cv2
    import numpy as np
    import mediapipe as mp
    HAS_CV_STACK = True
except ImportError:
    HAS_CV_STACK = False

try:
    from fastapi import FastAPI, WebSocket, WebSocketDisconnect
    HAS_FASTAPI = True
except ImportError:
    HAS_FASTAPI = False


WS_MARKER = "REKREATIF_HAND_V1"
WERRSOMA_GABA_DAMPING = 0.3858
GLITCH_JUMP_THRESHOLD = 0.72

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
    return lo if v < lo else (hi if v > hi else v)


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
    """

    def __init__(self, gaba_damping: float = WERRSOMA_GABA_DAMPING):
        self.gaba = gaba_damping
        self.state: Dict[str, float] = {k: 0.0 for k in FINGER_LANDMARK_TRIPLETS}
        self.pending: Dict[str, float] = {k: 0.0 for k in FINGER_LANDMARK_TRIPLETS}
        self.glitch_count: int = 0

    def update(self, raw_norms: Dict[str, float]) -> Dict[str, float]:
        pass_through = 1.0 - self.gaba  # 0.6142
        out: Dict[str, float] = {}
        for name, val in raw_norms.items():
            if name not in self.state:
                continue
            nv = clamp(float(val), 0.0, 1.0)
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


if HAS_FASTAPI:
    app = FastAPI(title="WERR + WerrSoma Bionic Hand Vision Backend v2.0")
    hand_filter = WerrSomaHandFilter()
    robot_clients: List[WebSocket] = []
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

    @app.websocket("/ws/hand")
    async def rekreatif_hand_hub(websocket: WebSocket):
        """Local REKREATIF_HAND_V1 compatible hub for direct offline ESP8266 testing."""
        global seq_counter
        await websocket.accept()
        await websocket.send_json({"type": "hello", "marker": WS_MARKER})
        role = "unknown"
        try:
            while True:
                msg = await websocket.receive_json()
                mtype = msg.get("type", "")
                if mtype == "register":
                    role = msg.get("role", "web")
                    if role == "robot" and websocket not in robot_clients:
                        robot_clients.append(websocket)
                    await websocket.send_json({
                        "type": "registered",
                        "marker": WS_MARKER,
                        "status": {"webClients": 1, "robotClients": len(robot_clients)},
                    })
                    if role == "robot":
                        await websocket.send_json({
                            "type": "hand-motion",
                            "marker": WS_MARKER,
                            "sequence": 0,
                            "fingers": dict(hand_filter.state),
                        })
                elif mtype == "hand-motion":
                    filtered = hand_filter.update(msg.get("fingers", {}))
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
        except WebSocketDisconnect:
            if websocket in robot_clients:
                robot_clients.remove(websocket)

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
