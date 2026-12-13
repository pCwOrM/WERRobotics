#pragma once

#include <Arduino.h>

// ============================================================================
// WI-FI AYARLARI (Kendi ag bilgilerinizle degistirin)
// ============================================================================
static const char* WIFI_SSID = "YOUR_WIFI_SSID";
static const char* WIFI_PASS = "YOUR_WIFI_PASSWORD";

// ============================================================================
// WEBSOCKET SUNUCU AYARLARI (Dokumana gore: wss://tcp.kodgelistirme.com/ws/hand)
// ============================================================================
static const char* WS_HOST   = "tcp.kodgelistirme.com";
static const uint16_t WS_PORT = 443;
static const char* WS_PATH   = "/ws/hand";
static const char* WS_MARKER = "REKREATIF_HAND_V1";

// ============================================================================
// PROTOKOL VE BAGLANTI AYARLARI
// ============================================================================
static constexpr size_t MAX_WS_MESSAGE_SIZE       = 4096;  // API maksimum metin boyutu
static constexpr unsigned long WS_RECONNECT_MS    = 3000;  // Kopunca yeniden baglanma suresi
static constexpr uint32_t WS_PING_INTERVAL_MS     = 15000; // Heartbeat ping araligi
static constexpr uint32_t WS_PONG_TIMEOUT_MS      = 3000;  // Pong bekleme suresi
static constexpr uint8_t  WS_DISCONNECT_MISSES    = 2;     // Kac cevapsiz ping'de kopuk sayilsin
static constexpr bool     ENABLE_SEQUENCE_FILTER  = true;  // Eski/tekrar sequence filtreleme
static constexpr bool     LOG_HAND_MOTION         = true;  // Test sonrasi daha dusuk gecikme icin false yapabilirsiniz

// ============================================================================
// SERVO VE HAREKET GUVENLIK AYARLARI
// ============================================================================
static constexpr uint8_t  FINGER_COUNT            = 5;
static constexpr uint16_t SERVO_MIN_US            = 544;   // Standart servo min darbe (us)
static constexpr uint16_t SERVO_MAX_US            = 2400;  // Standart servo max darbe (us)
static constexpr unsigned long SERVO_TICK_MS      = 20;    // 50 Hz servo guncelleme dongusu
static constexpr float    MAX_STEP_DEG_PER_TICK   = 6.0f;  // 20ms'de max aci degisimi (ani akim/darbe korumasi)
                                                           // Daha hizli tepki icin artirabilirsiniz (orn. 15.0f veya 180.0f)

// Baglanti uzun sure kopuk kalirsa eli guvenli acik pozisyona (0.0) getirsin mi?
static constexpr bool     SAFE_OPEN_ON_DISCONNECT = false;
static constexpr unsigned long DISCONNECT_SAFE_MS = 10000;

// ============================================================================
// PARMAK PIN VE KALIBRASYON TABLOSU (ESP8266 NodeMCU / Wemos D1 Mini)
// ============================================================================
// Guvenli pinler: D1 (GPIO5), D2 (GPIO4), D5 (GPIO14), D6 (GPIO12), D7 (GPIO13)
// D0, D3, D4, D8 boot/strapping pinleri oldugu icin servo baglantisinda KULLANMAYIN.
//
// Her parmak icin:
//   openAngle   : Web'den 0.0 geldiginde (tam acik) gidilecek derece
//   closedAngle : Web'den 1.0 geldiginde (tam kapali) gidilecek derece
// Bir motor ters calisiyorsa sadece openAngle ve closedAngle degerlerini yer degistirin.
// Ornek: ters bagli servo icin { "thumb", D1, 170.0f, 10.0f }
struct FingerConfig {
  const char* name;
  uint8_t     pin;
  float       openAngle;
  float       closedAngle;
};

// Generic ESP8266 Module secilirse D1..D7 makrolari icin GPIO karsiliklari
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
