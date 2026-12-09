<div dir="rtl">

# ربط Aether بأي سيستم (Webhook)

لو سيستمك مش PHP، أي endpoint بيقبل `POST` JSON ينفع. الفلاشة بتبعت التقرير كامل.

## إعداد الفلاشة

في `aether_config.json` (root الفلاشة):

```json
{
  "api_url": "https://your-system.example/api/aether-intake",
  "api_token": "A_LONG_RANDOM_TOKEN",
  "upload_enabled": true,
  "qr_base_url": "https://your-system.example/intake"
}
```

- `api_url`: المكان اللي هيستقبل `POST`.
- `api_token`: يتبعت في هيدر `X-Aether-Token`.
- `qr_base_url`: لو السيستم بيرجع URL قصير للتقرير، الـ QR هيستخدمه.
- لو `upload_enabled=false` أو مفيش نت، الـ QR بيحتوي JSON مختصر والتقرير بيتحفظ على الفلاشة.

## شكل الطلب

```http
POST /api/aether-intake HTTP/1.1
Content-Type: application/json; charset=utf-8
X-Aether-Token: A_LONG_RANDOM_TOKEN
X-Aether-Id: AETH-20261208-153000-ABC123

{
  "schema": "aether.intake.v1",
  "id": "AETH-20261208-153000-ABC123",
  "created_at": "2026-12-08T15:30:00",
  "store": "PRIZERO ELECTRONICS",
  "technician": "Ahmed",
  "device": {
    "brand": "HP",
    "model": "EliteBook 840 G8",
    "serial": "5CG1234ABC",
    "bios": "T70 Ver. 01.12.00 03/10/2024",
    "chassis": "Notebook"
  },
  "specs": {
    "cpu": {"model": "Intel Core i7-1165G7", "generation": "11th Gen"},
    "ram": {"summary": "16 GB DDR4-3200 (2 modules)"},
    "storage": {"summary": "512.1 GB SSD (Samsung ...)", "health": "Passed"},
    "gpu": {"summary": "Intel Iris Xe Graphics"},
    "screen": {"summary": "14.0\" 1920x1080 60Hz"},
    "battery": {"health_percent": 91, "summary": "91% health, 120 cycles"},
    "security": {"secure_boot": "Enabled", "tpm": {"summary": "TPM 2.0"}, "windows_oem_key": "XXXXX-..."}
  },
  "tests": {
    "LCD": "Passed", "Keyboard": "Passed", "Touchpad": "Passed",
    "Speakers": "Passed", "Microphone": "Passed", "Webcam": "Passed", "Wi-Fi": "Passed",
    "Bluetooth": "Passed", "USB": "Passed", "Battery": "Passed"
  },
  "score": 100,
  "grade": "A",
  "verdict": "READY FOR SALE",
  "prizero": {
    "title": "HP EliteBook 840 G8 Intel Core i7-1165G7 16 GB DDR4 512 GB SSD",
    "cpu": "Intel Core i7-1165G7",
    "ram": "16 GB DDR4-3200 (2 modules)",
    "storage": "512.1 GB SSD (Samsung ...)",
    "gpu": "Intel Iris Xe Graphics",
    "screen": "14.0\" 1920x1080 60Hz",
    "condition": "used",
    "grade": "A",
    "score": 100,
    "verdict": "READY FOR SALE"
  }
}
```

## الرد المتوقع

```json
{"ok": true, "id": "AETH-...", "url": "https://your-system.example/intake/123"}
```

لو رجّعت `url`، الـ QR هيتعاد بناؤه بالرابط المختصر. لو مفيش `url`، الـ QR هيفضل JSON.

## اختبار سريع بـ curl

```bash
curl -X POST "https://your-system.example/api/aether-intake" \
  -H "Content-Type: application/json" \
  -H "X-Aether-Token: A_LONG_RANDOM_TOKEN" \
  --data-binary @report.json
```

## ملاحظات أمنية

- استخدم Token طويل (32+ حرف) وتحقق منه بـ `hash_equals`.
- لا تضع مفتاح ويندوز في أي مكان عام؛ هو في التقرير فقط.
- خزّن التقرير كـ JSON في عمود `LONGTEXT` أو جدول منفصل.
- لو هتستخدم `intake.php` الجاهز، راجع `server/README.md`.

</div>
