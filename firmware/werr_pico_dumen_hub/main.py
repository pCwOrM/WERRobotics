"""
main.py — Pico WH Wireless Maritime Helm & WERR Edge AI Hub (v2.0)
==================================================================
Upgraded architecture for PrensesMTN/pico-dumen-hub & pCwOrM/WERRobotics:
  1. Hardware I2C(0) @ 400 kHz on GP20/GP21 (automatic SoftI2C fallback)
  2. MPU6050 ±1000 dps full-scale range (0x1B = 0x10) + 44 Hz DLPF (0x1A = 0x03)
     -> eliminates spin-clipping in Dice Wheel mode & bearing vibration noise
  3. Non-blocking async calibration (never stalls Wi-Fi / DNS / WebSocket)
  4. EDNS0-compliant Captive Portal DNS parser (fixes modern iOS/Android/Win11)
  5. Single-broadcaster WebSocket hub with MAX_WS_CLIENTS=4, write timeouts,
     and periodic gc.collect() (prevents RP2040 LWIP socket & heap exhaustion)
  6. UDP:9000 receiver for 2nd Pico WH / ESP32 wireless throttle node
  7. Live WERR Constant-Storage (O(1) / 24-Byte) maritime reflex & health
     telemetry streamed at 30 Hz (100% backwards-compatible with v1.0 JSON keys)
"""

import gc
import network
import socket
import time
import ustruct
import ujson
import uasyncio as asyncio
import uhashlib
import ubinascii
from machine import I2C, SoftI2C, Pin
from werr_maritime_reflex import (
    SEED_MARITIME_SAFETY,
    HelmKinematicsFilter,
    evaluate_boundary_patch,
)

# --- 1. WI-FI ACCESS POINT & HUB CONSTANTS ---
AP_SSID        = "Dumen-Sim"
AP_PASS        = "12345678"
AP_IP_BYTES    = bytes([192, 168, 4, 1])
MAX_WS_CLIENTS = 4
THROTTLE_PORT  = 9000

# --- 2. HARDWARE I2C(0) & MPU6050 HIGH-RANGE CONFIG (GP20 SDA, GP21 SCL) ---
try:
    i2c = I2C(0, scl=Pin(21), sda=Pin(20), freq=400000)
except Exception:
    i2c = SoftI2C(scl=Pin(21), sda=Pin(20), freq=100000)

# MPU6050 Register Map:
#   0x6B PWR_MGMT_1   = 0x00 (Wake up, internal 8 MHz osc)
#   0x1A CONFIG       = 0x03 (DLPF Bandwidth 44 Hz gyro, 4.9 ms delay)
#   0x1B GYRO_CONFIG  = 0x10 (±1000 °/s full scale -> 32.8 LSB/°/s)
GYRO_SCALE_DIV = 32.8

mpu_addr       = None
sensor_hazir   = False
helm_filter    = HelmKinematicsFilter(deadband_dps=2.2, still_ms_gate=500)

# Wireless 2nd-node throttle state (default 12.0 kn cruise -> 50%)
throttle_pct   = 50.0
throttle_rev   = False
throttle_ts_ms = 0

# WERR live status telemetry (updated at ~5 Hz to stay light on RP2040)
werr_trust     = 1.0
werr_energy    = 0.0
ws_clients     = set()


def oku_ham_z(adres):
    data = i2c.readfrom_mem(adres, 0x47, 2)
    return ustruct.unpack(">h", data)[0] / GYRO_SCALE_DIV


async def sensor_baslat():
    """Non-blocking async MPU6050 init + stillness-verified zero calibration."""
    global mpu_addr, sensor_hazir
    bulunanlar = i2c.scan()
    for aday in (0x68, 0x69):
        if aday in bulunanlar:
            try:
                i2c.writeto_mem(aday, 0x6B, b"\x00")  # Wake MPU6050
                await asyncio.sleep_ms(60)
                i2c.writeto_mem(aday, 0x1A, b"\x03")  # 44 Hz DLPF
                i2c.writeto_mem(aday, 0x1B, b"\x10")  # ±1000 dps range
                await asyncio.sleep_ms(40)

                ornekler = []
                for _ in range(36):
                    ornekler.append(oku_ham_z(aday))
                    await asyncio.sleep_ms(12)

                if max(ornekler) - min(ornekler) > 4.0:
                    return False

                mpu_addr = aday
                helm_filter.reset_calibration(sum(ornekler) / len(ornekler))
                sensor_hazir = True
                return True
            except OSError:
                pass
    sensor_hazir = False
    return False


# --- 3. EDNS0-SAFE CAPTIVE PORTAL DNS SERVER (PORT 53) ---
def build_dns_response(data, ip_bytes=AP_IP_BYTES):
    """
    Properly walks DNS QNAME labels from offset 12 to handle modern iOS,
    Android, and Windows 11 queries containing trailing EDNS0 OPT records.
    """
    if len(data) < 17:
        return None

    tid = data[:2]
    idx = 12
    n = len(data)
    while idx < n:
        lbl_len = data[idx]
        if lbl_len == 0:
            idx += 1
            break
        if (lbl_len & 0xC0) == 0xC0:
            idx += 2
            break
        idx += 1 + lbl_len

    if idx + 4 > n:
        return None

    question = data[12:idx + 4]
    qtype = data[idx:idx + 2]

    if qtype == b"\x00\x01":
        # IPv4 A record -> 192.168.4.1 (TTL 60s, clean header: QD=1, AN=1, NS=0, AR=0)
        hdr = tid + b"\x81\x80\x00\x01\x00\x01\x00\x00\x00\x00"
        ans = b"\xc0\x0c\x00\x01\x00\x01\x00\x00\x00\x3c\x00\x04" + ip_bytes
        return hdr + question + ans

    # Empty NOERROR for AAAA / HTTPS / SVCB so client immediately falls back to IPv4
    hdr = tid + b"\x81\x80\x00\x01\x00\x00\x00\x00\x00\x00"
    return hdr + question


async def dns_server():
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.setblocking(False)
    udp.bind(("0.0.0.0", 53))

    while True:
        try:
            data, addr = udp.recvfrom(512)
            resp = build_dns_response(data)
            if resp:
                udp.sendto(resp, addr)
        except OSError:
            await asyncio.sleep_ms(12)


# --- 4. WIRELESS 2ND-NODE THROTTLE RECEIVER (UDP PORT 9000) ---
def parse_throttle_packet(raw_bytes):
    """Parses JSON UDP packet from throttle_node.py: {'throttle': 0..100, 'rev': bool}."""
    try:
        obj = ujson.loads(raw_bytes.decode("utf-8"))
        val = float(obj.get("throttle", 50.0))
        if val < 0.0:
            val = 0.0
        elif val > 100.0:
            val = 100.0
        rev = bool(obj.get("rev", False))
        return val, rev
    except Exception:
        return None


async def throttle_udp_server():
    global throttle_pct, throttle_rev, throttle_ts_ms
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.setblocking(False)
    udp.bind(("0.0.0.0", THROTTLE_PORT))

    while True:
        try:
            data, _ = udp.recvfrom(128)
            parsed = parse_throttle_packet(data)
            if parsed is not None:
                throttle_pct, throttle_rev = parsed
                throttle_ts_ms = time.ticks_ms()
        except OSError:
            await asyncio.sleep_ms(20)


# --- 5. RFC-6455 WEBSOCKET & HTTP SERVERS (BOUNDED, LEAK-FREE) ---
def ws_handshake(req):
    for line in req.split(b"\r\n"):
        if line.lower().startswith(b"sec-websocket-key:"):
            key = line.split(b":", 1)[1].strip()
            sha1 = uhashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest()
            acc = ubinascii.b2a_base64(sha1).decode().strip()
            return (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                "Sec-WebSocket-Accept: " + acc + "\r\n\r\n"
            )
    return None


def ws_frame(text, opcode=0x81):
    p = text.encode("utf-8") if isinstance(text, str) else text
    l = len(p)
    if l <= 125:
        return bytes([opcode, l]) + p
    return bytes([opcode, 126, (l >> 8) & 0xFF, l & 0xFF]) + p


def unmask_ws_payload(mask_key, masked_payload):
    """Unmasks RFC-6455 client-to-server WebSocket payload bytes."""
    if not mask_key or len(mask_key) != 4:
        return masked_payload
    out = bytearray(len(masked_payload))
    for i in range(len(masked_payload)):
        out[i] = masked_payload[i] ^ mask_key[i & 3]
    return bytes(out)


async def read_ws_client_frame(reader, max_len=512):
    """
    RFC-6455 compliant client frame reader:
    always drains the 4-byte mask even when payload length is 0 (fixes masked
    empty Ping/Close desync), supports 16-bit extended length (plen == 126),
    and returns (opcode, unmasked_payload) or (None, b'') on EOF/overflow.
    """
    hdr = await reader.read(2)
    if not hdr or len(hdr) < 2:
        return None, b""
    opcode = hdr[0] & 0x0F
    masked = bool(hdr[1] & 0x80)
    plen = hdr[1] & 0x7F
    if plen == 126:
        ext = await reader.read(2)
        if not ext or len(ext) < 2:
            return None, b""
        plen = (ext[0] << 8) | ext[1]
    elif plen == 127:
        return None, b""
    if plen > max_len:
        return None, b""
    mask_key = b""
    if masked:
        mask_key = await reader.read(4)
        if not mask_key or len(mask_key) < 4:
            return None, b""
    payload = b""
    if plen > 0:
        payload = await reader.read(plen)
        if not payload or len(payload) < plen:
            return None, b""
    if masked:
        payload = unmask_ws_payload(mask_key, payload)
    return opcode, payload


async def send_html(writer):
    writer.write(
        b"HTTP/1.1 200 OK\r\n"
        b"Content-Type: text/html; charset=utf-8\r\n"
        b"Cache-Control: no-store\r\n"
        b"Connection: close\r\n\r\n"
    )
    await writer.drain()
    try:
        with open("index.html", "rb") as f:
            while True:
                chunk = f.read(1024)
                if not chunk:
                    break
                writer.write(chunk)
                await writer.drain()
    except OSError:
        writer.write(b"<h1>index.html bulunamadi</h1>")
        await writer.drain()


async def handle_port80(reader, writer):
    try:
        req = await asyncio.wait_for(reader.read(1024), 1.5)
        if not req:
            return
        first_line = req.split(b"\r\n", 1)[0]

        # Fast-path /favicon.ico so browser doesn't re-stream 15 KB HTML
        if b"GET /favicon.ico" in first_line:
            writer.write(b"HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n")
            await writer.drain()
            return

        # Live JSON health endpoint for diagnostics & external bridges
        if b"GET /api/status" in first_line:
            t_alive = throttle_ts_ms > 0 and time.ticks_diff(time.ticks_ms(), throttle_ts_ms) < 2500
            body = ujson.dumps({
                "ok": sensor_hazir,
                "angle": round(helm_filter.angle, 1),
                "speed": round(helm_filter.speed, 1),
                "throttle": round(throttle_pct, 1) if t_alive else 50.0,
                "throttle_ok": t_alive,
                "clients": len(ws_clients),
                "werr_energy": round(werr_energy, 3),
            })
            writer.write(
                ("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                 "Access-Control-Allow-Origin: *\r\nConnection: close\r\n\r\n" + body).encode()
            )
            await writer.drain()
            return

        # Zero-angle helm recenter endpoint for UI & external bridges
        if b"GET /api/recenter" in first_line or b"POST /api/recenter" in first_line:
            helm_filter.angle = 0.0
            body = ujson.dumps({"ok": True, "angle": 0.0})
            writer.write(
                ("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                 "Access-Control-Allow-Origin: *\r\nConnection: close\r\n\r\n" + body).encode()
            )
            await writer.drain()
            return

        # Captive Portal probe redirect (Apple / Google / Windows)
        req_low = req.lower()
        if b"host: 192.168.4.1" not in req_low:
            writer.write(
                b"HTTP/1.1 302 Found\r\n"
                b"Location: http://192.168.4.1/\r\n"
                b"Cache-Control: no-cache\r\n"
                b"Connection: close\r\n\r\n"
            )
            await writer.drain()
        else:
            await send_html(writer)
    except Exception:
        pass
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


async def handle_port8080(reader, writer):
    """Handles WebSocket registration & monitors client Close/Ping frames."""
    registered = False
    try:
        req = await asyncio.wait_for(reader.read(1024), 2.0)
        if not req:
            return
        if b"upgrade: websocket" in req.lower():
            if len(ws_clients) >= MAX_WS_CLIENTS:
                writer.write(b"HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\n\r\n")
                await writer.drain()
                return
            hs = ws_handshake(req)
            if hs:
                writer.write(hs.encode())
                await writer.drain()
                ws_clients.add(writer)
                registered = True
                # Keep connection alive while handling Close (0x8), Ping (0x9), and Text (0x1)
                while True:
                    opcode, payload = await read_ws_client_frame(reader)
                    if opcode is None or opcode == 0x08:  # EOF or Client Close frame
                        break
                    if opcode == 0x09:  # Client Ping -> Pong (echo unmasked payload)
                        writer.write(ws_frame(payload[:125], opcode=0x8A))
                        await asyncio.wait_for(writer.drain(), 0.5)
                    elif opcode == 0x01 and payload:
                        try:
                            cmd_obj = ujson.loads(payload.decode("utf-8"))
                            if isinstance(cmd_obj, dict) and cmd_obj.get("cmd") == "recenter":
                                helm_filter.angle = 0.0
                        except Exception:
                            pass
        else:
            await send_html(writer)
    except Exception:
        pass
    finally:
        if registered:
            ws_clients.discard(writer)
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


async def ws_broadcaster():
    """Single 30 Hz broadcaster (zero per-client serialization overhead)."""
    tick = 0
    while True:
        if ws_clients:
            now = time.ticks_ms()
            t_alive = throttle_ts_ms > 0 and time.ticks_diff(now, throttle_ts_ms) < 2500
            payload = ujson.dumps({
                "angle": round(helm_filter.angle, 1),
                "speed": round(helm_filter.speed, 1),
                "throttle": round(throttle_pct, 1) if t_alive else 50.0,
                "rev": throttle_rev if t_alive else False,
                "ok": sensor_hazir,
                "throttle_ok": t_alive,
                "werr_energy": round(werr_energy, 3),
            })
            frame = ws_frame(payload)
            dead = []
            for w in list(ws_clients):
                try:
                    w.write(frame)
                    await asyncio.wait_for(w.drain(), 0.6)
                except Exception:
                    dead.append(w)
            for w in dead:
                ws_clients.discard(w)
                try:
                    w.close()
                except Exception:
                    pass

        tick += 1
        if tick >= 150:  # Every ~5 seconds reclaim MicroPython heap
            gc.collect()
            tick = 0

        await asyncio.sleep_ms(33)


# --- 6. GYRO + WERR REFLEX TASK (50 Hz) ---
async def gyro_task():
    global sensor_hazir, werr_energy
    last = time.ticks_ms()
    werr_div = 0

    while True:
        if not sensor_hazir:
            await sensor_baslat()
            last = time.ticks_ms()
            await asyncio.sleep_ms(400)
            continue

        now = time.ticks_ms()
        dt = time.ticks_diff(now, last) / 1000.0
        last = now

        try:
            ham_gz = oku_ham_z(mpu_addr)
            ang, spd = helm_filter.update(ham_gz, dt)

            # Run WERR 6x6 Polynomial Escape Kernel at 5 Hz for real-time stability energy
            werr_div += 1
            if werr_div >= 10:
                werr_div = 0
                _, _, werr_energy = evaluate_boundary_patch(
                    SEED_MARITIME_SAFETY,
                    ang / 180.0,
                    spd / 250.0,
                    res=6,
                    max_iter=18,
                )
        except OSError:
            sensor_hazir = False

        await asyncio.sleep_ms(20)


async def main():
    ap = network.WLAN(network.AP_IF)
    ap.active(True)
    ap.config(essid=AP_SSID, password=AP_PASS)
    while not ap.active():
        await asyncio.sleep_ms(100)

    asyncio.create_task(dns_server())
    asyncio.create_task(throttle_udp_server())
    asyncio.create_task(gyro_task())
    asyncio.create_task(ws_broadcaster())
    await asyncio.start_server(handle_port80, "0.0.0.0", 80)
    await asyncio.start_server(handle_port8080, "0.0.0.0", 8080)

    while True:
        await asyncio.sleep(10)


if __name__ == "__main__":
    asyncio.run(main())
