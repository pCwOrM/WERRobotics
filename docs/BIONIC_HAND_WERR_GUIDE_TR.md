# WERR + WerrSoma Biyonik El (ESP8266 + 5 Servo) — Kurulum ve Yükseltme Kılavuzu

Bu rehber, **Prenses Metin (`@PrensesMTN`)** tarafından PR #3 (`ef08a33`) ile `raw/bionic_hand_esp8266/` altına eklenen ESP8266 5 servolu biyonik el istemcisinin ve `raw/robot_el_backend/` arka ucunun **WERR + WerrSoma (`TR 2026/016633`) + Paper 16 (`TR 2026/020266`)** çekirdeğiyle güçlendirilmiş üretim sürümünü (`firmware/werr_bionic_hand_esp8266/` ve `firmware/werr_robot_el_backend/`) nasıl kurup kullanacağınızı anlatır.

---

## 1. Neler Güçlendirildi? (Öncesi vs. Sonrası)

| Bileşen / Özellik | Ham Sürüm (`raw/bionic_hand_esp8266` & `raw/robot_el_backend`) | WERR + WerrSoma v2.0 (`firmware/werr_bionic_hand_esp8266` & `werr_robot_el_backend`) | Sağlanan Fayda |
| :--- | :--- | :--- | :--- |
| **5-Servo Akım Darbesi (Anti-Brownout)** | Açılışta ve her 20 ms tikte 5 servo aynı anda yazılır (`1.5–2.5 A` pik). | **Faz kademeli 4 ms alt-adım** (`5 × 4 ms = 20 ms / 50 Hz`, her alt-adımda yalnız **1 servo** güncellenir) + açılışta 60 ms kademeli `attach()`. | 5V rayında voltaj çökmesi, ESP8266 reseti ve BearSSL TLS kopması engellenir. |
| **Hareket & Dişli Koruması (WerrSoma)** | Sabit doğrusal adım (`MAX_STEP_DEG_PER_TICK = 6.0`). | **WerrSoma `%38.58` GABAerjik inhibisyon sönümlemesi** (`TR 2026/016633`) + **20 ms refrakter yön değiştirme kapısı** + `0.35°` mikro-titreme ölü bölgesi. | Ani yumruk/ters komutlarda dişli sıyırması ve servo vızıltısı/ısınması önlenir. |
| **RAM & BearSSL TLS Uyumluluğu** | WERR çekirdeği yoktu. | **`WerrCoreEdge.h` (`WERR_CFG_BIONIC_HAND`, `O(1)` / 24-Bayt tohum, `0 Byte Heap`, `<128 B Stack`)**. | ESP8266'daki dar BearSSL TLS RAM bütçesini sıfır ek dinamik bellekle korur. |
| **Tek-Kare Kamera Sıçrama Kalkanı** | Yalnız `[0, 1]` aralık kontrolü. | **Paper 16 Bounded-Basin Anomali Kalkanı (`TR 2026/020266`):** `<45 ms` içinde `>0.72` ani sıçramayı ilk karede `%61.42` ile daraltır, sonraki kare teyit ederse tam uygular. | MediaPipe tek-kare takılmalarında tendonların sert vurmasını keser. |
| **NTP & Offline Güvenlik** | `loop()` içinde NTP denemesi `delay(100)` ile 5 sn blokluyordu; kopmada güvenli açılış kapalıydı. | **%100 bloklamayan NTP yoklaması** + **8 sn bağlantı kopmasında WerrSoma yumuşak açık dinlenme (`0.0`)**. | Ağ kesilse de servolar sıkılı yumrukta zorlanıp yanmaz, akıcı döngü hiç durmaz. |
| **Görüntü İşleme Backend'i** | Yalnız ikili `0` / `180` tüm el aç-kapa (`raw/robot_el_backend/main.py`). | **21 MediaPipe noktasından her parmak için sürekli `[0.0..1.0]` açı hesabı** + WerrSoma yumuşatma + yerel **`/ws/hand` (`REKREATIF_HAND_V1`)** sunucusu. | 5 parmak bağımsız ve akıcı hareket eder; istenirse bulut olmadan tamamen yerel ağda çalışır. |
| **Formel Doğrulama (Lean 4)** | Doğrulanmamış. | **[`lean/WerrBionicHandProof.lean`](../lean/WerrBionicHandProof.lean) (Lean 4.21.0 · 14 Teorem · `0 sorry` · 0 özel aksiyom)**. | PWM sınırları, GABA daralması, tek-servo faz garantisi ve protokol güvenliği makine onaylı. |

---

## 2. Arduino IDE ile Adım Adım Kurulum (`firmware/werr_bionic_hand_esp8266/`)

1. `firmware/werr_bionic_hand_esp8266/` klasörünü açın (`werr_bionic_hand_esp8266.ino`, `config.h`, `certs.h` ve `WerrCoreEdge.h` aynı klasörde hazırdır).
2. `config.h` içinde yalnızca `WIFI_SSID` ve `WIFI_PASS` satırlarını kendi ağınızla değiştirin (kişisel şifreleri asla commit etmeyin).
3. Arduino IDE ayarları:
   * **Board:** `NodeMCU 1.0 (ESP-12E Module)` veya `LOLIN(WEMOS) D1 R2 & mini`
   * **CPU Frequency:** `160 MHz`
   * **Kütüphaneler:** `WebSockets` (`Links2004`) ve `ArduinoJson` (`v7.x`)
4. **Upload** edin ve Seri Monitörü `115200 baud` hızında açın. `[WERR-EL]` satırında canlı parmak hedefleri, `Gain`, `Glitch` sayacı ve `FreeHeap` değerini göreceksiniz.
5. **Donanım Pinleri (Değişmedi — Birebir Uyumlu):**
   * `thumb` -> `D1` (`GPIO5`) · `index` -> `D2` (`GPIO4`) · `middle` -> `D5` (`GPIO14`) · `ring` -> `D6` (`GPIO12`) · `little` -> `D7` (`GPIO13`)
   * Servolar mutlaka harici `5V 2A–3A` kaynaktan beslenmeli ve `GND` hattı ESP8266 ile birleştirilmelidir.

---

## 3. Yerel Backend Kullanımı (Opsiyonel — `firmware/werr_robot_el_backend/`)

```bash
uvicorn main:app --host 0.0.0.0 --port 8000
```

* `/ws`: ESP32-CAM ham karelerini alıp her parmak için sürekli `0..180°` (`b/i/o/y/s`) döner ve bağlı `REKREATIF_HAND_V1` robotlarına anında iletir.
* `/ws/hand`: Doğrudan `REKREATIF_HAND_V1` protokolüyle çalışır (`hello -> register -> snapshot -> hand-motion`).

---

## 4. Otomatik Test ve Lean 4 Doğrulama

```bash
python sim/test_bionic_hand_werr.py
lean lean/WerrBionicHandProof.lean
```
