<div dir="rtl">

# تشغيل استقبال التقارير على الموقع

الملفات دي اختيارية: الفلاشة شغالة بدونها (QR + تقرير على الفلاشة). استخدمها لو عايز التقارير تتجمع في الداتابيز.

## 1) اعمل الجدول

في phpMyAdmin، اختار الداتابيز بتاعت المتجر، تبويب **SQL**، والصق محتوى `schema.sql` ثم **Go**.

الجدول اسمه `aether_intakes` ومش بيلمس أي جدول تاني.

## 2) ارفع الملفات

ارفع `intake.php` و`intake_view.php` إلى فولدر على موقعك، مثلًا:

```
public_html/aether/intake.php
public_html/aether/intake_view.php
```

## 3) عدّل الإعدادات

في أول `intake.php` و`intake_view.php`:

```php
const DB_HOST = 'localhost';
const DB_NAME = 'u271342724_store';
const DB_USER = 'اسم المستخدم';
const DB_PASS = 'الباسورد';
const TOKEN   = 'اكتب هنا نص طويل عشوائي 32 حرف';
const BASE_URL = 'https://prizero.net/aether/intake.php';
```

- `DB_NAME` عندك غالبًا `u271342724_store` (من إعدادات المتجر).
- `TOKEN` لازم يكون نفسه في `aether_config.json` على الفلاشة.
- غيّر `BASE_URL` لو المسار مختلف.

## 4) عدّل الفلاشة

`aether_config.json` في root الفلاشة:

```json
{
  "api_url": "https://prizero.net/aether/intake.php",
  "api_token": "نفس TOKEN",
  "upload_enabled": true,
  "qr_base_url": "https://prizero.net/aether/intake.php"
}
```

## 5) اختبر

من أي جهاز:

```bash
curl -X POST "https://prizero.net/aether/intake.php" \
  -H "Content-Type: application/json" \
  -H "X-Aether-Token: نفس TOKEN" \
  --data '{"schema":"aether.intake.v1","id":"TEST-001","device":{"brand":"HP","model":"Test","serial":"TEST"},"grade":"A","score":100,"verdict":"READY FOR SALE"}'
```

لازم يرجع:

```json
{"ok":true,"id":"TEST-001","url":"https://prizero.net/aether/intake.php?id=TEST-001"}
```

## 6) اعرض التقارير

افتح:

```
https://prizero.net/aether/intake_view.php?token=نفس TOKEN
```

هتلاقي آخر 100 تقرير.

## استكشاف الأخطاء

| المشكلة | الحل |
|---|---|
| `bad token` | الـ `TOKEN` في PHP مختلف عن `api_token` في JSON. |
| `database error` | راجع بيانات الداتابيز، وتأكد إن الجدول اتعمل. |
| `expected aether.intake.v1 JSON` | الطلب مش من الفلاشة أو الـ body اتقطع. |
| مفيش رفع من الفلاشة | `upload_enabled` لازم `true`، والفلاشة محتاجة نت. |
| الـ QR مش بيتحول لرابط | `intake.php` لازم يرجع `url` في الرد. |

</div>
