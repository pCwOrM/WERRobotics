# Uygulama ve Yükseltme Kılavuzu (v1.0 -> v2.0)

Bu kılavuz, `PrensesMTN/pico-dumen-hub` projesine eklenen v2.0 donanım, ağ, WERR refleks çekirdeği, kablosuz gaz kolu ve `teknosanat-ship` köprü güncellemelerini sahada adım adım uygulamak için hazırlanmıştır.

---

## 1. Ana Pico WH Kartına Yükleme (Thonny IDE)

1. Pico WH kartını USB ile bilgisayara bağlayıp **Thonny IDE**'yi açın.
2. Kök dizine (`/`) şu üç dosyayı kaydedin:
   * `main.py`
   * `werr_maritime_reflex.py`
   * `index.html`
3. USB bağlantısını çıkarıp powerbank/pil ile enerji verin. İlk 1 saniye dümeni sabit tutarak kalibrasyonun tamamlanmasını bekleyin.
4. Telefon veya bilgisayardan **`Dumen-Sim`** (`12345678`) Wi-Fi ağına bağlanın.
5. Tarayıcıdan **`http://192.168.4.1`** adresini açın. Durum çubuğunda yeşil nokta ile birlikte **`MPU6050 OK`** rozetini görmelisiniz.
6. İsteğe bağlı tanılama için `http://192.168.4.1/api/status` adresinden canlı JSON sağlık çıktısını okuyabilirsiniz.

---

## 2. İkinci Pico WH ile Kablosuz Gaz Kolu Kurulumu (Opsiyonel)

1. İkinci Pico WH kartına 10 kΩ potansiyometre (veya lineer Hall sensörü) bağlayın:
   * Orta uç -> `GP26` (Pin 31, `ADC0`)
   * Yan uçlar -> `3V3` (Pin 36) ve `GND` (Pin 38)
   * İsteğe bağlı geri vites (tornistan) anahtarı -> `GP15` (Pin 20) ile `GND` arası
2. `throttle_node.py` dosyasını 2. Pico WH içine **`main.py`** adıyla kaydedin.
3. İkinci karta enerji verdiğinizde otomatik olarak `Dumen-Sim` ağına bağlanır ve `192.168.4.1:9000` UDP portuna 25 Hz gaz verisi gönderir.
4. Web arayüzünde rozet otomatik olarak **`MPU6050 + GAZ KOLU`** şekline döner; 2. kart kapanırsa sistem 2.5 saniye içinde güvenle `12.0 kn` sabit seyir hızına geri döner.

---

## 3. Mod 2: WERR Otopilot ve Paper 16 GPS/AIS Spoofing Testi

* **Klavye ile Test (Pico bağlı değilken):** Sol/Sağ ok (`←`/`→`) ile dümen, Yukarı/Aşağı ok (`↑`/`↓`) ile hız kontrol edilir.
* **WERR Otopilot:** Üst HUD üzerindeki **`WERR Otopilot`** butonuna bastığınızda gemi, `WERR` Sabit-Depolamalı ($O(1)$ / 24-Bayt) Prosedürel Sınır Refleksi ve Cadence Süperkritik Pitchfork Bifurkasyonu ile adaların ve resiflerin etrafından kararsızlık yaşamadan dolanarak şamandıraları toplar.
* **GPS/AIS Spoofing Testi:** **`GPS Spoof Testi`** butonuna basıldığında simüle GPS pusulasına anlık sahte rota sıçraması enjekte edilir. Paper 16 Deniz Sibernetiği filtresi (`TR 2026/020266`) ataletsel jiroskop hızıyla GPS sapmasını karşılaştırıp sahte sinyali izole eder ve alt bantta canlı güven skorunu (`trust`) gösterir.

---

## 4. Mod 3: Yerel Ağdaki Akıllı Lambalar

* `Dumen-Sim` kapalı bir AP ağı (`192.168.4.x`) yayınlar. Lamba modülü (Tasmota veya WLED yüklü ESP8266/ESP32) de **`Dumen-Sim`** Wi-Fi ağına bağlandığında `192.168.4.2`, `192.168.4.3` gibi bir IP alır.
* Arayüzden protokolü seçin (`Tasmota /cm`, `WLED /win` veya `ESP Custom /dim`), IP'yi girin ve **`Lamba: AÇIK`** konumuna getirin. Lamba kapalıyken dümeni çevirseniz bile lamba yanlışlıkla açılmaz.

---

## 5. `teknosanat-ship` 3D Gemiye Bağlama

`bridges/teknosanat_helm_bridge.ts` dosyasını `PrensesMTN/teknosanat-ship` deposundaki `src/services/helmBridge.ts` konumuna kopyalayın ve `Engine` örneğine bağlayın:

```ts
import { TeknosanatHelmBridge } from './services/helmBridge';

const helm = new TeknosanatHelmBridge(engine, {
  wsUrl: 'ws://192.168.4.1:8080',
  onStatusChange: (ok) => console.log('Pico Helm:', ok ? 'CONNECTED' : 'OFFLINE'),
});
helm.connect();
```

Bu köprü ile sergi ziyaretçileri fiziksel ahşap/metal gemi dümenini çevirerek 3D gemiyi gerçek zamanlı döndürebilir.

---

## 6. Lean 4 Formel Doğrulama ve Otomatik Testler

Projede tüm kritik güvenlik sınırları makine onaylıdır:
* `lean/WerrMaritimeHelmProof.lean`: Lean 4.21.0 üzerinde **13 teorem, `0 sorry`, 0 özel aksiyom** (`Z/9Z` ideal kapanışı, Q16.16 taşmasızlık, dümen/gaz sınır koruması, Paper 16 spoofing izolasyon sağlamlığı, Cadence simetri kırılımı, hareketsizlik kapısı ve DNS QTYPE ayrıklığı).
* `tests/test_pico_dumen_v2.py`: 6/6 birim testi geçer.
