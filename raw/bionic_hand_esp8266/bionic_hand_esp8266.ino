/*
 * Biyonik El Robot Istemcisi (ESP8266 + 5 Servo)
 * Protokol: Rekreatif Hand Control WebSocket (REKREATIF_HAND_V1)
 * Adres   : wss://tcp.kodgelistirme.com/ws/hand
 *
 * Gerekli Kutuphaneler (Arduino IDE Library Manager):
 *  1) WebSockets (by Markus Sattler / Links2004)
 *  2) ArduinoJson (by Benoit Blanchon, v7.x)
 *  3) ESP8266 Board Core (v3.x) -> ESP8266WiFi & Servo dahili gelir.
 *
 * Onerilen Arduino IDE Ayarlari:
 *  - Board         : NodeMCU 1.0 (ESP-12E Module) veya LOLIN(WEMOS) D1 R2 & mini
 *  - CPU Frequency : 160 MHz  (BearSSL TLS el sikismasi ve akici servo icin onemli!)
 *  - Serial Monitor: 115200 baud


 Teşekkürler - Prenses Metin
 */

#include <Arduino.h>
#include <ESP8266WiFi.h>
#include <Servo.h>
#include <time.h>
#include <math.h>

#include <WebSocketsClient.h>
#include <ArduinoJson.h>

#include "config.h"
#include "certs.h"

// ============================================================================
// DURUM DEGISKENLERI
// ============================================================================
struct FingerState {
  float targetNorm;        // 0.0 (tam acik) .. 1.0 (tam kapali)
  float targetAngle;       // Hedef aci (derece)
  float currentAngle;      // Mevcut uygulanan aci (derece)
  uint16_t lastWrittenUs;  // Son yazilan PWM darbesi (us)
};

static Servo fingerServos[FINGER_COUNT];
static FingerState fingerStates[FINGER_COUNT];

static WebSocketsClient webSocket;
static BearSSL::X509List* trustAnchors = nullptr;

// Ag ve protokol oturum durumu
static bool wifiWasConnected = false;
static bool timeSynced = false;
static bool wsStarted = false;
static bool wsConnected = false;
static bool isRegistered = false;
static bool hasAppliedSequence = false;
static int64_t lastSequence = 0;

static unsigned long lastServoTickMs = 0;
static unsigned long lastDisconnectMs = 0;
static unsigned long lastNtpRetryMs = 0;
static bool safeOpenApplied = false;

// Parcali (fragmented) WebSocket metin mesajlarini birlestirme tamponu (max 4096 byte)
static char rxBuffer[MAX_WS_MESSAGE_SIZE + 1];
static size_t rxLen = 0;
static bool rxInProgress = false;
static bool rxOverflow = false;

// ============================================================================
// YARDIMCI FONKSIYONLAR: SERVO VE KALIBRASYON
// ============================================================================
static float normToAngle(uint8_t fingerIdx, float normVal) {
  const FingerConfig& cfg = FINGER_CONFIGS[fingerIdx];
  return cfg.openAngle + normVal * (cfg.closedAngle - cfg.openAngle);
}

static uint16_t angleToMicros(float angleDeg) {
  float clamped = constrain(angleDeg, 0.0f, 180.0f);
  float us = static_cast<float>(SERVO_MIN_US) + (clamped / 180.0f) * static_cast<float>(SERVO_MAX_US - SERVO_MIN_US);
  return static_cast<uint16_t>(lroundf(us));
}

static int8_t findFingerIndex(const char* name) {
  if (!name) return -1;
  for (uint8_t i = 0; i < FINGER_COUNT; ++i) {
    if (strcmp(FINGER_CONFIGS[i].name, name) == 0) {
      return static_cast<int8_t>(i);
    }
  }
  return -1;
}

static void initServos() {
  for (uint8_t i = 0; i < FINGER_COUNT; ++i) {
    float startAngle = FINGER_CONFIGS[i].openAngle;
    uint16_t startUs = angleToMicros(startAngle);

    fingerStates[i].targetNorm = 0.0f;
    fingerStates[i].targetAngle = startAngle;
    fingerStates[i].currentAngle = startAngle;
    fingerStates[i].lastWrittenUs = startUs;

    // attach() oncesi baslangic pozisyonunu yazmak ani sicramayi onler
    fingerServos[i].writeMicroseconds(startUs);
    fingerServos[i].attach(FINGER_CONFIGS[i].pin, SERVO_MIN_US, SERVO_MAX_US);
  }
  Serial.println(F("[SERVO] 5 servo acik (0.0) pozisyonda baslatildi."));
}

static void setAllFingersSafeOpen() {
  for (uint8_t i = 0; i < FINGER_COUNT; ++i) {
    fingerStates[i].targetNorm = 0.0f;
    fingerStates[i].targetAngle = FINGER_CONFIGS[i].openAngle;
  }
}

// Ag dongusunden bagimsiz, bloklamayan, hiz-sinirli (slew-rate) servo kontrolu
static void updateServos() {
  unsigned long now = millis();
  if (now - lastServoTickMs < SERVO_TICK_MS) {
    return;
  }
  lastServoTickMs = now;

  // Opsiyonel: baglanti uzun sure kopuk kalirsa eli guvenli acik konuma al
  if (SAFE_OPEN_ON_DISCONNECT && !wsConnected && !safeOpenApplied && lastDisconnectMs > 0 && (now - lastDisconnectMs >= DISCONNECT_SAFE_MS)) {
    Serial.println(F("[GUVENLIK] Baglanti zaman asimi -> el acik pozisyona aliniyor."));
    setAllFingersSafeOpen();
    safeOpenApplied = true;
  }

  for (uint8_t i = 0; i < FINGER_COUNT; ++i) {
    FingerState& st = fingerStates[i];
    float diff = st.targetAngle - st.currentAngle;

    if (fabsf(diff) <= 0.05f) {
      st.currentAngle = st.targetAngle;
    } else if (diff > MAX_STEP_DEG_PER_TICK) {
      st.currentAngle += MAX_STEP_DEG_PER_TICK;
    } else if (diff < -MAX_STEP_DEG_PER_TICK) {
      st.currentAngle -= MAX_STEP_DEG_PER_TICK;
    } else {
      st.currentAngle = st.targetAngle;
    }

    uint16_t targetUs = angleToMicros(st.currentAngle);
    if (targetUs != st.lastWrittenUs) {
      fingerServos[i].writeMicroseconds(targetUs);
      st.lastWrittenUs = targetUs;
    }
  }
}

// ============================================================================
// FRAGMENT (PARCALI MESAJ) BIRLESTIRME
// ============================================================================
static void resetFragmentBuffer() {
  rxLen = 0;
  rxInProgress = false;
  rxOverflow = false;
}

static void appendFragment(const uint8_t* payload, size_t length) {
  if (rxOverflow || length == 0) {
    return;
  }
  if (rxLen + length > MAX_WS_MESSAGE_SIZE) {
    rxOverflow = true;
    return;
  }
  memcpy(rxBuffer + rxLen, payload, length);
  rxLen += length;
}

// ============================================================================
// PROTOKOL ISLEYICISI (REKREATIF_HAND_V1)
// ============================================================================
static void sendRegisterMessage(const char* markerToUse) {
  JsonDocument doc;
  doc["type"] = "register";
  doc["role"] = "robot";
  doc["marker"] = markerToUse;

  String out;
  serializeJson(doc, out);

  if (webSocket.sendTXT(out)) {
    Serial.print(F("[WS] register gonderildi: "));
    Serial.println(out);
  } else {
    Serial.println(F("[WS] HATA: register gonderilemedi!"));
  }
}

static void handleHandMotion(const JsonDocument& doc) {
  // 1) Marker dogrulamasi
  const char* marker = doc["marker"] | "";
  if (strcmp(marker, WS_MARKER) != 0) {
    Serial.printf("[WS] UYARI: Gecersiz marker ('%s'), hand-motion yoksayildi.\n", marker);
    return;
  }

  // 2) Sequence kontrolu (0 = snapshot, >=1 = web hareketi)
  if (ENABLE_SEQUENCE_FILTER && doc["sequence"].is<int64_t>()) {
    int64_t seq = doc["sequence"].as<int64_t>();
    if (seq < 0) {
      Serial.println(F("[WS] UYARI: Negatif sequence yoksayildi."));
      return;
    }

    if (seq == 0) {
      // Snapshot her zaman kabul edilir ve oturum sayacini sifirlar
      lastSequence = 0;
      hasAppliedSequence = true;
    } else {
      if (hasAppliedSequence && lastSequence > 0 && seq <= lastSequence) {
        // Ayni oturumda eski veya tekrar eden paket
        return;
      }
      lastSequence = seq;
      hasAppliedSequence = true;
    }
  }

  // 3) fingers nesnesini dogrula - yalnizca gelen parmaklari guncelle!
  if (!doc["fingers"].is<JsonObjectConst>()) {
    Serial.println(F("[WS] UYARI: hand-motion icinde gecerli 'fingers' nesnesi yok."));
    return;
  }

  JsonObjectConst fingers = doc["fingers"].as<JsonObjectConst>();
  bool anyUpdated = false;

  for (JsonPairConst kv : fingers) {
    const char* fingerName = kv.key().c_str();
    int8_t idx = findFingerIndex(fingerName);
    if (idx < 0) {
      Serial.printf("[WS] UYARI: Bilinmeyen parmak adi: '%s'\n", fingerName);
      continue;
    }

    JsonVariantConst val = kv.value();
    if (!val.is<float>()) {
      Serial.printf("[WS] UYARI: '%s' sayisal degil, yoksayildi.\n", fingerName);
      continue;
    }

    float normVal = val.as<float>();
    if (!isfinite(normVal) || normVal < 0.0f || normVal > 1.0f) {
      Serial.printf("[WS] UYARI: '%s' 0..1 araligi disinda (%.4f), yoksayildi.\n",
                    fingerName, normVal);
      continue;
    }

    fingerStates[idx].targetNorm = normVal;
    fingerStates[idx].targetAngle = normToAngle(static_cast<uint8_t>(idx), normVal);
    anyUpdated = true;
  }

  if (LOG_HAND_MOTION && anyUpdated) {
    long seqLog = doc["sequence"].is<long>() ? doc["sequence"].as<long>() : -1;
    Serial.printf("[HAREKET] seq=%ld | T:%.2f I:%.2f M:%.2f R:%.2f L:%.2f\n",
                  seqLog,
                  fingerStates[0].targetNorm,
                  fingerStates[1].targetNorm,
                  fingerStates[2].targetNorm,
                  fingerStates[3].targetNorm,
                  fingerStates[4].targetNorm);
  }
}

static void handleJsonMessage(const char* payload, size_t length) {
  JsonDocument doc;
  DeserializationError err = deserializeJson(doc, payload, length);
  if (err) {
    Serial.printf("[JSON] Ayristirma hatasi: %s\n", err.c_str());
    return;
  }

  const char* type = doc["type"] | "";

  if (strcmp(type, "hello") == 0) {
    const char* serverMarker = doc["marker"] | "";
    Serial.printf("[WS] hello alindi (marker='%s')\n", serverMarker);

    if (strcmp(serverMarker, WS_MARKER) != 0) {
      Serial.printf("[WS] HATA: Sunucu marker ('%s') ile config.h WS_MARKER ('%s') uyusmuyor!\n",
                    serverMarker, WS_MARKER);
      Serial.println(F("[WS] config.h icindeki WS_MARKER degerini guncelleyin."));
      return;
    }

    sendRegisterMessage(serverMarker);
    return;
  }

  if (strcmp(type, "registered") == 0) {
    isRegistered = true;
    int webClients = doc["status"]["webClients"] | -1;
    int robotClients = doc["status"]["robotClients"] | -1;
    Serial.printf("[WS] Robot kaydi BASARILI | webClients=%d, robotClients=%d | FreeHeap=%u\n",
                  webClients, robotClients, ESP.getFreeHeap());
    return;
  }

  if (strcmp(type, "hand-motion") == 0) {
    handleHandMotion(doc);
    return;
  }

  if (strcmp(type, "status") == 0) {
    JsonObjectConst st = doc["status"].is<JsonObjectConst>()
                           ? doc["status"].as<JsonObjectConst>()
                           : doc.as<JsonObjectConst>();
    int webClients = st["webClients"] | -1;
    int robotClients = st["robotClients"] | -1;
    Serial.printf("[WS] Durum -> webClients=%d, robotClients=%d\n", webClients, robotClients);

    // Web istemcisi tamamen ayrildiysa yeni baglanacak web oturumunun sequence=1'i kabul edilsin
    if (webClients == 0) {
      lastSequence = 0;
    }
    return;
  }

  if (strcmp(type, "error") == 0) {
    Serial.print(F("[WS] SUNUCU HATASI: "));
    Serial.println(payload);

    // Kayit asamasinda hata geldiyse temiz yeniden baglanti icin kapat
    if (!isRegistered) {
      webSocket.disconnect();
    }
    return;
  }

  Serial.printf("[WS] Bilinmeyen mesaj turu: '%s'\n", type);
}

// ============================================================================
// WEBSOCKET OLAY GERI CAGIRIMI
// ============================================================================
static void onWebSocketEvent(WStype_t type, uint8_t* payload, size_t length) {
  switch (type) {
    case WStype_DISCONNECTED:
      wsConnected = false;
      isRegistered = false;
      hasAppliedSequence = false;
      lastSequence = 0;
      lastDisconnectMs = millis();
      safeOpenApplied = false;
      resetFragmentBuffer();
      Serial.println(F("[WS] Baglanti kesildi. Yeniden baglanilacak..."));
      break;

    case WStype_CONNECTED:
      wsConnected = true;
      isRegistered = false;
      hasAppliedSequence = false;
      lastSequence = 0;
      safeOpenApplied = false;
      resetFragmentBuffer();
      Serial.printf("[WS] Baglandi: wss://%s:%u%s (hello bekleniyor...)\n",
                    WS_HOST, WS_PORT, WS_PATH);
      break;

    case WStype_TEXT:
      if (length > MAX_WS_MESSAGE_SIZE) {
        Serial.printf("[WS] UYARI: Mesaj 4096 byte sinirini asti (%u byte), yoksayildi.\n",
                      static_cast<unsigned>(length));
        break;
      }
      memcpy(rxBuffer, payload, length);
      rxBuffer[length] = '\0';
      handleJsonMessage(rxBuffer, length);
      break;

    case WStype_FRAGMENT_TEXT_START:
      resetFragmentBuffer();
      rxInProgress = true;
      appendFragment(payload, length);
      break;

    case WStype_FRAGMENT:
      if (rxInProgress) {
        appendFragment(payload, length);
      }
      break;

    case WStype_FRAGMENT_FIN:
      if (rxInProgress) {
        appendFragment(payload, length);
        if (!rxOverflow) {
          rxBuffer[rxLen] = '\0';
          handleJsonMessage(rxBuffer, rxLen);
        } else {
          Serial.println(F("[WS] UYARI: Parcali mesaj 4096 byte sinirini asti, yoksayildi."));
        }
        resetFragmentBuffer();
      }
      break;

    case WStype_ERROR:
      Serial.println(F("[WS] WebSocket tasima/TLS hatasi!"));
      break;

    case WStype_PING:
    case WStype_PONG:
    case WStype_BIN:
    case WStype_FRAGMENT_BIN_START:
    default:
      break;
  }
}

// ============================================================================
// WI-FI, NTP VE WSS BASLATMA
// ============================================================================
static bool syncClockWithNTP(unsigned long timeoutMs) {
  if (time(nullptr) > 1700000000) {
    return true;
  }

  Serial.print(F("[NTP] Saat senkronize ediliyor (TLS sertifika dogrulamasi icin)"));
  configTime(0, 0, "pool.ntp.org", "time.nist.gov", "time.google.com");

  unsigned long startMs = millis();
  while (time(nullptr) < 1700000000 && (millis() - startMs) < timeoutMs) {
    updateServos();
    delay(100);
    Serial.print('.');
  }
  Serial.println();

  time_t now = time(nullptr);
  if (now > 1700000000) {
    Serial.printf("[NTP] Saat guncellendi (UTC epoch: %ld)\n", static_cast<long>(now));
    return true;
  }

  Serial.println(F("[NTP] UYARI: Saat henuz alinamadi, tekrar denenecek."));
  return false;
}

static void startWebSocketClient() {
  if (wsStarted) {
    return;
  }

  if (!trustAnchors) {
    trustAnchors = new BearSSL::X509List(ROOT_CA_CERTS);
  }

  // Not: 5. parametre "" (bos protokol) olmalidir; varsayilan "arduino" alt-protokolu
  // standart WebSocket sunucularinda el sikisma sorununa yol acabilir.
  webSocket.beginSslWithCA(WS_HOST, WS_PORT, WS_PATH, trustAnchors, "");
  webSocket.onEvent(onWebSocketEvent);
  webSocket.setReconnectInterval(WS_RECONNECT_MS);
  webSocket.enableHeartbeat(WS_PING_INTERVAL_MS, WS_PONG_TIMEOUT_MS, WS_DISCONNECT_MISSES);

  wsStarted = true;
  Serial.printf("[WS] WSS istemcisi baslatildi (FreeHeap=%u byte)\n",
                static_cast<unsigned>(ESP.getFreeHeap()));
}

// ============================================================================
// SETUP VE LOOP
// ============================================================================
void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println();
  Serial.println(F("================================================"));
  Serial.println(F("  BIYONIK EL ROBOT ISTEMCISI (ESP8266 / 5 SERVO)"));
  Serial.println(F("================================================"));
  Serial.printf("[SYS] CPU: %u MHz | FreeHeap: %u byte\n",
                static_cast<unsigned>(ESP.getCpuFreqMHz()),
                static_cast<unsigned>(ESP.getFreeHeap()));

  if (ESP.getCpuFreqMHz() < 160) {
    Serial.println(F("[SYS] IPUCU: Daha hizli TLS ve akici servo icin CPU Frequency=160 MHz secin."));
  }

  initServos();

  WiFi.mode(WIFI_STA);
  WiFi.setSleepMode(WIFI_NONE_SLEEP);  // Dusuk gecikme ve kopma onleme
  WiFi.setAutoReconnect(true);
  WiFi.persistent(false);
  WiFi.begin(WIFI_SSID, WIFI_PASS);

  Serial.printf("[WIFI] '%s' agina baglaniliyor", WIFI_SSID);
  unsigned long wifiStart = millis();
  while (WiFi.status() != WL_CONNECTED && (millis() - wifiStart) < 15000) {
    updateServos();
    delay(250);
    Serial.print('.');
  }
  Serial.println();

  if (WiFi.status() == WL_CONNECTED) {
    wifiWasConnected = true;
    Serial.printf("[WIFI] Baglandi! IP: %s | RSSI: %d dBm\n",
                  WiFi.localIP().toString().c_str(), WiFi.RSSI());
    timeSynced = syncClockWithNTP(12000);
    if (timeSynced) {
      startWebSocketClient();
    }
  } else {
    Serial.println(F("[WIFI] Ilk baglanti zaman asimina ugradi; arka planda yeniden denenecek."));
  }
}

void loop() {
  // 1) Motor kontrolu her zaman agdan bagimsiz ve bloklamadan calisir
  updateServos();

  // 2) Wi-Fi durum takibi
  bool wifiNow = (WiFi.status() == WL_CONNECTED);
  if (!wifiNow) {
    if (wifiWasConnected) {
      wifiWasConnected = false;
      Serial.println(F("[WIFI] Baglanti koptu! Yeniden baglanmasi bekleniyor..."));
      if (wsConnected) {
        webSocket.disconnect();
      }
    }
    return;
  }

  if (!wifiWasConnected) {
    wifiWasConnected = true;
    Serial.printf("[WIFI] Yeniden baglandi! IP: %s\n", WiFi.localIP().toString().c_str());
  }

  // 3) BearSSL sertifika tarih kontrolu icin saat senkron degilse tekrar dene
  if (!timeSynced) {
    if (millis() - lastNtpRetryMs >= 5000) {
      lastNtpRetryMs = millis();
      timeSynced = syncClockWithNTP(5000);
      if (timeSynced) {
        startWebSocketClient();
      }
    }
    return;
  }

  // 4) WebSocket ag dongusu
  if (!wsStarted) {
    startWebSocketClient();
  }
  webSocket.loop();
}
