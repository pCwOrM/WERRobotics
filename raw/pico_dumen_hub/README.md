# ⛵ Pico WH Kablosuz Dümen Kontrol Merkezi (`Dumen-Sim`)

**Raspberry Pi Pico WH** ve **MPU6050** jiroskop sensörü kullanarak harici bir modeme veya internete ihtiyaç duymadan çalışan, kendi kapalı Wi-Fi ağını (`Access Point`) yayınlayan çok modlu fiziksel kontrol sistemi.

## ✨ Özellikler

* **Bağımsız Kapalı Ağ (Standalone AP):** Pille veya powerbank ile çalıştırıldığında `Dumen-Sim` adında kendi Wi-Fi ağını oluşturur.
* **Captive Portal & Tek Port Akışı:** DNS yönlendirmesi (Port 53) ve `80` / `8080` portları üzerinden web arayüzünü ve canlı WebSocket veri akışını sunar.
* **Kaymasız (Drift-Free) Jiroskop Okuma:** Başlangıç kalibrasyonu, `2.5 °/s` ölü bölge (deadband) filtresi ve dinamik sıfır noktası takibi ile sabit dururken açı kaymasını önler.
* **3 Çalışma Modu Tek Arayüzde:**
  1. **🎲 Zar & Çarkıfelek:** Dümeni hızlıca çevirip bıraktığınızda dönüş hızını (`dps`) izler ve durduğu dilimi belirler.
  2. **⛵ Gemi Simülatörü:** Sabit seyir hızında (`12 kn`) adalar ve şamandıralar arasında dümen açısıyla rota kontrolü sağlar (Pico bağlı değilken klavye `←` / `→` desteklidir).
  3. **💡 Ağdaki Lambalar:** Yerel ağdaki ESP/Tasmota/WLED tabanlı akıllı lambaları açıp kapatır ve dümen açısını dimmer olarak kullanır.

---

## 🔌 Donanım Bağlantı Şeması

| MPU6050 Pini | Raspberry Pi Pico WH Pini | Açıklama |
| :--- | :--- | :--- |
| **VCC** | `3V3 (OUT)` (Pin 36) | 3.3V Besleme |
| **GND** | `GND` (Pin 38) | Ortak Toprak |
| **SDA** | `GP20` (Pin 26) | I2C Veri Hattı (`SoftI2C`) |
| **SCL** | `GP21` (Pin 27) | I2C Saat Hattı (`SoftI2C`) |

> **Güç Notu:** Pille bağımsız çalıştırırken USB kablosunu çıkarın ve güç verdiğiniz ilk 1 saniye dümeni sabit tutarak kalibrasyonun tamamlanmasını bekleyin.

---

## 🚀 Kurulum ve Çalıştırma

1. Raspberry Pi Pico WH kartına güncel **MicroPython** firmware yükleyin.
2. **Thonny IDE** üzerinden `main.py` ve `index.html` dosyalarını doğrudan **Raspberry Pi Pico** hafızasının ana dizinine kaydedin.
3. Kartı pille başlatın ve telefon/bilgisayardan **`Dumen-Sim`** Wi-Fi ağına bağlanın:
   * **Ağ Adı (SSID):** `Dumen-Sim`
   * **Şifre:** `12345678`
4. Tarayıcı adres çubuğuna **`http://192.168.4.1`** yazarak kontrol merkezini açın.

---

## 🗺️ Geliştirme Yol Haritası

- [x] MPU6050 Z-ekseni açı ve açısal hız (`dps`) okuma
- [x] Sabit seyir hızlı 2D deniz simülatörü ve klavye yedek kontrolü
- [x] 3 modlu tek sayfa (`index.html`) kontrol merkezi
- [ ] İkinci Pico WH / ESP32 kartı ile kablosuz gaz kolu (`throttle`) modülü entegrasyonu
