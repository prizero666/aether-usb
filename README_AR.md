<div dir="rtl">

# AETHER × PRIZERO — فلاشة استلام اللابتوب

فلاشة واحدة بتبوّت على **BIOS القديم و UEFI**، بتشغّل نظام Linux خفيف أوتوماتيك، بتعمل فحص كامل للابتوب، بتطلع **QR** بالمواصفات، **تقرير HTML/JSON**، وبعد كده تقدر تنزّل **Windows** من نفس الفلاشة.

> **الملف الجاهز:** الـ ISO اتبنى بالفعل وموجود في:
> `dist/Aether-Diagnostics.iso` (549 MB)
>
> رابط تحميل مباشر (آخر إصدار):
> **https://github.com/prizero666/aether-usb/releases/latest/download/Aether-Diagnostics.iso**
>
> ملف الـ SHA256 موجود جنبه:
> **https://github.com/prizero666/aether-usb/releases/latest/download/Aether-Diagnostics.iso.sha256**
>
> آخر إصدار حالي: `v0.1.5` — SHA256:
> `db8ecf25e439cee0ad9499ca2770049291bfd4d0d7fdd08e77a02d51035b0c83`
>
> الريبو: **https://github.com/prizero666/aether-usb**
> الريبو حالياً Public عشان التحميل المباشر يشتغل؛ تقدر تخليه Private بعد ما تحمّل الـ ISO.

> **ملاحظة:** الـ ISO نفسه مش ممكن يتولد على Windows مباشرة. لو عايز تعيد البناء، استخدم GitHub Actions (مجاني) أو Ubuntu/WSL. اتبع “طريقة البناء” تحت.

---

## 1) اللي هتحتاجه

- فلاشة **16 GB** أو أكبر (مش أقل من 12 GB).
- Windows ISO رسمي (Windows 10 أو 11 x64) — من microsoft.com. **مش** ISO معدّل.
- إنترنت لتحميل Ventoy وأول بناء للـ ISO.
- لابتوب للاختبار (يفضل جهاز قديم الأول).

---

## 2) شكل الفلاشة النهائي

```
USB (Ventoy)
├── Aether-Diagnostics_VTGRUB2.iso  ← نظام الفحص (`_VTGRUB2` = يفتح بـ GRUB2 mode)
├── Windows/
│   └── Win11.iso                   ← ويندوز
├── ventoy/
│   ├── ventoy.json                 ← قائمة البوت + Auto Install
│   └── autounattend-win11.xml      ← تثبيت ويندوز بدون أسئلة (يمسح القرص)
├── aether_config.json              ← إعدادات الربط بالسيستم (تعدلها من Windows)
└── README-FIRST.txt
```

عند البوت بتظهر قائمة:

1. **Aether Diagnostics** — الفحص (هي الافتراضي بعد 15 ثانية).
2. **Install Windows** — تثبيت ويندوز. لو اخترت “boot with template” هي **يمسح القرص** ويثبت أوتوماتيك.

---

## 3) طريقة بناء الـ ISO

### الطريقة الأسهل: GitHub Actions (مجاني، مفيش Linux عندك)

1. اعمل Repository جديد على GitHub (Private أو Public).
2. ارفع محتويات فولدر `AetherUSB` كلها (مش محتاج تعرف Git؛ اسحب الفولدر على واجهة GitHub).
3. افتح تبويب **Actions** → **Build Aether live ISO** → **Run workflow**.
4. استنى 20–40 دقيقة. هتلاقي ملف `Aether-Diagnostics-ISO.zip` في الـ Artifact.
5. فك الضغط → `Aether-Diagnostics.iso`.

> لو الـ Repository Public وعملت Tag اسمه `v1.0.0`، الـ Workflow هيعمل Release فيه الـ ISO جاهز للتحميل مباشرة.

### الطريقة الثانية: Ubuntu / WSL

```bash
sudo apt-get update
sudo apt-get install -y live-build debootstrap squashfs-tools xorriso \
  isolinux syslinux syslinux-common syslinux-efi grub-pc-bin \
  grub-efi-amd64-bin grub-efi-amd64-signed shim-signed mtools dosfstools

cd AetherUSB/iso
sudo ./build.sh
# الناتج: iso/Aether-Diagnostics.iso
```

### الطريقة الثالثة: بناء محلي على جهاز Linux

نفس الأوامر فوق. أي توزيعة Debian/Ubuntu حديثة تنفع.

---

## 4) تجهيز الفلاشة (Windows)

1. حط `Aether-Diagnostics.iso` في `AetherUSB\dist\`.
2. حط Windows ISO في نفس الفولدر (أو مرره بالمسار).
3. افتح **PowerShell كـ Administrator**:

```powershell
cd "C:\Users\PRI ZERO\Documents\Default Project\AetherUSB\usb"
powershell -ExecutionPolicy Bypass -File .\make_usb.ps1 `
  -WindowsIso "D:\ISO\Win11_23H2_English_x64.iso"
```

السكربت هيعمل:

- تحميل Ventoy تلقائي.
- اختيار الفلاشة بالرقم (اتأكد من المساحة والموديل).
- مسح الفلاشة وتثبيت Ventoy (MBR + Secure Boot support).
- نسخ الـ ISO و Windows وملفات الإعداد.
- عمل Eject.

> لو السكربت فشل في تثبيت Ventoy، هيفتح لك واجهة Ventoy. اختار الفلاشة و **Install**، وبعدها شغّل السكربت تاني.

### تجهيز يدوي (لو مش عايز السكربت)

1. نزّل Ventoy Windows zip من GitHub Releases.
2. شغّل `Ventoy2Disk.exe` → اختار الفلاشة → **Install** (MBR).
3. انسخ `Aether-Diagnostics.iso` إلى root الفلاشة وغيّر اسمه لـ `Aether-Diagnostics_VTGRUB2.iso`.
4. اعمل فولدر `Windows` وانسخ فيه Windows ISO.
5. اعمل فولدر `ventoy` وانسخ `ventoy.json` و`autounattend-win11.xml`.
6. عدّل `__WINDOWS_ISO__` في `ventoy.json` لاسم ملف الويندوز.
7. انسخ `aether_config.json` إلى root الفلاشة.

---

## 5) البوت والاستلام

1. حط الفلاشة في اللابتوب.
2. اضغط مفتاح البوت: **F12 / F9 / F10 / F8 / Esc** حسب الماركة (HP: F9، Dell: F12، Lenovo: F12/F8، Asus: Esc/F8).
3. اختار الفلاشة (USB / UEFI: USB).
4. لو Secure Boot شغال: من Ventoy اختار **Enroll key** واعمل enroll، أو عطّل Secure Boot من الـ BIOS مؤقتًا.
5. اختار **Aether Diagnostics** (أو استنى 15 ثانية).
6. التطبيق هيبدأ لوحده:
   - فحص المواصفات (CPU/RAM/SSD/SMART/شاشة/بطارية/TPM/مفتاح ويندوز).
   - اختبار الشاشة (ألوان) — دوس/كليك للانتقال، Esc = فشل.
   - الكيبورد — دوس كل زر، أو “Fail untested keys”.
   - Touchpad — ارسم داخل المربع.
   - السماعات والمايك — شغّل النغمة، سجّل 3 ثواني، شغّل التسجيل.
   - الكاميرا — افتح المعاينة أو التقط صورة.
   - Wi-Fi / Bluetooth / USB.
   - البطارية والشاحن.
7. في الآخر:
   - شاشة ملخص فيها **الدرجة /100** و**التقييم A/B/C/D/F** و**QR**.
   - التقرير محفوظ في `Aether_Reports` على الفلاشة.
   - امسح الـ QR بالموبايل أو من صفحة الـ intake.

### ماذا يعني التقييم؟

- **A (90–100)**: جاهز للبيع.
- **B (78–89)**: جاهز مع ملاحظات بسيطة.
- **C (65–77)**: يحتاج صيانة/قطع.
- **D (50–64)**: يحتاج صيانة كبيرة.
- **F (<50)**: قطع غيار.

---

## 6) تثبيت Windows بعد الفحص

1. من شاشة الملخص دوس **Reboot** (أو أعد تشغيل الجهاز).
2. من قائمة Ventoy اختار **Install Windows**.
3. هتظهر قائمة صغيرة:
   - **Boot with template** = تثبيت أوتوماتيك **ويمسح القرص بالكامل**. استخدمها بس لو الجهاز متجهز ومفيش بيانات.
   - **Boot without template** = تثبيت ويندوز العادي (تختار أنت الأقراص).
4. التثبيت الأوتوماتيك:
   - يمسح أول قرص داخلي (مش الفلاشة).
   - يعمل EFI + MSR + Windows partitions.
   - يثبت Windows 11 Pro افتراضيًا. لو مفتاح الـ OEM بتاع اللابتوب Home، غيّر في `dist/aether_config.json`:
     ```json
     "windows_edition": "Windows 11 Home"
     ```
     و`make_usb.ps1` هيعدّل `autounattend` تلقائيًا.
   - يعمل Local Account اسمه `PRIZERO` **من غير باسورد** (الجهاز بيروح للعميل، وهو يحط الباسورد بتاعه).
   - يغيّر اسم الجهاز لـ `PZ-<serial>` من الـ BIOS.
   - يضبط التوقيت على مصر ويوقف الـ hibernation.

> **تحذير:** الـ template بيمسح القرص. خد Backup لأي بيانات مهمة قبل ما تختاره.

### نسخة Windows قانونية

المشروع **مش بيوفر نسخ كراك**. استخدم:

1. ISO رسمي من Microsoft:
   **https://www.microsoft.com/software-download/windows11**
2. فعّل بمفتاح **OEM** الموجود في BIOS اللابتوب — Aether بيستخرجه ويحطه في التقرير.
3. لو الجهاز مالوش مفتاح، اشترِ ترخيص Windows 11 Home/Pro.
4. Windows 11 بدون تفعيل ينفع للتجربة لكن فيه قيود (تخصيص، إشعارات).

> لو مفتاح الـ OEM هو Home، غيّر `windows_edition` في `dist/aether_config.json` إلى `Windows 11 Home` قبل تجهيز الفلاشة.

---

## 7) ربط الفلاشة بالسيستم بتاعك

عندك طريقتين:

### أ) QR + تقرير (بدون أي سيرفر)

الـ QR فيه JSON مختصر:

```json
{"v":1,"id":"AETH-...","sn":"...","brand":"HP","model":"...","cpu":"...","ram":"...","ssd":"...","bat":91,"grade":"A","score":100,"verdict":"READY FOR SALE"}
```

أي قارئ QR هيقرأه. تقدر تدخله يدوي في المتجر، أو تعمله Import.

### ب) ربط كامل مع المتجر (موصى به)

**الـ API جاهز ومتشغل بالفعل على Supabase:**

```
https://pywvftetgvxrkwokuckg.supabase.co/functions/v1/aether-intake
```

- التقرير بيتخزن في جدول `aether_intakes` داخل مشروع `prizero-ai-os`.
- لو السيريال موجود في `inventory_units`، الـ API بيربط التقرير بالوحدة تلقائيًا.
- لوحة متابعة سريعة:

```
https://pywvftetgvxrkwokuckg.supabase.co/functions/v1/aether-intake?view=1&token=YOUR_TOKEN
```

- التوكن موجود في `dist/aether_config.json` (مش مرفوع على GitHub العام).
- `make_usb.ps1` بينسخ `dist/aether_config.json` للفلاشة تلقائيًا.

> لو عايز تربط بـ PHP على موقعك بدل Supabase، الكود موجود في `server/` وبرضه شغال.

1. ارفع `server/intake.php` و`server/intake_view.php` على موقعك (مثلًا `https://prizero.net/aether/`).
2. افتح phpMyAdmin ونفّذ `server/schema.sql` (بيعمل جدول `aether_intakes` فقط، مش بيلمس أي جدول تاني).
3. عدّل في `intake.php`:
   - `DB_NAME`, `DB_USER`, `DB_PASS`.
   - `TOKEN` = نص طويل عشوائي (25+ حرف).
   - `BASE_URL` = رابط `intake.php`.
4. على الفلاشة، افتح `aether_config.json` وعدّل:

```json
{
  "api_url": "https://prizero.net/aether/intake.php",
  "api_token": "نفس الـ TOKEN",
  "upload_enabled": true,
  "qr_base_url": "https://prizero.net/aether/intake.php"
}
```

5. بعد كده كل استلام:
   - التقرير بيترفع تلقائيًا (لو فيه نت).
   - لو مفيش نت، بيتحفظ على الفلاشة، والـ QR بيبقى JSON.
   - لما النت يرجع، تقدر تدوس **Upload now** من شاشة الملخص.

> **مهم:** الإعدادات بتتقري من `aether_config.json` اللي في root الفلاشة قبل `/opt/aether/aether_config.json`، فمش محتاج تعيد بناء الـ ISO لما تغيّر الربط.

---

## 8) أوامر مفيدة

```bash
# فحص سريع وطباعة JSON (من غير واجهة)
sudo python3 /opt/aether/aether_diag.py --scan

# تقرير تجريبي بدون جهاز (للاختبار)
python3 /opt/aether/aether_diag.py --demo --no-gui --out /tmp/aether-demo
```

---

## 9) حل المشاكل

| المشكلة | الحل |
|---|---|
| الفلاشة مش بتظهر في البوت | عطّل **Fast Boot** و**Secure Boot** من الـ BIOS، وجرب منفذ USB 2.0. |
| Ventoy بيقول Secure Boot | من قائمة Ventoy اختار **Enroll key** → **Continue** → أعد التشغيل. |
| بيقف على شاشة Debian الصفرا (زي Dell Latitude 7410) | الفلاشة الجديدة بتفتح Aether بـ GRUB2 mode لوحدها (اسم الملف فيه `_VTGRUB2`). فلاشة قديمة: في قائمة Ventoy دوس **Ctrl+R** وبعدين Enter. |
| الشاشة سوداء بعد سطور التشغيل | استنى 3 دقايق واقفل الجهاز، وحط الفلاشة في ويندوز: فولدر `aether-logs` فيه سجل التشغيل — ابعته. وللتجربة: في الشاشة الصفرا دوس `e`، وفي سطر `linux` بدّل `quiet` بـ `nomodeset`، و F10. |
| السكربت قفل بعد ERASE وما نسخش الملفات | Ventoy اتثبّت خلاص — ماتشغلش السكربت تاني. انسخ بإيدك: `Aether-Diagnostics_VTGRUB2.iso` و `aether_config.json` على الفلاشة نفسها، و فولدر `Windows\` فيه ملف الويندوز، و فولدر `ventoy\` فيه `ventoy.json` و `autounattend-win11.xml` (وبدّل `__WINDOWS_ISO__` باسم ملف الويندوز). |
| ظهر درايف صغير اسمه VTOYEFI | عادي — جزء Ventoy للبوت. ماتلمسوش؛ الشغل كله على درايف Ventoy. |
| ظهرت قائمة «Boot with autounattend» | إنت جوه ملف الويندوز مش Aether. **Boot with** بيمسح الهارد ويسطّب ويندوز لوحده. ارجع واختار Aether. |
| Dell: SATA Operation = RAID On | سيبه زي ما هو. لو غيّرته لـ AHCI للتجربة، رجّعه RAID On قبل ما تبوّت الويندوز (وإلا شاشة زرقا). |
| Wi-Fi مش شغال | بعض الكروت محتاجة firmware غير متوفر. استخدم كابل Ethernet أو موبايل Hotspot. |
| الكاميرا مش بتظهر | جرّب “Capture snapshot” بدل المعاينة. بعض الكاميرات بتشتغل على `/dev/video1`. |
| الصوت مش شغال | اتأكد إن مفتاح Mute/GI off، وجرب “Play test tone”. |
| مفيش تقرير على الفلاشة | الفلاشة ممكن تكون امتلأت أو الـ partition مقفولة. التقرير هيكون في `/root/Aether_Reports`، انسخه. |
| Windows مش بيثبت | غيّر `Windows 11 Pro` في `autounattend-win11.xml` لاسم النسخة عندك، أو اختبر “Boot without template”. |
| Windows بيمسح القرص الغلط | الـ template بياخد أول قرص غير الفلاشة. فصل أي هارد خارجي قبل التثبيت. |
| الـ ISO مش بيتبني | تأكد إنك بتستخدم Ubuntu 22.04+ أو Debian 12، واقرأ آخر 100 سطر من الـ Action log. |

---

## 10) الأمان

- التطبيق بيعمل **كل حاجة على الفلاشة**، مش بيكتب على قرص العميل.
- الـ Windows key بيظهر في التقرير الداخلي only، ومش بيتحط في الـ QR.
- `intake.php` محمي بـ Token. غيّره وغير باسورد ويندوز الافتراضي.
- الـ autounattend فيه باسورد مكتوب؛ استخدمه مؤقتًا وغيّره بعد أول دخول.

---

## 11) الملفات المهمة

| الملف | وظيفته |
|---|---|
| `app/aether_diag.py` | التطبيق + الاختبارات + التقرير |
| `app/aether_hw.py` | قراءة المواصفات (DMI/EDID/SMART/TPM…) |
| `app/aether_qr.py` | QR encoder + PNG (بدون مكتبات خارجية) |
| `app/aether_config.json` | الإعدادات الافتراضية |
| `iso/build.sh` | بناء الـ ISO |
| `iso/config/**` | إعدادات الـ Live ISO (autologin, kiosk, mount) |
| `usb/make_usb.ps1` | تجهيز فلاشة Ventoy كاملة |
| `usb/ventoy.json` | قائمة البوت و Auto Install |
| `usb/autounattend-win11.xml` | تثبيت Windows أوتوماتيك |
| `server/intake.php` | استقبال التقارير في المتجر |
| `server/schema.sql` | جدول `aether_intakes` |
| `docs/BUGS_AND_FIXES_AR.md` | كل أخطاء الكود القديم والإصلاحات |

</div>
