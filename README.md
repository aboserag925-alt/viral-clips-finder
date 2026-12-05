# أداة الكليبات الفيروسية

أداة مجانية بالكامل: تدوّر بكلمة، ترتّب النتائج بعدد المشاهدات الحقيقي، تفلتر المدة والجودة، وتنزّل أحسن الكليبات من غير علامة مائية.

مفيش أي API مدفوع، مفيش كارت، ومفيش حساب محتاج تسجيل دخول.

## باختصار

أداة سطر أوامر واحدة (Python) بتلاقي الشورتس الأعلى مشاهدة على يوتيوب، تتأكد من المدة والأبعاد والعلامة المائية، وتنزّل اللي يعجبك. كل الفحص من غير أي API مدفوع أو مفتاح.

```bash
pip install -r requirements.txt
python viral_clips.py find "funny football moments" --download
```

| الأمر | بيعمل إيه |
| --- | --- |
| `find "كلمة"` | بحث يوتيوب عن شورتس وترتيبها بعدد المشاهدات |
| `channel "@handle"` | كل شورتس قناة معينة مرتبة بالمشاهدات |
| `links links.txt` | فحص وتنزيل كليبات من ملف لينكات (تيك توك مثلًا) |
| `check file.mp4` | فحص الجودة والعلامة المائية لملف عندك |

---

## 1) اللي هتحتاجه (مرة واحدة بس)

1. **Python 3.9 أو أحدث** — من python.org
2. **yt-dlp + curl_cffi** (اللي بينزّل الفيديوهات، وcurl_cffi بتخلي yt-dlp يعمل نفسه متصفح لما يوتيوب يطلب تسجيل دخول):

```
pip install -U yt-dlp curl_cffi
```

أو مرة واحدة بكل المكتبات:

```
pip install -r requirements.txt
```

> **مهم:** من غير `curl_cffi` يوتيوب هيرفض الطلب وهتلاقي رسالة `Impersonate target "chrome" is not available`. دي مش مشكلة في الأداة، دي مكتبة ناقصة، وأمر التثبيت فوق بيحلها. المكتبة ليها نسخة جاهزة لأندرويد، فبتتثبت عادي على Termux.

3. **ffmpeg** (اللي بيقيس الجودة والصوت):
   - ويندوز: نزّله من ffmpeg.org وفك الضغط، وضيف مجلد `bin` للـ PATH
   - ماك: `brew install ffmpeg`
   - لينكس: `sudo apt install ffmpeg`

اتأكد إنهم شغالين:

```
yt-dlp --version
ffmpeg -version
python -c "import curl_cffi; print('curl_cffi ok')"
```

على **Termux** (موبايل أندرويد) الأمر بيبقى:

```
pkg install python ffmpeg && pip install -U yt-dlp curl_cffi
```

وتأكد إن المكتبة اتنصّبت:

```
python -c "import curl_cffi; print(curl_cffi.__version__)"
```

---

## 2) الاستخدام

### أ) تدوير بكلمة على يوتيوب (شورتس)

```
python viral_clips.py find "funniest football moments" --min-views 1000000 --limit 5
```

الأمر ده بيعمل الآتي:
- يفتح بحث يوتيوب ويجيب الشورتس المرتبطة بالكلمة + صفحة الهاشتاج
- يجيب لكل كليب المشاهدات واللايكات والمدة والأبعاد الحقيقية
- يرمي أي كليب أقل من مليون مشاهدة، أو مش بين 5 و45 ثانية، أو أقل من 720p، أو من غير صوت
- يرتّب الباقي بعدد المشاهدات
- يطبع جدول بالنتيجة

### ب) نفس الحاجة + تنزيل الكليبات

```
python viral_clips.py find "funniest football moments" --download
```

بعد التنزيل بيقيس كل ملف بـ ffprobe، وبيشوف إذا كان فيه لوجو أو علامة مائية ثابتة في الركن.

فيه وضعين للتعامل مع اللوجو:

- **الوضع الافتراضي (تنضيف):** أي كليب فيه لوجو ثابت بيتنقل لمجلد `rejected` ومش بيتحسب في النتيجة.
- **وضع السماح (`--allow-logo`):** الكليب بيتحفظ في `clips` زي أي كليب، بس حالته في التقرير بتبقى `ok-logo` ومكتوب جنبه مكان اللوجو (مثلًا `top-left`) عشان تعرف إنه مش نضيف وتقرر بنفسك.

```
python viral_clips.py find "funniest football moments" --download --allow-logo
```

القنوات الكبيرة بتحط لوجو في الركن على أغلب كليباتها، فالوضع الافتراضي بيرفض كتير من الكليبات اللي انت عايزها. لو شفت رسالة "every downloaded clip was rejected by the watermark check"، شغّل نفس الأمر بـ `--allow-logo` وهتلاقي الكليبات محفوظة في `clips` ومعلّمة في التقرير.

### ج) تيك توك: لصق لينكات

بحث تيك توك بالكلمة مش متاح مجانًا (تيك توك بيوقّع طلبات البحث)، فالطريقة الشغالة:

1. افتح تيك توك، دوّر بالكلمة، وانسخ لينكات الكليبات اللي عجبتك
2. حطهم في ملف `links.txt` — لينك في كل سطر
3. شغّل:

```
python viral_clips.py links links.txt --download
```

الأداة بتجيب المشاهدات واللايكات من yt-dlp وبتنزّل النسخة من غير العلامة المائية.

### هـ) مصدر تاني غير يوتيوب

`find` بيدوّر على يوتيوب افتراضيًا. لو يوتيوب رفض التحميل من الشبكة اللي انت عليها (سيرفر أو VPN)، جرّب دالي موشن:

```
python viral_clips.py find "funny football fails" --source dailymotion --download
```

أو الاتنين مع بعض:

```
python viral_clips.py find "crazy driving fails" --source both --download
```

دالي موشن مجاني ومن غير مفاتيح، بس عدد الكليبات القصيرة (5-20 ثانية) فيه أقل من تيك توك ويوتيوب.

### و) قناة معينة

لو عايز كليبات قناة واحدة بالذات، مش بحث بكلمة:

```
python viral_clips.py channel "@MrBeast" --limit 5 --download
```

بيدخل على تاب الشورتس بتاع القناة، يجيب المشاهدات الحقيقية، يفلتر بنفس الفلاتر (المدة، المشاهدات، الجودة، الصوت)، ويرتّب بالمشاهدات وينزّل الأحسن.

يقبل الهاندل أو لينك القناة:

```
python viral_clips.py channel https://www.youtube.com/@MrBeast/shorts --min-views 500000
```

خيارات زيادة:

- `--include-videos` — يجيب الفيديوهات العادية كمان، مش الشورتس بس
- `--scan 40` — يفحص نتايج أكتر من القناة قبل الفلترة
- `--cookies-from-browser chrome` — لو يوتيوب طلب تسجيل دخول

### د) فحص ملف عندك

```
python viral_clips.py check clip.mp4
```

بيقولك الأبعاد والمدة والصوت والبايت ريت، وهل فيه علامة مائية ثابتة.

---

## 3) الخيارات المهمة

| الخيار | المعنى | الافتراضي |
|---|---|---|
| `--min-views` | أقل عدد مشاهدات | 1,000,000 |
| `--min-sec` / `--max-sec` | أقل وأكتر مدة بالثواني | 5 / 45 |
| `--min-like-ratio` | أقل نسبة لايكات للمشاهدات (0.01 = 1%) | 0.01 |
| `--min-height` | أقل ارتفاع للفيديو | 720 |
| `--limit` | كام كليب ننزّل | 5 |
| `--scan` | كام نتيجة نفحصها قبل الفلترة | 25 |
| `--sleep` | ثواني بين كل طلب (خليها عالية عشان ميتحظرش) | 1.2 |
| `--out` | مجلد النتيجة | ./viral_out |
| `--allow-logo` | يحفظ الكليبات اللي فيها لوجو في الركن بدل ما يرفضها (بتتعلّم `ok-logo` في التقرير) | مقفول |
| `--prefer-fresh` | ميزة بسيطة للكليبات الحديثة (آخر 30-90 يوم) | مقفول |

مثال عملي بكلمة عربية:

```
python viral_clips.py find "مواقف مضحكة كرة قدم" --min-views 500000 --max-sec 30 --limit 10 --download --out clips_football
```

---

## 4) النتيجة بتطلع فين

```
viral_out/
  clips/       الكليبات اللي عدّت كل الفلاتر
  rejected/    اللي اتنزّل بس اتّرفض (علامة مائية أو من غير صوت)
  report.csv   جدول: المشاهدات، اللايكات، النسبة، المدة، الأبعاد، اللينك، الملف
  report.json  نفس البيانات للبرمجة
```

عمود `status` في التقرير بيقول حالة كل كليب:

- `ok` — نضيف من غير لوجو
- `ok-logo` — محفوظ ومعه لوجو في الركن (لما تشغّل بـ `--allow-logo`)، وعمود `logo_flags` بيقول مكانه
- `rejected` — اترفض (لوجو أو من غير صوت) وملفه في `rejected/`

الكليبات المرفوضة بتفضل في `rejected/` في الحالتين، سواء شغّلت بـ `--allow-logo` أو من غيره.

---

## 5) لو حصلت مشكلة

**"Impersonate target \"chrome\" is not available"** أو رسالة بتقول إن `curl_cffi` ناقصة — المكتبة اللي بتخلي yt-dlp يعمل نفسه متصفح مش متثبتة. الحل:

```
pip install -U curl_cffi
```

من غيرها الأداة مش هتقدر تعدّي حاجز يوتيوب.

**ملاحظة لأصحاب الموبايل (Termux):** `curl_cffi` بتتثبت عادي على أندرويد بأمر `pip install -U curl_cffi`، وهي اللي بتخلي أوامر `find` و`channel` تشتغل من غير ما يوتيوب يرفض. لو لسه بيرفض بعد تثبيتها، جرّب شبكة تانية (بيانات الموبايل بدل الواي فاي).

**"Sign in to confirm you're not a bot"** — يوتيوب شاكك في الشبكة. الحل:

```
python viral_clips.py find "keyword" --cookies-from-browser chrome --download
```

(بدّل chrome باسم المتصفح اللي انت مسجّل بيه دخول: chrome أو firefox أو edge)

**"Your IP address is blocked"** — تيك توك بيمنع شبكات VPN ومراكز البيانات. اقفل الـ VPN وجرّب تاني.

**بطيء أو نتايج قليلة** — زوّد `--scan 40` عشان تفحص نتايج أكتر، وقلّل `--sleep` لو مستعجل (بس مش أقل من 1).

**الأداة بقت بتفشل بعد فترة** — حدّث yt-dlp: `pip install -U yt-dlp`

---

## 6) ملاحظة مهمة

الأداة بتنزّل الكليبات اللي بتلاقيها. إعادة نشر كليب مش بتاعك ممكن تجيب strike على القناة على يوتيوب أو تيك توك، أو مشكلة حقوق. الفلترة بتاعت الأداة بتحسّن الجودة، مش بتحل الحقوق. القرار والمسؤولية عليك.

---

## English summary

A single-file Python CLI that finds the most-viewed YouTube Shorts for a keyword or a whole channel, filters them by real view count, duration, resolution and a static-watermark check, then downloads the good ones. No paid API, no API keys, no login. Built on `yt-dlp` + `curl_cffi` + `ffmpeg`, runs on Windows, macOS, Linux and Termux.

```bash
pip install -r requirements.txt
python viral_clips.py find "funny football moments" --download
```
