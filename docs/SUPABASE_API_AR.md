<div dir="rtl">

# Aether Intake API — Supabase

تم إنشاء الـ API وتشغيله على مشروع `prizero-ai-os` (نفس Supabase اللي موقع `goldiva1.online` متصل بيه).

## Endpoint

```
https://pywvftetgvxrkwokuckg.supabase.co/functions/v1/aether-intake
```

## التوكن

التوكن موجود في:

```
AetherUSB\dist\aether_config.json
```

> **مهم:** الملف ده مش مرفوع على GitHub العام. متحطش التوكن في أي مكان عام.
> لو اتسرب، غيّره في كود الـ Edge Function وأعد النشر، وحدّث `aether_config.json`.

## إعداد الفلاشة

`make_usb.ps1` بينسخ `dist/aether_config.json` للفلاشة تلقائيًا. الإعدادات المهمة:

```json
{
  "api_url": "https://pywvftetgvxrkwokuckg.supabase.co/functions/v1/aether-intake",
  "api_token": "التوكن",
  "upload_enabled": true,
  "qr_base_url": "https://pywvftetgvxrkwokuckg.supabase.co/functions/v1/aether-intake"
}
```

## اختبار سريع

```bash
curl -X POST "https://pywvftetgvxrkwokuckg.supabase.co/functions/v1/aether-intake" \
  -H "Content-Type: application/json" \
  -H "X-Aether-Token: التوكن" \
  --data '{
    "schema":"aether.intake.v1",
    "id":"AETH-TEST-001",
    "created_at":"2026-12-08T13:00:00",
    "device":{"brand":"HP","model":"EliteBook","serial":"TEST-SN"},
    "grade":"A",
    "score":100,
    "verdict":"READY FOR SALE",
    "tests":{"LCD":"Passed"},
    "specs":{}
  }'
```

الرد:

```json
{"ok":true,"id":"AETH-TEST-001","unit_id":null,"url":"https://pywvftetgvxrkwokuckg.supabase.co/functions/v1/aether-intake?id=AETH-TEST-001"}
```

## لوحة المتابعة

```
https://pywvftetgvxrkwokuckg.supabase.co/functions/v1/aether-intake?view=1&token=التوكن
```

- آخر 100 استلام.
- كل صف فيه رابط JSON للتقرير الكامل.
- الصفحة HTML مستقلة، مش محتاجة Vercel.

## قاعدة البيانات

الجدول:

```
public.aether_intakes
```

| العمود | النوع | ملاحظة |
|---|---|---|
| `id` | uuid | مفتاح أساسي |
| `report_id` | text unique | ID التقرير |
| `serial` | text | سيريال الجهاز |
| `brand` / `model` | text | الماركة والموديل |
| `grade` / `score` / `verdict` | | التقييم |
| `technician` | text | الفني |
| `unit_id` | uuid | لو السيريال موجود في `inventory_units` |
| `branch_id` | uuid | اختياري |
| `source` | text | `aether-usb` |
| `payload` | jsonb | التقرير الكامل |
| `created_at` / `updated_at` | timestamptz | |

- RLS مفعّل.
- `anon` و`authenticated` مش معاهم أي صلاحية.
- الـ Edge Function بتستخدم `service_role`.
- لو السيريال موجود في `inventory_units`، الـ API بيربط `unit_id` تلقائيًا (من غير ما يعدّل بيانات الوحدة).

## ربطها بالموقع

الموقع `https://www.goldiva1.online` بيسمح بالاتصال بـ:

```
https://pywvftetgvxrkwokuckg.supabase.co
```

فأي صفحة/زر داخل الموقع يقدر يقرأ من:

```
/functions/v1/aether-intake?view=1&token=...
```

أو يعمل Fetch للـ JSON من:

```
/functions/v1/aether-intake?id=REPORT_ID
```

## ملاحظات أمنية

- الـ Token هو كل الأمان؛ متحطهوش في كود الواجهة العامة (Frontend).
- لو هتستخدم الصفحة من الموقع، الأفضل تعمل Proxy على السيرفر يخفي التوكن.
- الـ API بيقبل `POST` بس من الفلاشة، و`GET` للقراءة.
- التقرير فيه مفتاح ويندوز OEM؛ الجدول محمي بـ RLS، بس راجع صلاحيات من له حق الوصول.

</div>
