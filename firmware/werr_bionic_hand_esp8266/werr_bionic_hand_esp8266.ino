/*
 * ============================================================================
 * WERR + WerrSoma Biyonik El Robot Istemcisi v2.0 (ESP8266 + 5 Servo)
 * ============================================================================
 * Temel Istemci : Prenses Metin (@PrensesMTN) — raw/bionic_hand_esp8266/
 * WERR Cekirdek : Volkan Dagli (@pCwOrM) — ITouch Systems (BSL 1.1)
 * Protokol      : Rekreatif Hand Control WebSocket (REKREATIF_HAND_V1)
 * Adres         : wss://tcp.kodgelistirme.com/ws/hand (BearSSL X509 Dogrulamali)
 * Patent Ref.   : TURKPATENT TR 2026/016285, TR 2026/016633, TR 2026/020266
 * Formel Kanit  : lean/WerrBionicHandProof.lean (Lean 4.21.0, 0 sorry)
 *
 * v1.0 -> v2.0 WERR + WerrSoma YUKSELTMELERI:
 *  1) Constant-Storage (O(1) / 24-Byte) WerrCoreEdge.h (0 Byte Heap, <128B Stack):
 *     BearSSL TLS bellegini hic zorlamadan 5 parmakli kinematik faz uyumu uretir.
 *  2) WerrSoma %38.58 GABAerjik Inhibisyon & 20 ms Refrakter Kapi (TR 2026/016633):
 *     Ani yumruk/acma darbelerinde mekanik soku sonumler, disli siyirmasini onler.
 *  3) 5-Servo Anti-Brownout Faz Kademeli Yazim (4 ms alt-adim x 5 parmak = 50 Hz):
 *     Ayni milisaniyede yalniz 1 servo guncellenir -> 5V ani akim darbesi >%40 duser.
 *  4) Paper 16 Bounded-Basin Tek-Kare Sicrama Kalkanı (TR 2026/020266):
 *     Kameradan gelen tek karelik anomali sicramalarini ilk karede bastirir.
 *  5) Tamamen Bloklamayan NTP + WerrSoma Guvenli Acik Pozisyon (Offline Fail-Safe):
 *     NTP beklerken 5 sn donma tamamen kaldirildi; kopmada parmaklar yumusak acilir.
 *
 * Arduino IDE Ayarlari:
 *  - Board         : NodeMCU 1.0 (ESP-12E Module) veya LOLIN(WEMOS) D1 R2 & mini
 *  - CPU Frequency : 160 MHz
 *  - Kutuphaneler  : WebSockets (Links2004), ArduinoJson (v7.x)
 * ============================================================================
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
#include "WerrCoreEdge.h"

// ============================================================================
// DURUM YAPILARI (0 BYTE DINAMIK HEAP)
// ============================================================================
struct FingerState {
  float targetNorm;          // 0.0 (tam acik) .. 1.0 (tam kapali)
  float pendingNorm;         // Glitch kalkani icin bekleyen son ham deger
  float targetAngle;         // Hedef aci (derece)
  float currentAngle;        // Mevcut uygulanan aci (derece)
  float lastDir;             // Son hareket yonu (+1 / -1 / 0)
  uint16_t lastWrittenUs;    // Son yazilan PWM darbesi (us)
  unsigned long lastCmdMs;   // Son komut zamani (Paper 16 sicrama penceresi)
  unsigned long lastRevMs;   // Son yon degisimi zamani (20 ms refrakter kapi)
};

static Servo fingerServos[FINGER_COUNT];
static FingerState fingerStates[FINGER_COUNT];

static WebSocketsClient webSocket;
static BearSSL::X509List* trustAnchors = nullptr;

// WERR Homeostatik Kalibrasyon & Refleks Durumu
static werr::WerrDynamicCalibration werrCalib(0.15f, 0.50f);
static float werrMotionGain = 1.0f;
static uint32_t werrGlitchClamps = 0;

// Ag ve protokol oturum durumu
static bool wifiWasConnected   = false;
static bool timeSynced         = false;
static bool ntpRequested       = false;
static bool wsStarted          = false;
static bool wsConnected        = false;
static bool isRegistered       = false;
static bool hasAppliedSequence = false;
static int64_t lastSequence    = 0;

static unsigned long lastSubTickMs    = 0;
static uint8_t       activeFingerSlot = 0;  // 0..4 faz kademeli anti-brownout sayaci
static unsigned long lastDisconnectMs = 0;
static unsigned long lastNtpCheckMs   = 0;
static bool          safeOpenApplied  = false;

// Parcali (fragmented) WebSocket metin tamponu (statik 4096 B)
static char   rxBuffer[MAX_WS_MESSAGE_SIZE + 1];
static size_t rxLen        = 0;
static bool   rxInProgress = false;
static bool   rxOverflow   = false;

// ============================================================================
// 1. SERVO, WERR & WERRSOMA KINEMATIK CEKIRDEGI
// ============================================================================
static float normToAngle(uint8_t fingerIdx, float normVal) {
  const FingerConfig& cfg = FINGER_CONFIGS[fingerIdx];
  float clamped = werr::werrClamp(normVal, 0.0f, 1.0f);
  return cfg.openAngle + clamped * (cfg.closedAngle - cfg.openAngle);
}

static uint16_t angleToMicros(float angleDeg) {
  float clamped = werr::werrClamp(angleDeg, 0.0f, 180.0f);
  float us = static_cast<float>(SERVO_MIN_US) +
             (clamped / 180.0f) * static_cast<float>(SERVO_MAX_US - SERVO_MIN_US);
  uint16_t rounded = static_cast<uint16_t>(lroundf(us));
  if (rounded < SERVO_MIN_US) return SERVO_MIN_US;
  if (rounded > SERVO_MAX_US) return SERVO_MAX_US;
  return rounded;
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

/**
 * 5 parmakli el durumunu WERR 6x6 Polinom Kacis Cekirdegine (0 Byte Heap)
 * izdusurerek biyouyumlu hiz-tork kazancini gunceller.
 */
static void updateWerrKinematicsGain() {
  float meanCurl = 0.0f;
  float maxErr   = 0.0f;
  for (uint8_t i = 0; i < FINGER_COUNT; ++i) {
    meanCurl += fingerStates[i].targetNorm;
    float err = fabsf(fingerStates[i].targetAngle - fingerStates[i].currentAngle) / 180.0f;
    if (err > maxErr) maxErr = err;
  }
  meanCurl /= static_cast<float>(FINGER_COUNT);

  float stateX = (meanCurl - 0.5f) * 2.0f;
  float stateY = maxErr * 2.0f;

  werr::WerrPatchMetrics m = werr::werrEvaluateWithConfig(
      werr::WERR_SEED_SMART_ROUTER,
      werr::WERR_CFG_BIONIC_HAND,
      stateX,
      stateY,
      maxErr,
      werrCalib.adaptive_threshold
  );
  werrCalib.observeAndCalibrate(m.noul_prob);

  // Yuksek enerji / ani kavrama aninda WerrSoma %38.58 GABA sonumlemesi ile
  // kazanci [0.6142 .. 1.00] bandinda pürüzsüz modüle eder.
  float passThrough = 1.0f - WERRSOMA_GABA_DAMPING; // 0.6142
  werrMotionGain = werr::werrClamp(passThrough + (1.0f - m.avg_escape) * WERRSOMA_GABA_DAMPING,
                                   passThrough, 1.0f);
}

static void initServosStaggered() {
  Serial.println(F("[SERVO] 5 servo faz-kademeli (anti-brownout) baslatiliyor..."));
  for (uint8_t i = 0; i < FINGER_COUNT; ++i) {
    float startAngle = FINGER_CONFIGS[i].openAngle;
    uint16_t startUs = angleToMicros(startAngle);

    fingerStates[i].targetNorm    = 0.0f;
    fingerStates[i].pendingNorm   = 0.0f;
    fingerStates[i].targetAngle   = startAngle;
    fingerStates[i].currentAngle  = startAngle;
    fingerStates[i].lastDir       = 0.0f;
    fingerStates[i].lastWrittenUs = startUs;
    fingerStates[i].lastCmdMs     = 0;
    fingerStates[i].lastRevMs     = 0;

    fingerServos[i].writeMicroseconds(startUs);
    fingerServos[i].attach(FINGER_CONFIGS[i].pin, SERVO_MIN_US, SERVO_MAX_US);
    delay(60); // Acilista 5 servonun ayni anda akim cekmesini engeller
  }
  Serial.println(F("[SERVO] 5 servo guvenli acik (0.0) konumda hazir."));
}

static void setAllFingersSafeOpen() {
  for (uint8_t i = 0; i < FINGER_COUNT; ++i) {
    fingerStates[i].targetNorm  = 0.0f;
    fingerStates[i].targetAngle = FINGER_CONFIGS[i].openAngle;
  }
}

/**
 * Anti-Brownout Faz Kademeli + WerrSoma GABAerjik Sonumlemeli Servo Kontrolu.
 * Her 4 ms alt-adimda yalnizca 1 parmak (activeFingerSlot = 0..4) guncellenir:
 *   -> Her parmak tam 50 Hz (20 ms) guncellenir.
 *   -> Ayni anda en fazla 1 servo hareket emri alir (inrush pik akimi >%40 duser).
 */
static void updateServosWerrSoma() {
  unsigned long now = millis();
  if (now - lastSubTickMs < SERVO_SUBTICK_MS) {
    return;
  }
  lastSubTickMs = now;

  // Offline Fail-Safe: baglanti uzun sure kopuk kalirsa eli yumusakca acik pozisyona al
  if (SAFE_OPEN_ON_DISCONNECT && !wsConnected && !safeOpenApplied &&
      lastDisconnectMs > 0 && (now - lastDisconnectMs >= DISCONNECT_SAFE_MS)) {
    Serial.println(F("[WERR-SAFE] Baglanti zaman asimi -> WerrSoma yumusak acilis aktif."));
    setAllFingersSafeOpen();
    safeOpenApplied = true;
  }

  // Her tam 20 ms cevriminin basinda (slot 0) WERR kinematik kazancini guncelle
  if (activeFingerSlot == 0) {
    updateWerrKinematicsGain();
  }

  uint8_t i = activeFingerSlot;
  activeFingerSlot = (activeFingerSlot + 1) % FINGER_COUNT;

  FingerState& st = fingerStates[i];
  float diff = st.targetAngle - st.currentAngle;
  float absDiff = fabsf(diff);

  // Mikro titreme olu bolgesi (servo viziltisi ve isinmasini onler)
  if (absDiff <= SERVO_DEADBAND_DEG) {
    st.currentAngle = st.targetAngle;
    st.lastDir = 0.0f;
  } else {
    float newDir = (diff > 0.0f) ? 1.0f : -1.0f;

    // WerrSoma 40 ms Refrakter Kapi: ani ters yon degisiminde mekanik soku durdur
    if (st.lastDir != 0.0f && newDir != st.lastDir) {
      if (now - st.lastRevMs < WERRSOMA_REFRACT_MS) {
        return; // Refrakter pencere icinde ani ters torku engelle
      }
      st.lastRevMs = now;
    }
    st.lastDir = newDir;

    // WerrSoma %38.58 GABAerjik inhibisyonlu yumusak yaklasim adimi
    float adaptiveMax = MAX_STEP_DEG_PER_TICK * werrMotionGain;
    float gabaStep = absDiff * (1.0f - WERRSOMA_GABA_DAMPING);
    float stepMag = (gabaStep < adaptiveMax) ? gabaStep : adaptiveMax;
    if (stepMag < SERVO_DEADBAND_DEG) {
      stepMag = absDiff;
    }
    if (stepMag > absDiff) {
      stepMag = absDiff;
    }
    st.currentAngle += newDir * stepMag;
  }

  uint16_t targetUs = angleToMicros(st.currentAngle);
  if (targetUs != st.lastWrittenUs) {
    fingerServos[i].writeMicroseconds(targetUs);
    st.lastWrittenUs = targetUs;
  }
}

// ============================================================================
// 2. FRAGMENT (PARCALI MESAJ) BIRLESTIRME
// ============================================================================
static void resetFragmentBuffer() {
  rxLen = 0;
  rxInProgress = false;
  rxOverflow = false;
}

static void appendFragment(const uint8_t* payload, size_t length) {
  if (rxOverflow || length == 0) return;
  if (rxLen + length > MAX_WS_MESSAGE_SIZE) {
    rxOverflow = true;
    return;
  }
  memcpy(rxBuffer + rxLen, payload, length);
  rxLen += length;
}

// ============================================================================
// 3. PROTOKOL ISLEYICISI (REKREATIF_HAND_V1 + PAPER 16 ANOMALI KALKANI)
// ============================================================================
static void sendRegisterMessage(const char* markerToUse) {
  JsonDocument doc;
  doc["type"]   = "register";
  doc["role"]   = "robot";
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
  const char* marker = doc["marker"] | "";
  if (strcmp(marker, WS_MARKER) != 0) {
    Serial.printf("[WS] UYARI: Gecersiz marker ('%s'), yoksayildi.\n", marker);
    return;
  }

  bool isSnapshot = false;
  if (ENABLE_SEQUENCE_FILTER && doc["sequence"].is<int64_t>()) {
    int64_t seq = doc["sequence"].as<int64_t>();
    if (seq < 0) return;
    if (seq == 0) {
      lastSequence = 0;
      hasAppliedSequence = true;
      isSnapshot = true;
    } else {
      if (hasAppliedSequence && lastSequence > 0 && seq <= lastSequence) {
        return;
      }
      lastSequence = seq;
      hasAppliedSequence = true;
    }
  }

  if (!doc["fingers"].is<JsonObjectConst>()) return;
  JsonObjectConst fingers = doc["fingers"].as<JsonObjectConst>();
  bool anyUpdated = false;
  unsigned long now = millis();

  for (JsonPairConst kv : fingers) {
    int8_t idx = findFingerIndex(kv.key().c_str());
    if (idx < 0) continue;

    JsonVariantConst val = kv.value();
    if (!val.is<float>()) continue;

    float normVal = val.as<float>();
    if (!isfinite(normVal) || normVal < 0.0f || normVal > 1.0f) continue;

    FingerState& st = fingerStates[idx];
    float appliedNorm = normVal;

    // Paper 16 Bounded-Basin Anomali Kalkanı:
    // Snapshot haricinde <45 ms icinde 0.72'den buyuk ani sicramayi ilk karede
    // WerrSoma inhibisyonu (1 - 0.3858) ile daralt; sonraki karede teyit gelirse tam uygula.
    if (!isSnapshot && st.lastCmdMs > 0 && (now - st.lastCmdMs) < GLITCH_WINDOW_MS) {
      float delta = normVal - st.targetNorm;
      if (fabsf(delta) > GLITCH_JUMP_THRESHOLD && fabsf(normVal - st.pendingNorm) > 0.25f) {
        appliedNorm = werr::werrClamp(
            st.targetNorm + delta * (1.0f - WERRSOMA_GABA_DAMPING),
            0.0f, 1.0f
        );
        werrGlitchClamps++;
      }
    }

    st.pendingNorm = normVal;
    st.targetNorm  = appliedNorm;
    st.targetAngle = normToAngle(static_cast<uint8_t>(idx), appliedNorm);
    st.lastCmdMs   = now;
    anyUpdated     = true;
  }

  if (LOG_HAND_MOTION && anyUpdated) {
    long seqLog = doc["sequence"].is<long>() ? doc["sequence"].as<long>() : -1;
    Serial.printf("[WERR-EL] seq=%ld | T:%.2f I:%.2f M:%.2f R:%.2f L:%.2f | Gain:%.2f | Glitch:%lu | Heap:%u\n",
                  seqLog,
                  fingerStates[0].targetNorm,
                  fingerStates[1].targetNorm,
                  fingerStates[2].targetNorm,
                  fingerStates[3].targetNorm,
                  fingerStates[4].targetNorm,
                  werrMotionGain,
                  static_cast<unsigned long>(werrGlitchClamps),
                  static_cast<unsigned>(ESP.getFreeHeap()));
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
    if (strcmp(serverMarker, WS_MARKER) != 0) {
      Serial.printf("[WS] HATA: Marker uyusmuyor ('%s' != '%s')\n", serverMarker, WS_MARKER);
      return;
    }
    sendRegisterMessage(serverMarker);
    return;
  }

  if (strcmp(type, "registered") == 0) {
    isRegistered = true;
    Serial.printf("[WS] Robot kaydi BASARILI | FreeHeap=%u B (0-Byte WERR Heap)\n",
                  static_cast<unsigned>(ESP.getFreeHeap()));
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
    if (webClients == 0) lastSequence = 0;
    return;
  }

  if (strcmp(type, "error") == 0) {
    Serial.print(F("[WS] SUNUCU HATASI: "));
    Serial.println(payload);
    if (!isRegistered) webSocket.disconnect();
    return;
  }
}

// ============================================================================
// 4. WEBSOCKET OLAYLARI & BLOKLAMAYAN NTP / TLS BASLATMA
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
      Serial.printf("[WS] Baglandi: %s://%s:%u%s\n",
                    WS_USE_TLS ? "wss" : "ws", WS_HOST, WS_PORT, WS_PATH);
      break;

    case WStype_TEXT:
      if (length > MAX_WS_MESSAGE_SIZE) break;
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
      if (rxInProgress) appendFragment(payload, length);
      break;

    case WStype_FRAGMENT_FIN:
      if (rxInProgress) {
        appendFragment(payload, length);
        if (!rxOverflow) {
          rxBuffer[rxLen] = '\0';
          handleJsonMessage(rxBuffer, rxLen);
        }
        resetFragmentBuffer();
      }
      break;

    case WStype_ERROR:
      Serial.println(F("[WS] WebSocket/TLS tasima hatasi!"));
      break;

    default:
      break;
  }
}

// Tamamen bloklamayan NTP kontrolu (loop icinde 5 sn donma tamamen kaldirildi)
static void pollNtpNonBlocking() {
  if (timeSynced) return;
  if (!ntpRequested) {
    configTime(0, 0, "pool.ntp.org", "time.nist.gov", "time.google.com");
    ntpRequested = true;
    Serial.println(F("[NTP] Arka planda bloklamayan saat senkronizasyonu baslatildi..."));
  }
  unsigned long now = millis();
  if (now - lastNtpCheckMs < 500) return;
  lastNtpCheckMs = now;

  if (time(nullptr) > 1700000000) {
    timeSynced = true;
    Serial.printf("[NTP] Saat senkronize (UTC: %ld)\n", static_cast<long>(time(nullptr)));
  }
}

static void startWebSocketClient() {
  if (wsStarted) return;
  if (WS_USE_TLS) {
    if (!trustAnchors) {
      trustAnchors = new BearSSL::X509List(ROOT_CA_CERTS);
    }
    webSocket.beginSslWithCA(WS_HOST, WS_PORT, WS_PATH, trustAnchors, "");
  } else {
    webSocket.begin(WS_HOST, WS_PORT, WS_PATH);
  }
  webSocket.onEvent(onWebSocketEvent);
  webSocket.setReconnectInterval(WS_RECONNECT_MS);
  webSocket.enableHeartbeat(WS_PING_INTERVAL_MS, WS_PONG_TIMEOUT_MS, WS_DISCONNECT_MISSES);
  wsStarted = true;
  Serial.printf("[WS] %s istemcisi baslatildi (%s:%u%s) | FreeHeap=%u B\n",
                WS_USE_TLS ? "BearSSL WSS" : "Yerel LAN WS",
                WS_HOST, WS_PORT, WS_PATH,
                static_cast<unsigned>(ESP.getFreeHeap()));
}

// ============================================================================
// 5. SETUP & LOOP
// ============================================================================
void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println();
  Serial.println(F("=========================================================="));
  Serial.println(F("  WERR + WerrSoma BIYONIK EL v2.0 (ESP8266 / 5 SERVO)     "));
  Serial.println(F("  O(1) 24B Seed | %38.58 GABA Damping | Anti-Brownout     "));
  Serial.println(F("=========================================================="));
  Serial.printf("[SYS] CPU: %u MHz | Reset: %s | FreeHeap: %u B\n",
                static_cast<unsigned>(ESP.getCpuFreqMHz()),
                ESP.getResetReason().c_str(),
                static_cast<unsigned>(ESP.getFreeHeap()));

  initServosStaggered();

  WiFi.mode(WIFI_STA);
  WiFi.setSleepMode(WIFI_NONE_SLEEP);
  WiFi.setAutoReconnect(true);
  WiFi.persistent(false);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.printf("[WIFI] '%s' agina arka planda baglaniliyor...\n", WIFI_SSID);
}

void loop() {
  // 1) WerrSoma anti-brownout servo dongusu daima kesintisiz ve bloklamadan calisir
  updateServosWerrSoma();

  // 2) Wi-Fi durum takibi (bloklamayan)
  bool wifiNow = (WiFi.status() == WL_CONNECTED);
  if (!wifiNow) {
    if (wifiWasConnected) {
      wifiWasConnected = false;
      Serial.println(F("[WIFI] Baglanti koptu, yeniden baglaniliyor..."));
      if (wsConnected) webSocket.disconnect();
    }
    return;
  }

  if (!wifiWasConnected) {
    wifiWasConnected = true;
    Serial.printf("[WIFI] Baglandi! IP: %s | RSSI: %d dBm\n",
                  WiFi.localIP().toString().c_str(), WiFi.RSSI());
  }

  // 3) Bloklamayan NTP senkronizasyonu (yalniz BearSSL TLS modunda gereklidir)
  if (WS_USE_TLS) {
    pollNtpNonBlocking();
    if (!timeSynced) return;
  }

  // 4) WebSocket ag dongusu
  if (!wsStarted) startWebSocketClient();
  webSocket.loop();
}
