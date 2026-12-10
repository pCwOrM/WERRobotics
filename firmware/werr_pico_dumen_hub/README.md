# Pico WH Kablosuz Dümen Kontrol Merkezi (`Dumen-Sim` v2.0 · WERR Maritime Hub)

**Raspberry Pi Pico WH** ve **MPU6050** sensörü kullanarak harici modeme veya internete ihtiyaç duymadan çalışan, kendi kapalı Wi-Fi ağını (`Access Point`) yayınlayan, **WERR Sabit-Depolamalı ($O(1)$ / 24-Bayt) Prosedürel Sınır Refleksi** ve **Paper 16 Deniz Sibernetiği GPS/AIS Spoofing İzolasyon Filtresi** (`TR 2026/020266`) ile güçlendirilmiş kablosuz gemi dümeni kontrol merkezi.

> **Ortak Geliştirme:** [Prenses Metin (`@PrensesMTN`)](https://github.com/PrensesMTN) (Gifted Coder Teknoloji) & [Volkan Dagli (`@pCwOrM`)](https://github.com/pCwOrM) (ITouch Systems, Cukurova University Technopark)  
> **Formel Doğrulama:** `lean/WerrMaritimeHelmProof.lean` (Lean 4.21.0 · **12 Teorem · 0 `sorry` · 0 özel aksiyom**)

---

## v1.0 -> v2.0 Neler Güçlendirildi ve Ne Fayda Sağlar?

| Alan | v1.0 (Önceki Durum) | v2.0 (Yeni Mimari) | Saha / Sergi Faydası |
| :--- | :--- | :--- | :--- |
| **Captive Portal DNS** | `query[-4:-2]` son bayt okuması | Tam etiket yürüyüşlü **EDNS0-uyumlu DNS ayrıştırıcı** | Modern iOS 18+, Android 14+ ve Windows 11 cihazlarda Captive Portal sorunsuz açılır. |
| **Jiroskop Aralığı & Filtre** | Varsayılan `±250 °/s`, `SoftI2C @ 100 kHz` | `±1000 °/s` (`0x1B=0x10`) + **44 Hz DLPF** (`0x1A=0x03`) + **Donanımsal `I2C(0)` @ 400 kHz** | Çarkıfelek modunda hızlı çevirmelerde açı kırpılması (clipping) biter, titreşim gürültüsü süzülür. |
| **Kalibrasyon & Drift** | Bloklayıcı `time.sleep_ms` (700 ms donma) + anlık EMA | **Asenkron kalibrasyon** + **500 ms hareketsizlik kapılı** sıfır takibi | Wi-Fi/WebSocket asla donmaz; çark duruş kuyruğu yenmeden sıfır kayma sağlanır. |
| **WebSocket & Bellek** | İstemci başı sonsuz döngü, soket sınırı yok | **Tek 30 Hz yayıncı**, `MAX_WS_CLIENTS=4`, Ping/Close desteği, `gc.collect()` | Fuar ve sergilerde telefonlar girip çıksa da RP2040 soket/RAM tükenmesi yaşanmaz. |
| **WERR Otopilot & Paper 16** | Yalnız manuel dümen, ada yok | **Adalar/resifler**, **WERR Cadence Bifurkasyonu Otopilotu** ve **Paper 16 GPS Spoofing Kalkanı** | Simetrik engellerde kararsızlık kırılır; sahte GPS yönlendirmesi `< 1 ms` içinde izole edilir. |
| **Klavye Yedek & Sağlık** | Klavye dinleyicisi ve sensör durumu yoktu | Tam klavye (`←`/`→`/`↑`/`↓`/`Boşluk`) + canlı `MPU6050 OK` / `GAZ KOLU` rozeti | Pico bağlı değilken bile tarayıcıda tam demo ve test yapılabilir. |
| **Mod 3: Akıllı Lambalar** | Kapalı lambayı 180 ms sonra geri açıyordu; yalnız Tasmota | **Kapama kilidi (`lampOn`)** + **Tasmota / WLED / ESP Custom** protokol seçici | Lamba kapalıyken dümen çevrilse de kendiliğinden açılmaz; WLED şeritlerle de çalışır. |
| **Kablosuz Gaz Kolu** | Yol haritasındaydı | Hazır **`throttle_node.py`** + **`UDP:9000`** dinleyici (`2.5 sn` watchdog) | İkinci Pico WH / ESP32 potansiyometreyle kablosuz hız (`kn`) ve geri vites kontrolü verir. |
| **3D Gemi Köprüsü** | Ayrı projeydi | Hazır **`bridges/teknosanat_helm_bridge.ts`** TypeScript adaptörü | Fiziksel dümen doğrudan `PrensesMTN/teknosanat-ship` 3D gemisini döndürür. |

---

## Donanım Bağlantı Şeması

### 1. Ana Dümen Ünitesi (`main.py` + `werr_maritime_reflex.py` + `index.html`)

| MPU6050 Pini | Raspberry Pi Pico WH Pini | Açıklama |
| :--- | :--- | :--- |
| **VCC** | `3V3 (OUT)` (Pin 36) | 3.3V Besleme |
| **GND** | `GND` (Pin 38) | Ortak Toprak |
| **SDA** | `GP20` (Pin 26) | Donanımsal `I2C(0)` Veri Hattı (400 kHz) |
| **SCL** | `GP21` (Pin 27) | Donanımsal `I2C(0)` Saat Hattı (400 kHz) |

### 2. Opsiyonel Kablosuz Gaz Kolu (`throttle_node.py`, 2. Pico WH)

| Bileşen | 2. Pico WH Pini | Açıklama |
| :--- | :--- | :--- |
| **10 kΩ Potansiyometre / Hall Çıkışı** | `GP26` (Pin 31, `ADC0`) | 0–100% Gaz Kolu (9-örnek medyan filtreli) |
| **Potansiyometre VCC / GND** | `3V3` (Pin 36) / `GND` (Pin 38) | Referans besleme |
| **Opsiyonel Tornistan (Geri) Anahtarı** | `GP15` (Pin 20) -> `GND` | Dahili `PULL_UP`, basılıyken geri vites |

---

## Hızlı Kurulum (Thonny IDE — 3 Adım)

1. **Raspberry Pi Pico WH** kartına güncel **MicroPython** yükleyin.
2. **Thonny IDE** ile şu **3 dosyayı** Pico'nun ana dizinine (`/`) kopyalayın:
   * `main.py`
   * `werr_maritime_reflex.py`
   * `index.html`
3. Kartı pille/powerbank ile açın, ilk 1 saniye dümeni sabit tutun ve **`Dumen-Sim`** (şifre: `12345678`) Wi-Fi ağına bağlanın. Captive Portal otomatik açılır (açılmazsa `http://192.168.4.1`).

Ayrıntılı adım adım uygulama, 2. kart gaz kolu kurulumu, `teknosanat-ship` 3D bağlantısı ve test kılavuzu için: **[UPGRADE_GUIDE_TR.md](UPGRADE_GUIDE_TR.md)**

---

## Doğrulama ve Testler

```bash
# 1. Python birim testleri (EDNS0 DNS, RFC-6455 WS, WERR Cadence, Paper 16 Spoofing, Kinematics)
python tests/test_pico_dumen_v2.py

# 2. Lean 4.21.0 formel ispat doğrulaması (12 Teorem, 0 sorry, 0 özel aksiyom)
lean lean/WerrMaritimeHelmProof.lean
```
