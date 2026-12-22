#pragma once

#include <Arduino.h>

// ============================================================================
// WI-FI AYARLARI (Kendi ag bilgilerinizle degistirin - Sifre asla commit etmeyin)
// ============================================================================
static const char* WIFI_SSID = "YOUR_WIFI_SSID";
static const char* WIFI_PASS = "YOUR_WIFI_PASSWORD";

// ============================================================================
// WEBSOCKET SUNUCU AYARLARI (REKREATIF_HAND_V1 - BearSSL TLS veya Yerel LAN)
// ============================================================================
// Bulut (varsayilan): WS_USE_TLS = true,  WS_HOST = "tcp.kodgelistirme.com", WS_PORT = 443
// Yerel LAN backend : WS_USE_TLS = false, WS_HOST = "192.168.1.50",          WS_PORT = 8000
static constexpr bool WS_USE_TLS = true;
static const char* WS_HOST       = "tcp.kodgelistirme.com";
static const uint16_t WS_PORT    = 443;
static const char* WS_PATH       = "/ws/hand";
static const char* WS_MARKER     = "REKREATIF_HAND_V1";

// ============================================================================
// PROTOKOL VE BAGLANTI AYARLARI
// ============================================================================
static constexpr size_t MAX_WS_MESSAGE_SIZE       = 4096;  // API max metin boyutu
static constexpr unsigned long WS_RECONNECT_MS    = 3000;  // Kopunca yeniden baglanma
static constexpr uint32_t WS_PING_INTERVAL_MS     = 15000; // Heartbeat ping
static constexpr uint32_t WS_PONG_TIMEOUT_MS      = 3000;  // Pong zaman asimi
static constexpr uint8_t  WS_DISCONNECT_MISSES    = 2;     // Kopuk sayilma esigi
static constexpr bool     ENABLE_SEQUENCE_FILTER  = true;  // Eski/tekrar sequence reddi
static constexpr bool     LOG_HAND_MOTION         = true;  // Dusuk gecikme icin false yapilabilir

// ============================================================================
// WERR + WERRSOMA BIYOUYUMLU SERVO VE GUVENLIK AYARLARI (TR 2026/016633)
// ============================================================================
static constexpr uint8_t  FINGER_COUNT            = 5;
static constexpr uint16_t SERVO_MIN_US            = 544;   // Standart servo min darbe (us)
static constexpr uint16_t SERVO_MAX_US            = 2400;  // Standart servo max darbe (us)

// Anti-Brownout Faz Kademeli Sub-Tick (4 ms x 5 parmak = tam 20 ms / 50 Hz per finger)
// Her 4 ms alt-adimda YALNIZ 1 servo PWM guncellenir -> 5V ani akim darbesi >%40 duser!
static constexpr unsigned long SERVO_SUBTICK_MS   = 4;
static constexpr float    MAX_STEP_DEG_PER_TICK   = 8.5f;  // Ust hiz siniri (derece / 20ms)
static constexpr float    SERVO_DEADBAND_DEG      = 0.35f; // Mikro titreme / vızıltı sönümleyici

// WerrSoma GABAerjik Inhibisyon Sonumleme Katsayisi (%38.58 -> TR 2026/016633)
// Hedefe yaklasirken ve ani yon degisimlerinde disli siyirmasini onler.
// Her parmak 5x4 ms = 20 ms periyotla guncellendigi icin 40 ms refrakter pencere
// ani ters yon ping-pong komutlarinda tam 1 servo cevrimini mekanik koruma icin suzer.
static constexpr float    WERRSOMA_GABA_DAMPING   = 0.3858f;
static constexpr unsigned long WERRSOMA_REFRACT_MS = 40;   // 40 ms (2x20ms) biyofiziksel refrakter kapi

// Paper 16 Bounded-Basin Anomali / Tek-Kare Sicrama Kalkanı (TR 2026/020266)
// Tek karede (<45 ms) 0.72'den buyuk ani norm sicramasi ilk karede sonumlenir;
// bir sonraki karede surerse gercek yumruk komutu olarak tam uygulanir.
static constexpr float    GLITCH_JUMP_THRESHOLD   = 0.72f;
static constexpr unsigned long GLITCH_WINDOW_MS   = 45;

// Baglanti kopunca eli otomatik acik (0.0) konuma alsin mi?
// Varsayilan false: el kapaliyken baglanti kopsa veya sekme kapansa bile mevcut pozunu korur.
// Gozetimsiz fuar/sergi demolarinda guvenli acilis icin true yapabilirsiniz.
static constexpr bool     SAFE_OPEN_ON_DISCONNECT = false;
static constexpr unsigned long DISCONNECT_SAFE_MS = 8000;

// ============================================================================
// PARMAK PIN VE KALIBRASYON TABLOSU (ESP8266 NodeMCU / Wemos D1 Mini)
// ============================================================================
// Guvenli pinler: D1 (GPIO5), D2 (GPIO4), D5 (GPIO14), D6 (GPIO12), D7 (GPIO13)
// D0, D3, D4, D8 boot/strapping pinleri oldugu icin servo baglantisinda KULLANMAYIN.
struct FingerConfig {
  const char* name;
  uint8_t     pin;
  float       openAngle;
  float       closedAngle;
};

#ifndef D1
  #define D1 5
  #define D2 4
  #define D5 14
  #define D6 12
  #define D7 13
#endif

static const FingerConfig FINGER_CONFIGS[FINGER_COUNT] = {
  { "thumb",  D1,  10.0f, 170.0f },  // Basparmak     -> GPIO5  (D1)
  { "index",  D2,  10.0f, 170.0f },  // Isaret        -> GPIO4  (D2)
  { "middle", D5,  10.0f, 170.0f },  // Orta          -> GPIO14 (D5)
  { "ring",   D6,  10.0f, 170.0f },  // Yuzuk         -> GPIO12 (D6)
  { "little", D7,  10.0f, 170.0f }   // Serce         -> GPIO13 (D7)
};
