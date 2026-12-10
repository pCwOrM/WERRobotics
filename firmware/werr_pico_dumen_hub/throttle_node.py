"""
throttle_node.py — Companion Wireless Throttle Lever (2nd Pico WH / ESP32)
==========================================================================
Connects to the main Dumen-Sim AP (192.168.4.1), reads a 10k potentiometer
or Hall-effect throttle lever on GP26 (ADC0) with a 9-sample median filter,
optional reverse toggle on GP15, and streams 25 Hz UDP packets to port 9000.

Wiring (Raspberry Pi Pico WH):
  - Potentiometer / Hall Out -> GP26 (Pin 31, ADC0)
  - Potentiometer VCC / GND  -> 3V3 (Pin 36) / GND (Pin 38)
  - Optional Reverse Switch  -> GP15 (Pin 20) to GND (Internal PULL_UP)
"""

import network
import socket
import time
import ujson
from machine import ADC, Pin

AP_SSID   = "Dumen-Sim"
AP_PASS   = "12345678"
HUB_IP    = "192.168.4.1"
HUB_PORT  = 9000

adc_lever = ADC(Pin(26))
rev_pin   = Pin(15, Pin.IN, Pin.PULL_UP)
led       = Pin("LED", Pin.OUT)


def read_median_pct():
    samples = []
    for _ in range(9):
        samples.append(adc_lever.read_u16())
        time.sleep_ms(2)
    samples.sort()
    raw = samples[4]
    # 3% deadband at ends for crisp idle (0%) and full-ahead (100%)
    pct = ((raw / 65535.0) - 0.03) / 0.94 * 100.0
    if pct < 0.0:
        return 0.0
    if pct > 100.0:
        return 100.0
    return round(pct, 1)


def connect_wifi():
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    if not wlan.isconnected():
        wlan.connect(AP_SSID, AP_PASS)
        for _ in range(40):
            if wlan.isconnected():
                break
            led.toggle()
            time.sleep_ms(250)
    led.value(1 if wlan.isconnected() else 0)
    return wlan


def run():
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    wlan = connect_wifi()

    while True:
        if not wlan.isconnected():
            wlan = connect_wifi()
            time.sleep_ms(500)
            continue

        pkt = ujson.dumps({
            "throttle": read_median_pct(),
            "rev": (rev_pin.value() == 0),
        })
        try:
            udp.sendto(pkt.encode("utf-8"), (HUB_IP, HUB_PORT))
        except OSError:
            pass

        time.sleep_ms(40)  # 25 Hz


if __name__ == "__main__":
    run()
