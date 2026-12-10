"""
werr_maritime_reflex.py — Constant-Storage (O(1) / 24-Byte) WERR Maritime
Reflex Kernel & Paper 16 GPS/AIS Spoofing Isolation Filter.

Compatible with both MicroPython (RP2040 / ESP32) and CPython 3.10+.
Zero external dependencies; zero dynamic heap growth inside the control loop.

Architecture References:
  - WERR Procedural Boundary Dynamics (arXiv:2609.25498, arXiv:2609.33066)
  - Paper 16: Holomorphic Collatz & Maritime Cybernetics (arXiv:2611.11641,
    SSRN:7741559, TURKPATENT TR 2026/020266)
  - WERRobotics Edge Kernel (WerrCoreEdge.h v0.5.1, TR 2026/016633)
"""

import math

# ============================================================================
# 1. CANONICAL 24-BYTE BOUNDARY SEEDS (Constant-Storage O(1))
# ============================================================================
# (cx, cy, zoom) — synced with pCwOrM/werr & WerrCoreEdge.h
SEED_MARITIME_SAFETY = (-0.74500000, 0.11200000, 85.0)
SEED_SMART_ROUTER    = (-0.10109636, 0.95628651, 45.0)


def clamp(val, lo, hi):
    if val < lo:
        return lo
    if val > hi:
        return hi
    return val


def _erf_approx(x):
    """Abramowitz & Stegun 7.1.26 erf(x) (max error 1.5e-7, MicroPython safe)."""
    sign = 1.0 if x >= 0.0 else -1.0
    xa = -x if x < 0.0 else x
    t = 1.0 / (1.0 + 0.3275911 * xa)
    poly = (((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t
              - 0.284496736) * t + 0.254829592) * t)
    return sign * (1.0 - poly * math.exp(-(xa * xa)))


def _boundary_weight(u, bandwidth=0.12):
    """Gaussian CDF boundary truncation correction W(u, h) = 1 / omega(u, h)."""
    uc = clamp(u, 0.0, 1.0)
    inv_s2 = 0.70710678
    p_l = 0.5 * (1.0 + _erf_approx((uc / bandwidth) * inv_s2))
    p_r = 0.5 * (1.0 + _erf_approx(((1.0 - uc) / bandwidth) * inv_s2))
    omega = clamp(p_l + p_r - 1.0, 0.45, 1.0)
    return 1.0 / omega


# ============================================================================
# 2. POLYNOMIAL ESCAPE KERNEL (Z/9Z HARMONIC 6x6 GRID, 18 ITERATIONS)
# ============================================================================
def evaluate_boundary_patch(seed, state_x, state_y, net_risk=0.0, res=6, max_iter=18):
    """
    Derives 4-quadrant procedural boundary weights on the fly from a 24-byte
    coordinate seed (cx, cy, zoom) via complex quadratic polynomial escape
    dynamics z_{k+1} = z_k^2 + c.
    """
    cx0, cy0, zoom0 = seed
    base_scale = 1.0 / zoom0
    prim_x = net_risk if abs(net_risk) > 1e-5 else state_x
    eff_cx = cx0 + math.tanh(prim_x) * base_scale * 0.45
    eff_cy = cy0 + math.tanh(state_y) * base_scale * 0.45
    eff_zoom = zoom0 * (1.0 + 0.10 * math.sin(state_x + state_y + net_risk))

    # 3-Point Multi-Scale Tripod {0.60x, 1.00x, 1.60x} with weights {0.25, 0.50, 0.25}
    scales = (0.60, 1.00, 1.60)
    weights = (0.25, 0.50, 0.25)
    q_acc = [0.0, 0.0, 0.0, 0.0]
    esc_acc = 0.0
    mid = res // 2
    total_px = res * res

    for s_idx in range(3):
        z_cur = eff_zoom * scales[s_idx]
        w_cur = weights[s_idx]
        span = 1.0 / z_cur
        step = (2.0 * span) / (res - 1)

        sw = [0.0, 0.0, 0.0, 0.0]
        sc = [0.0, 0.0, 0.0, 0.0]
        su = [0.0, 0.0, 0.0, 0.0]
        esc_sum = 0

        for r in range(res):
            ci = (eff_cy - span) + step * r
            q_row = 0 if r < mid else 2
            for c in range(res):
                cr = (eff_cx - span) + step * c
                q_idx = q_row + (0 if c < mid else 1)

                zr = 0.0
                zi = 0.0
                esc = max_iter
                for i in range(max_iter):
                    zr2 = zr * zr
                    zi2 = zi * zi
                    if zr2 + zi2 > 4.0:
                        esc = i
                        break
                    zi = 2.0 * zr * zi + ci
                    zr = zr2 - zi2 + cr

                esc_sum += esc
                u = esc / max_iter
                wc = _boundary_weight(u)
                sw[q_idx] += wc
                su[q_idx] += wc * u
                if u >= 0.90:
                    sc[q_idx] += wc

        for q in range(4):
            d = sw[q] if sw[q] > 1e-6 else 1.0
            q_acc[q] += w_cur * (0.65 * (sc[q] / d) + 0.35 * (su[q] / d))
        esc_acc += w_cur * (esc_sum / (total_px * max_iter))

    # Zero-centered quadrant field weights in [-3, +3]
    mean_q = 0.25 * (q_acc[0] + q_acc[1] + q_acc[2] + q_acc[3])
    q_weights = [clamp((q_acc[i] - mean_q) * 6.0, -3.0, 3.0) for i in range(4)]
    return q_acc, q_weights, esc_acc


# ============================================================================
# 3. CADENCE SUPERCRITICAL PITCHFORK BIFURCATION (SYMMETRIC OBSTACLE EVASION)
# ============================================================================
def cadence_evasion_steer(port_hazard, stbd_hazard, head_hazard,
                          quad_weights, lam=0.22, beta=0.28):
    """
    Breaks symmetric head-on reef/island deadlocks deterministically without
    oscillating left/right flicker.
    Returns (tier, steer_deg) where:
      tier 0 = Cruise, 1 = Port Turn, 2 = Starboard Turn, 3 = Emergency Evade.
    """
    if head_hazard < 0.15 and port_hazard < 0.20 and stbd_hazard < 0.20:
        return 0, 0.0

    # Candidate scores: [Cruise, Port(-), Starboard(+), Emergency]
    s_port = stbd_hazard * 2.2 - port_hazard * 1.4 + head_hazard * 1.2
    s_stbd = port_hazard * 2.2 - stbd_hazard * 1.4 + head_hazard * 1.2
    gap = abs(s_port - s_stbd)

    # Supercritical pitchfork symmetry breaking when port/stbd threats tie
    if gap < 0.35:
        eff_lam = lam * (1.0 + (0.35 - gap) / 0.35)
        field_bias = quad_weights[1] - quad_weights[2]
        if abs(field_bias) < 1e-4:
            # Z/9Z deterministic starboard COLREGs tie-breaker (Rule 14)
            field_bias = 0.25
        diff = s_stbd - s_port
        sgn = 1.0 if diff >= 0.0 else -1.0
        bif = eff_lam * (sgn * ((abs(diff) + 1e-5) ** 0.5) + beta * field_bias)
        s_stbd += bif
        s_port -= bif

    if head_hazard >= 0.85:
        steer = 72.0 if s_stbd >= s_port else -72.0
        return 3, steer

    if s_stbd >= s_port:
        return 2, clamp(28.0 + head_hazard * 38.0, 18.0, 68.0)
    return 1, -clamp(28.0 + head_hazard * 38.0, 18.0, 68.0)


# ============================================================================
# 4. PAPER 16 MARITIME CYBERNETICS: GPS/AIS SPOOFING ISOLATION FILTER
# ============================================================================
def maritime_spoofing_guard(gyro_delta_deg, gps_delta_deg,
                            max_physical_delta=18.0, margin_deg=8.0):
    """
    Lightweight bare-metal projection of Paper 16 (arXiv:2611.11641,
    TURKPATENT TR 2026/020266): compares inertial gyro heading change against
    external GPS/AIS heading change and computes a bounded-basin trust score.

    Returns (spoof_alert, residual_deg, trust_score):
      - spoof_alert: True when innovation exceeds physical + margin envelope
      - residual_deg: |gps_delta_deg - gyro_delta_deg| wrapped to [0, 180]
      - trust_score: [0.0, 1.0] (1.0 = clean inertial/GPS agreement)
    """
    raw_diff = (gps_delta_deg - gyro_delta_deg + 180.0) % 360.0 - 180.0
    residual = abs(raw_diff)
    physical_violation = abs(gps_delta_deg) > (max_physical_delta + margin_deg)
    innovation_violation = residual > margin_deg
    spoof_alert = physical_violation or innovation_violation

    # Smooth contraction trust score (negative-Schwarzian-like monotone decay)
    ratio = residual / (margin_deg if margin_deg > 1e-3 else 1.0)
    trust = 1.0 / (1.0 + ratio * ratio)
    return spoof_alert, round(residual, 2), round(clamp(trust, 0.0, 1.0), 3)


# ============================================================================
# 5. STILLNESS-GATED HELM KINEMATICS FILTER (ZERO DRIFT + NO SPIN-TAIL LOSS)
# ============================================================================
class HelmKinematicsFilter:
    """
    Upgraded MPU6050 Z-axis gyro integrator:
      - Requires continuous stillness (>= 500 ms) before adapting offset,
        preventing spin-down tail erosion in Dice Wheel mode.
      - Clamps spikes above physical hand-spin ceiling (±980 dps).
      - Maintains crisp zero-drift hold when stationary.
    """

    def __init__(self, deadband_dps=2.2, still_ms_gate=500):
        self.offset = 0.0
        self.angle = 0.0
        self.speed = 0.0
        self.deadband_dps = deadband_dps
        self.still_ms_gate = still_ms_gate
        self._still_acc_ms = 0.0

    def reset_calibration(self, new_offset):
        self.offset = new_offset
        self.angle = 0.0
        self.speed = 0.0
        self._still_acc_ms = 0.0

    def update(self, raw_gz_dps, dt_sec):
        dt_sec = clamp(dt_sec, 0.001, 0.1)
        gz = raw_gz_dps - self.offset

        if abs(gz) > self.deadband_dps:
            self._still_acc_ms = 0.0
            gz = clamp(gz, -980.0, 980.0)
            self.speed = gz
            self.angle += gz * dt_sec
        else:
            self.speed = 0.0
            self._still_acc_ms += dt_sec * 1000.0
            if self._still_acc_ms >= self.still_ms_gate:
                # Slow thermal drift compensation only when truly stationary
                self.offset = (self.offset * 0.98) + (raw_gz_dps * 0.02)

        return self.angle, self.speed
