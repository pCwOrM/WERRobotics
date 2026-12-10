import network
import socket
import time
import ustruct
import ujson
import uasyncio as asyncio
import uhashlib
import ubinascii
from machine import SoftI2C, Pin

# --- 1. WI-FI ACCESS POINT AYARLARI ---
AP_SSID = "Dumen-Sim"
AP_PASS = "12345678"

# --- 2. SENSÖR AYARLARI (SDA = GP20, SCL = GP21) ---
i2c = SoftI2C(scl=Pin(21), sda=Pin(20), freq=100000)
mpu_addr = None
offset = 0.0
sensor_hazir = False
current_angle = 0.0
current_speed = 0.0

def oku_ham_z(adres):
    data = i2c.readfrom_mem(adres, 0x47, 2)
    return ustruct.unpack('>h', data)[0] / 131.0

def sensor_baslat():
    global mpu_addr, offset, sensor_hazir, current_angle
    bulunanlar = i2c.scan()
    for aday in (0x68, 0x69):
        if aday in bulunanlar:
            try:
                i2c.writeto_mem(aday, 0x6B, bytes([0]))
                time.sleep_ms(100)

                ornekler = []
                for _ in range(40):
                    ornekler.append(oku_ham_z(aday))
                    time.sleep_ms(15)

                if max(ornekler) - min(ornekler) > 3.0:
                    return False

                mpu_addr = aday
                offset = sum(ornekler) / len(ornekler)
                current_angle = 0.0
                sensor_hazir = True
                return True
            except OSError:
                pass
    sensor_hazir = False
    return False

# --- 3. AKILLI CAPTIVE PORTAL DNS SUNUCUSU (PORT 53) ---
async def dns_server():
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.setblocking(False)
    udp.bind(('0.0.0.0', 53))
    ip_bytes = bytes([192, 168, 4, 1])

    while True:
        try:
            data, addr = udp.recvfrom(512)
            if len(data) > 16:
                tid = data[:2]
                qdcount = data[4:6]
                query = data[12:]
                # Sorgu türünü (QTYPE) bul (IPv4 A kaydı = \x00\x01)
                qtype = query[-4:-2]
                if qtype == b'\x00\x01':
                    flags = b'\x81\x80'
                    answer = b'\xc0\x0c\x00\x01\x00\x01\x00\x00\x00\x3c\x00\x04' + ip_bytes
                    udp.sendto(tid + flags + qdcount + qdcount + b'\x00\x00\x00\x00' + query + answer, addr)
                else:
                    # IPv6 (AAAA) veya HTTPS sorgularına boş yanıt dön ki cihaz IPv4'e geçsin
                    flags = b'\x81\x80'
                    udp.sendto(tid + flags + qdcount + b'\x00\x00\x00\x00\x00\x00' + query, addr)
        except OSError:
            await asyncio.sleep_ms(15)

# --- 4. WEBSOCKET VE HTTP SUNUCUSU ---
def ws_handshake(req):
    for line in req.split(b"\r\n"):
        if line.lower().startswith(b"sec-websocket-key:"):
            key = line.split(b":")[1].strip()
            sha1 = uhashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest()
            acc = ubinascii.b2a_base64(sha1).decode().strip()
            return (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {acc}\r\n\r\n"
            )
    return None

def ws_frame(text):
    p = text.encode('utf-8')
    l = len(p)
    return (bytes([0x81, l]) if l <= 125 else bytes([0x81, 126, (l >> 8) & 0xFF, l & 0xFF])) + p

async def send_html(writer):
    writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n")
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

# Port 80: Captive Portal yönlendirmesi ve doğrudan arayüz sunumu
async def handle_port80(reader, writer):
    try:
        req = await reader.read(1024)
        if req:
            # Cihaz apple.com / gstatic.com gibi bir test adresine soruyorsa 192.168.4.1'e yönlendir
            if b"Host: 192.168.4.1" not in req and b"host: 192.168.4.1" not in req:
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

# Port 8080: WebSocket canlı sensör veri akışı
async def handle_port8080(reader, writer):
    try:
        req = await reader.read(1024)
        if not req:
            return
        if b"Upgrade: websocket" in req or b"upgrade: websocket" in req:
            hs = ws_handshake(req)
            if hs:
                writer.write(hs.encode())
                await writer.drain()
                while True:
                    payload = ujson.dumps({
                        "angle": round(current_angle, 1),
                        "speed": round(current_speed, 1)
                    })
                    writer.write(ws_frame(payload))
                    await writer.drain()
                    await asyncio.sleep_ms(33)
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

# --- 5. KAYMASIZ SENSÖR OKUMA GÖREVİ ---
async def gyro_task():
    global current_angle, current_speed, sensor_hazir, offset
    last = time.ticks_ms()

    while True:
        if not sensor_hazir:
            sensor_baslat()
            last = time.ticks_ms()
            await asyncio.sleep(0.5)
            continue

        now = time.ticks_ms()
        dt = min(time.ticks_diff(now, last) / 1000.0, 0.1)
        last = now

        try:
            ham_gz = oku_ham_z(mpu_addr)
            gz = ham_gz - offset

            if abs(gz) > 2.5:
                current_speed = gz
                current_angle += gz * dt
            else:
                current_speed = 0.0
                offset = (offset * 0.95) + (ham_gz * 0.05)
        except OSError:
            sensor_hazir = False

        await asyncio.sleep_ms(20)

async def main():
    ap = network.WLAN(network.AP_IF)
    ap.active(True)
    ap.config(essid=AP_SSID, password=AP_PASS)
    while not ap.active():
        await asyncio.sleep(0.1)

    asyncio.create_task(dns_server())
    asyncio.create_task(gyro_task())
    await asyncio.start_server(handle_port80, "0.0.0.0", 80)
    await asyncio.start_server(handle_port8080, "0.0.0.0", 8080)

    while True:
        await asyncio.sleep(10)

asyncio.run(main())
