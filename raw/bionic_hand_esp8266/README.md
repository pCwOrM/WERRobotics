# Biyonik El Robot İstemcisi (ESP8266 + 5 Servo)

Bu proje, Rekreatif El Kontrol WebSocket servisine (`wss://tcp.kodgelistirme.com/ws/hand`, marker: `REKREATIF_HAND_V1`) bağlanan **ESP8266 (NodeMCU / Wemos D1 Mini)** tabanlı 5 servolu biyonik el istemci yazılımıdır.

## Özellikler
- **TLS / WSS Sertifika Doğrulaması:** `BearSSL::X509List` + NTP saat senkronizasyonu (`setInsecure()` kullanılmaz).
- **Tam Protokol Uyumu:** `hello` bekleme -> `register` (`role: "robot"`) -> `registered` -> ilk tam `snapshot` (`sequence: 0`) -> kısmi parmak güncellemeleri (`hand-motion`).
- **Kısmi Güncelleme Koruması:** Mesajda gelmeyen parmakların son konumu korunur, asla sıfırlanmaz.
- **Parçalı (Fragmented) Mesaj Desteği:** 4096 byte sınırına kadar parçalı WebSocket metin çerçevelerini birleştirir.
- **Bloklamayan & Yumuşak Servo Kontrolü:** 50 Hz (`20 ms`) döngüde `writeMicroseconds()` ve açı hız sınırı (`MAX_STEP_DEG_PER_TICK`) ile ani akım sıçramalarını ve mekanik darbeleri azaltır.
- **Otomatik Yeniden Bağlanma & Heartbeat:** Wi-Fi veya WebSocket koptuğunda otomatik yeniden bağlanır, yeniden kayıt olur ve yeni snapshot'ı uygular.

## Gerekli Kütüphaneler (Arduino IDE)
**Library Manager** üzerinden kurun:
1. **WebSockets** — Markus Sattler (`Links2004`)
2. **ArduinoJson** — Benoit Blanchon (**v7.x**)

**Boards Manager:** `esp8266` (v3.x — `ESP8266WiFi` ve `Servo` dahili gelir).

## Önemli Arduino IDE Kart Ayarları
- **Board:** `NodeMCU 1.0 (ESP-12E Module)` veya `LOLIN(WEMOS) D1 R2 & mini`
- **CPU Frequency:** **`160 MHz`** *(BearSSL TLS el sıkışması ve titreşimsiz servo sinyali için mutlaka 160 MHz seçin)*
- **Serial Monitor:** `115200 baud`

## Pin Bağlantı Tablosu (NodeMCU / Wemos D1 Mini)

| Parmak | JSON Anahtarı | Kart Pini | GPIO |
| :--- | :--- | :---: | :---: |
| Başparmak | `thumb` | **D1** | GPIO5 |
| İşaret | `index` | **D2** | GPIO4 |
| Orta | `middle` | **D5** | GPIO14 |
| Yüzük | `ring` | **D6** | GPIO12 |
| Serçe | `little` | **D7** | GPIO13 |

> **Önemli:** `D0`, `D3`, `D4`, `D8` boot/strapping pinleridir; servo bağlamayın.

## Güç Kaynağı Uyarısı
5 servo aynı anda çalıştığında **2A – 5A** arası pik akım çeker:
- Servoları **kesinlikle** ESP8266'nın `3V3`, `VIN` veya USB hattından beslemeyin.
- Harici **5V (en az 3A, MG996R için 5A)** adaptör veya DC-DC BEC kullanın.
- Harici 5V kaynağın **GND** hattını ESP8266'nın **GND** pini ile birleştirin (**ortak GND**).
- Servo 5V–GND hattına paralel **470µF – 1000µF (10V+)** elektrolitik kondansatör eklemeniz voltaj çökmesini ve ESP8266 resetlerini engeller.

## Kalibrasyon (`config.h`)
1. `WIFI_SSID` ve `WIFI_PASS` bilgilerinizi girin.
2. Her parmağın mekanik açık (`0.0`) ve kapalı (`1.0`) açılarını `FINGER_CONFIGS` tablosunda ayarlayın.
3. Ters yönde dönen bir servo varsa sadece `openAngle` ve `closedAngle` değerlerini yer değiştirin (ör. `170.0f, 10.0f`).
4. Daha keskin/hızlı hareket isterseniz `MAX_STEP_DEG_PER_TICK` değerini artırın (ör. `12.0f` veya anlık için `180.0f`).

## TLS Kök Sertifikası (`certs.h`)
`certs.h` içinde varsayılan olarak **ISRG Root X1 (Let's Encrypt)** ve **GTS Root R4 (Cloudflare / Google Trust Services)** kök sertifikaları tanımlıdır. Eğer seri monitörde TLS/bağlantı hatası alırsanız bilgisayarınızdan sunucunun sertifika zincirini kontrol edin:

```bash
openssl s_client -showcerts -servername tcp.kodgelistirme.com -connect tcp.kodgelistirme.com:443 < /dev/null
```

Çıktıdaki en üstteki kök CA farklıysa (ör. Sectigo veya DigiCert), ilgili kök CA PEM sertifikasını `certs.h` içindeki `ROOT_CA_CERTS` bloğuna ekleyin.

## Test Kontrol Listesi
1. Seri monitörü (`115200 baud`) açın; `[WIFI] Baglandi`, `[NTP] Saat guncellendi`, `[WS] hello alindi`, `[WS] Robot kaydi BASARILI` loglarını görün.
2. İlk `seq=0` snapshot değerlerinin uygulandığını doğrulayın.
3. `https://bionic.kodgelistirme.com/` -> **El Kontrolü** -> **Web servisine bağlan** adımlarını izleyin ve konsolda **`WebSocket -> 1 robot istemcisi`** yazdığını görün.
4. Arayüzden tek tek parmakları oynatıp yalnızca o parmağın hareket ettiğini, diğerlerinin konumunu koruduğunu test edin.
5. Wi-Fi'ı kapatıp açarak yeniden kayıt ve snapshot akışını doğrulayın.
