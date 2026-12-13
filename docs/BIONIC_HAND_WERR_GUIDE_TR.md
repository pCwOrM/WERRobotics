# WERR + WerrSoma Biyonik El (ESP8266 + 5 Servo) Kurulum ve Uygulama Kılavuzu

Bu kılavuz, **Prenses Metin (`@PrensesMTN`)** tarafından PR #3 (`ef08a33`) ile `raw/bionic_hand_esp8266/` altına eklenen ESP8266 5-servo biyonik el istemcisinin ve `raw/robot_el_backend/` arka ucunun **WERR + WerrSoma (`TR 2026/016633`) + Paper 16 (`TR 2026/020266`)** çekirdeğiyle güçlendirilmiş üretim sürümünü (`firmware/werr_bionic_hand_esp8266/` ve `firmware/werr_robot_el_backend/`) baştan sona nasıl kuracağınızı, kalibre edeceğinizi ve çalıştıracağınızı anlatır.

---

## 1. Hangi Sorunu Çözdük, Ne İyileştirdik, Ne Fayda Sağladık?

| Tespit Edilen Sorun (Ham Sürüm: `raw/`) | Uygulanan WERR + WerrSoma Çözümü (`firmware/`) | Gerçek Donanımda Sağlanan Fayda |
| :--- | :--- | :--- |
| **1. 5-Servo Eşzamanlı Akım Darbesi (Brownout):** Açılışta 5 servo aynı anda `attach()` oluyor ve her 20 ms tikte 5 servo birden yazılıyor (`1.5 A` - `2.5 A` pik). | **4 ms Faz Kademeli Anti-Brownout Zamanlayıcı** (`5 x 4 ms = 20 ms / 50 Hz`, her alt-adımda en fazla **1 servo** güncellenir) + açılışta 60 ms aralıkla kademeli `attach()`. | 5V güç rayında ani voltaj çökmesi, ESP8266 WDT resetlenmesi ve BearSSL TLS bağlantısının kopması engellenir. |
| **2. Sert Doğrusal Hareket ve Dişli Aşınması:** Sabit doğrusal adım (`MAX_STEP_DEG_PER_TICK = 6.0`) ani ters yön komutlarında plastik/metal servo dişlilerine darbe vuruyor ve hedef etrafında vızıltı yapıyor. | **WerrSoma `%38.58` GABAerjik İnhibisyon Sönümlemesi** (`TR 2026/016633`) + **40 ms (2x20 ms) biyofiziksel refrakter yön değiştirme kapısı** + `0.35°` mikro-titreme ölü bölgesi. | Yumruk aç-kapa ve ani ters ping-pong komutlarında tam 1 servo çevrimi korunarak dişli sıyırması ve servo ısınması belirgin biçimde azalır. |
| **3. ESP8266 Dar RAM Bütçesi ve BearSSL Çakışması:** Standart TinyML veya dinamik bellek kullanan filtreler BearSSL TLS'in ihtiyaç duyduğu ~20 KB heap alanını parçalıyor. | **`WerrCoreEdge.h` (`WERR_CFG_BIONIC_HAND`, `O(1)` / 24-Bayt tohum, `0 Byte Heap`, `<128 B Stack`)** dinamik kazanç modülatörü. | Sıfır `malloc`/`new` ile BearSSL TLS oturum kararlılığı korunur, bellek parçalanması oluşmaz. |
| **4. Tek-Kare Kamera Sıçramaları (Glitch):** MediaPipe tek bir karede parmağı yanlış okuduğunda servo aniden `0 -> 1` veya `1 -> 0` vuruyor. | **Paper 16 Bounded-Basin Anomali Kalkanı (`TR 2026/020266`):** `<45 ms` içinde `>0.72` ani sıçramayı ilk karede `%61.42` oranında daraltır; bir sonraki kare komutu teyit ederse tam uygular. | Sahte kamera sıçramalarında parmakların sert çarpması kesilir; gerçek hızlı hareketler 1 kare sonra tam hızla tamamlanır. |
| **5. `loop()` İçinde 5 Saniyelik Bloklayıcı NTP Beklemesi:** `raw/` kodunda NTP saat senkronizasyonu `delay(100)` döngüsüyle ana döngüyü 5 saniye kilitliyor. | **%100 Bloklamayan NTP Yoklaması (`pollNtpNonBlocking`):** Yalnız `WS_USE_TLS = true` modunda arka planda çalışır; servo döngüsü tek 1 ms bile durmaz. | Wi-Fi veya NTP gecikmesinde el donmaz, yerel LAN modunda (`WS_USE_TLS = false`) internet olmadan da anında çalışır. |
| **6. Bağlantı Kopunca Sıkılı Yumrukta Kalma:** `SAFE_OPEN_ON_DISCONNECT` kapalı olduğundan ağ koparsa servolar yüksek torkta zorlanıp ısınıyor. | **8 Saniyelik WerrSoma Yumuşak Güvenli Açılış (`SAFE_OPEN_ON_DISCONNECT = true`):** 8 sn paket gelmezse parmaklar yavaşça dinlenme konumuna (`0.0`) açılır. | Sergi veya saha testinde ağ kesilse de servolar yük altında kalıp yanmaz. |
| **7. İkili (0/180) Görüntü İşleme Arka Ucu:** `raw/robot_el_backend/main.py` tüm parmaklara sadece `0` veya `180` gönderiyordu. | **`firmware/werr_robot_el_backend/main.py`:** MediaPipe 21 el noktasından her parmak için bağımsız sürekli `[0.0..1.0]` açısı + `WerrSomaHandFilter` + çift WebSocket ucu (`/ws` ve yerel `/ws/hand`). | 5 parmak birbirinden bağımsız ve akıcı bükülür; bulut sunucu olmadan tamamen yerel ağda demo yapılabilir. |
| **8. Matematiksel Güvenlik Kanıtı Eksikliği:** Sınırların her girişte korunduğu yalnız elle test ediliyordu. | **[`lean/WerrBionicHandProof.lean`](../lean/WerrBionicHandProof.lean) (Lean 4.21.0 · 14 Teorem · `0 sorry` · 0 özel aksiyom).** | `[544, 2400]` us PWM sınırları, ters polarite koruması, `%38.58` GABA daralması, tek-servo faz garantisi ve replay reddi makine onaylıdır. |

---

## 2. Donanım Bağlantısı ve Güç Kuralı (Çok Önemli)

### 2.1 Pin Haritası (`raw/` ile Birebir Uyumlu)

| Parmak | JSON Anahtarı | NodeMCU / Wemos Pin | ESP8266 GPIO | Varsayılan Açık / Kapalı Açı |
| :--- | :--- | :---: | :---: | :---: |
| Başparmak | `thumb` | `D1` | `GPIO5` | `10°` / `170°` |
| İşaret | `index` | `D2` | `GPIO4` | `10°` / `170°` |
| Orta | `middle` | `D5` | `GPIO14` | `10°` / `170°` |
| Yüzük | `ring` | `D6` | `GPIO12` | `10°` / `170°` |
| Serçe | `little` | `D7` | `GPIO13` | `10°` / `170°` |

> **Uyarı:** `D0 (GPIO16)`, `D3 (GPIO0)`, `D4 (GPIO2)` ve `D8 (GPIO15)` boot/strapping pinleridir; servo sinyali bağlamayın.

### 2.2 Sahada Reset Yememek İçin 3 Altın Donanım Kuralı
1. **Harici 5V 3A Besleme:** 5 servoyu kesinlikle ESP8266'nın USB/3.3V veya `Vin` hattından beslemeyin. Harici bir **5V 3A UBEC / Buck dönüştürücü veya 5V 3A adaptör** kullanın.
2. **Ortak Toprak (Common GND):** Harici 5V kaynağın `GND` hattı ile ESP8266'nın `GND` pinini mutlaka birleştirin (aksi halde servolar rastgele titrer).
3. **Tampon Kapasitör (Önerilen):** Servo 5V dağıtım rayına bir adet **`470 uF` veya `1000 uF` (10V/16V) elektrolitik kapasitör** eklemek, 4 ms faz kademeli yazılımla birleştiğinde voltaj dalgalanmasını neredeyse sıfıra indirir.

---

## 3. Arduino IDE ile Adım Adım Kurulum (`firmware/werr_bionic_hand_esp8266/`)

### Adım 1: ESP8266 Kart Desteği ve Kütüphaneler
1. Arduino IDE -> `File -> Preferences -> Additional Boards Manager URLs` alanına şunu ekleyin (yüklü değilse):
   `https://arduino.esp8266.com/stable/package_esp8266com_index.json`
2. `Tools -> Board -> Boards Manager` içinden **`esp8266` (ESP8266 Community, v3.1.2+)** paketini kurun.
3. `Tools -> Manage Libraries` içinden iki kütüphaneyi kurun:
   * **`WebSockets`** (Markus Sattler / `Links2004`)
   * **`ArduinoJson`** (`v7.x`, Benoit Blanchon)

### Adım 2: `config.h` Ayarları
`firmware/werr_bionic_hand_esp8266/` klasörünü açın (`werr_bionic_hand_esp8266.ino`, `config.h`, `certs.h` ve `WerrCoreEdge.h` aynı klasörde hazırdır). `config.h` dosyasında sadece şu satırları düzenleyin:

```cpp
static const char* WIFI_SSID = "KENDI_WIFI_ADINIZ";
static const char* WIFI_PASS = "KENDI_WIFI_SIFRENIZ";
```

* **Bulut Sunucu Modu (Varsayılan, BearSSL TLS Doğrulamalı):**
  `WS_USE_TLS = true`, `WS_HOST = "tcp.kodgelistirme.com"`, `WS_PORT = 443`, `WS_PATH = "/ws/hand"` olarak hazır gelir, dokunmanıza gerek yoktur.
* **Yerel Bilgisayar / Çevrimdışı Sergi Modu (`firmware/werr_robot_el_backend/`):**
  ```cpp
  static constexpr bool WS_USE_TLS = false;
  static const char* WS_HOST       = "192.168.1.50"; // Bilgisayarinizin yerel IP'si
  static const uint16_t WS_PORT    = 8000;
  static const char* WS_PATH       = "/ws/hand";
  ```

> **Güvenlik Notu:** Kişisel Wi-Fi şifrenizi yazdıktan sonra `config.h` dosyasını GitHub'a commit etmeyin (`git update-index --skip-worktree firmware/werr_bionic_hand_esp8266/config.h` komutuyla yerel değişikliğin yanlışlıkla push edilmesini önleyebilirsiniz).

### Adım 3: Kart Ayarları ve Yükleme
1. `Tools -> Board`: **`NodeMCU 1.0 (ESP-12E Module)`** veya **`LOLIN(WEMOS) D1 R2 & mini`**
2. `Tools -> CPU Frequency`: **`160 MHz`** (BearSSL TLS el sıkışması için önerilir)
3. `Tools -> Upload Speed`: `115200` (veya kartınız destekliyorsa `921600`)
4. `werr_bionic_hand_esp8266.ino` dosyasını **Upload** edin.
5. Seri Monitörü **`115200 baud`** hızında açın. Sağlıklı başlangıç çıktısı şöyle görünür:
   ```text
   [SYS] CPU: 160 MHz | FreeHeap: 45xxx B
   [SERVO] 5 parmak WerrSoma kademeli olarak acik konuma alindi (Anti-Brownout).
   [WIFI] Baglandi! IP: 192.168.x.x | RSSI: -52 dBm
   [NTP] Saat senkronize (UTC: ...)
   [WS] BearSSL WSS istemcisi baslatildi (tcp.kodgelistirme.com:443/ws/hand) | FreeHeap=...
   [WS] Baglandi: wss://tcp.kodgelistirme.com:443/ws/hand
   [WERR-EL] seq=12 | T:0.15 I:0.82 M:0.80 R:0.10 L:0.05 | Gain:1.08 | Glitch:0 | Heap:28xxx
   ```

---

## 4. Parmak Kalibrasyonu ve İnce Ayar İpuçları

1. **Ters Çalışan Parmak (Mekanik Polarite):** Sağ/sol servo montajı yüzünden bir parmak kapanacakken açılıyorsa, `config.h` içindeki `FINGER_CONFIGS` tablosunda sadece o parmağın `openAngle` ve `closedAngle` değerlerini yer değiştirin (`{ "thumb", D1, 170.0f, 10.0f }`). Kod ve Lean 4 ispatı ters polariteyi doğrudan destekler.
2. **Tendon Gerginlik Koruması:** İpin/tendonun son noktada motoru zorlamaması için `10.0f` ve `170.0f` güvenli tampon olarak bırakılmıştır; mekanik stoperinize göre `15.0f` - `165.0f` daraltabilirsiniz.
3. **Tepki Hızı vs. Yumuşaklık Ayarı:**
   * Daha seri tepki isterseniz `MAX_STEP_DEG_PER_TICK` değerini `8.5f` -> `10.5f` yapabilirsiniz.
   * Daha sessiz ve yumuşak hareket isterseniz `WERRSOMA_GABA_DAMPING` değerini varsayılan `0.3858f` olarak bırakın.
   * Çok yüksek paket hızında (60+ Hz) seri log gecikmesini sıfırlamak için `LOG_HAND_MOTION = false` yapabilirsiniz.

---

## 5. Yerel Görüntü İşleme Arka Ucunu Çalıştırma (`firmware/werr_robot_el_backend/`)

İnternetsiz fuar/atölye ortamında veya ESP32-CAM ile doğrudan kendi bilgisayarınızdan çalıştırmak için:

```bash
cd firmware/werr_robot_el_backend
pip install -r requirements.txt
python main.py
```

*(Alternatif: `uvicorn main:app --host 0.0.0.0 --port 8000`)*

* **`http://<PC_IP>:8000/` (Yerel 5-Parmak Test Konsolu):** Kamera veya bulut olmadan tarayıcıdan 5 parmak kaydırıcısı ve tek tık hazır hareketlerle (`Açık El`, `Yumruk`, `Zafer`, `İşaret`, `Paper 16 Glitch Testi`) bağlı ESP8266 elini anında test edebilirsiniz.
* **`http://<PC_IP>:8000/health`:** Bağlı robot/web istemci sayısını, `sequence` ve `glitch_count` telemetrisini JSON olarak verir.
* **`ws://<PC_IP>:8000/ws`**: ESP32-CAM ham JPEG karelerini alır, 21 MediaPipe el noktasından 5 parmağın sürekli `0..180°` açısını (`{"b","i","o","y","s"}`) döner ve bağlı tüm `REKREATIF_HAND_V1` ESP8266 ellerine eşzamanlı yayınlar.
* **`ws://<PC_IP>:8000/ws/hand`**: Doğrudan ESP8266 biyonik elin bağlandığı yerel `REKREATIF_HAND_V1` sunucusudur (`hello -> register -> snapshot -> hand-motion -> status`).

---

## 6. Hızlı Sorun Giderme Tablosu

| Belirti | Olası Sebep | Çözüm |
| :--- | :--- | :--- |
| Seri Monitör `[NTP]` aşamasında bekliyor | Bulut TLS modunda internete/NTP portuna ulaşılamıyor | Wi-Fi internet erişimini kontrol edin; yerel backend kullanıyorsanız `WS_USE_TLS = false` yapın. |
| Servolar hareket ederken ESP8266 resetleniyor | USB'den besleme veya yetersiz akım | Harici 5V 3A güç kaynağı + ortak `GND` + 470-1000 uF kapasitör bağlayın. |
| Bir parmak ters yönde kapanıyor | Servo kol montaj yönü ters | `config.h` içinde o parmağın `openAngle` ve `closedAngle` değerlerini yer değiştirin. |
| `[WS] WebSocket/TLS tasima hatasi!` | Sunucu portu/hostu veya TLS modu uyuşmuyor | Bulut için `WS_USE_TLS = true, WS_PORT = 443`; yerel `main.py` için `WS_USE_TLS = false, WS_PORT = 8000` doğrulayın. |
| `Glitch` sayacı sürekli artıyor | Kamera düşük ışıkta el takibini kaybediyor | Ortam ışığını artırın; gerçek çok hızlı yumruk hareketlerinde `GLITCH_JUMP_THRESHOLD` değerini `0.72f` -> `0.82f` yükseltebilirsiniz. |

---

## 7. Otomatik Test ve Lean 4 Doğrulama Komutları

```bash
python sim/test_bionic_hand_werr.py
python sim/test_e2e_ux_dx_suite.py
lean lean/WerrBionicHandProof.lean
```
