# WERR + WerrSoma Biyonik El (ESP8266 + 5 Servo)

`raw/bionic_hand_esp8266/` (Prenses Metin, PR #3) temel istemcisinin **WERR (`WerrCoreEdge.h` — `O(1)` 24-Bayt, 0-Byte Heap)**, **WerrSoma `%38.58` GABAerjik sönümleme (`TR 2026/016633`)**, **faz kademeli anti-brownout servo sürüşü** ve **Paper 16 tek-kare anomali kalkanı (`TR 2026/020266`)** ile güçlendirilmiş üretim sürümüdür.

* **Tam Türkçe Kurulum ve Karşılaştırma Kılavuzu:** [`docs/BIONIC_HAND_WERR_GUIDE_TR.md`](../../docs/BIONIC_HAND_WERR_GUIDE_TR.md)
* **Lean 4.21.0 Makine Onaylı İspat (14 Teorem, `0 sorry`):** [`lean/WerrBionicHandProof.lean`](../../lean/WerrBionicHandProof.lean)
* **Otomatik Doğrulama Testleri:** `python sim/test_bionic_hand_werr.py`
* **Uyumlu Yerel Görüntü İşleme Backend'i:** [`firmware/werr_robot_el_backend/main.py`](../werr_robot_el_backend/main.py)
