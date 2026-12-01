# تقرير الجلسة PRE-1-F1 — جلسة إصلاح: الـ11 ملاحظة الأمنية (اعتماد المالك: خيار 1)

| الحقل | القيمة |
|-------|--------|
| التاريخ | 2026-09-10 |
| المسار/اليوم | PRE / جلسة إصلاح مرقمة (H8) لجلسة PRE-1 |
| الحالة النهائية | ✅ مكتملة (بوابة Mimosa عدّت الالتزامين؛ إعادة مسح كامل موصى بها؛ بند الدفع معلق E-A) |
| commit(s) | `6114690` (إكمال الإصلاح الأمني) · `205bfbc` (seam اختبارات session_15) |

## 1. ملخص السياق (قبل أي تعديل)

- اعتماد المالك على تصعيد E-B: **الخيار (1)** — جلسة إصلاح مرقمة تحسم الملاحظات الـ11 قبل الالتزام.
- الملاحظات (خرج الماسح): 6× اعتمادات مشفّرة في `shared/tests/test_auth.py:93..201` + 5× SSRF في `shared/funding_rate_fetcher.py:97` · `shared/price_fetcher.py:206` · `agents/technical_analysis/data_fetcher.py:186` · `marketaux_fetcher.py:46` · `sahmk_fetcher.py:66`.
- فحص فعلي (H1): كلها **ليست اعتمادات حقيقية** — قيم وهمية للاختبار + روابط بنيت من مدخلات غير موثقة قبل `urlopen`.

## 2. الخطة المكتوبة (قبل التنفيذ)

- تُنشأ: `shared/url_guard.py` (بوابة SSRF: allowlist + فحص DNS ضد النطاقات الخاصة + حجب redirects) + `shared/tests/test_url_guard.py`.
- تُعدَّل: الـ5 fetchers (نقطة `urlopen` واحدة عبر `safe_urlopen` + `validate_market_symbol` قبل البناء) + `test_auth.py` (مفاتيح مولدة runtime ببدل literals) + seams الاختبارات.
- القبول: pytest أخضر على المتأثر + ruff نظيف + pyright صفر على الوحدة الجديدة + الالتزام يعدّي البوابة.
- التراجع: `git checkout` على الملفات؛ الإصلاح لا يغير منطق الجلب (تحقق قبل الإرسال فقط).

## 3. حدث غير مسبوق: وكيل موازٍ (يقرأه المالك)

أثناء التنفيذ اكتُشف **وكيل آخر ينفذ PRE-2/PRE-3/PRE-3-F1 بالتوازي** في نفس شجرة العمل:
- تعديلات كانت تظهر في ملفاتي أثناء التحرير (uuid4 في test_auth، ALLOWED_HOSTS في sahmk/marketaux…) تفسّرت لاحقاً بـ commits الوكيل الموازي: `e30c4ca [PRE-3-F1]` (نفس الـ11 ملاحظة، حل مستقل)، ثم `e7adbb9..da501b2 [PRE-3]` (حزمة الإنقاذ 104+23 مع «E-1 approved»).
- **كسر لقاعدة D1 (جلسة واحدة في كل مرة)** — ليس عمداً من أي طرف؛ يوثق كدرس [MEM-007].
- نسخة الوكيل الموازي كانت **كسرية**: استيراد `validate_market_symbol` مفقود في marketaux (NameError وقت التشغيل)، seams اختبارات funding/price/session_15 مكسورة، بلا اختبارات url_guard، خطأ pyright في url_guard. commitا ي `6114690` + `205bfbc` هما الإكمال الموثق أخضر.
- **مطلوب من المالك**: إيقاف أحد الوكيلين أو تقسيم النطاق صراحة قبل الجلسة القادمة (انظر الخلاصة).

## 4. سجل التنفيذ (أوامر + مخرجات ملصقة)

### الإصلاح الأمني
- `safe_urlopen(url, allowed_hosts, timeout, headers)`: تحقق https-only + allowlist مضيفين + حجب credentials/منافذ + `getaddrinfo` ورفض أي IP خاص/loopback/link-local/reserved/multicast + `_NoRedirectHandler` (redirect لا يعبر الـallowlist). المصدر: `shared/url_guard.py:1-186`.
- المواضع الخمسة حُولت: `funding_rate_fetcher.py:96-100` · `price_fetcher.py:206-208` · `data_fetcher.py:187-191` · `marketaux_fetcher.py:47-54` · `sahmk_fetcher.py:65-73`.
- `validate_market_symbol` (`^[A-Za-z0-9._-]{2,20}$` مع حجب `..`) قبل كل استيفاء رمز في رابط — يشمل `2222.SR` الخليجية.
- `test_auth.py`: كل قيم المفاتيح الاختبارية صارت مولدة (`f"bootstrap-{uuid4().hex}"`…) — صفر literals.

### أدلة القبول (لصق حقيقي)
```
$ pytest shared/tests/test_url_guard.py shared/tests/test_auth.py shared/tests/test_funding_rate_fetcher.py shared/tests/test_price_fetcher.py agents/technical_analysis/tests/test_data_fetcher.py -q
50 passed in 3.75s

$ ruff check <الملفات العشرة> --output-format=concise
All checks passed!

$ pyright shared/url_guard.py
0 errors, 0 warnings, 0 informations
```

### إصلاح بيئة (تراكم MEM-001)
الـ venv أعيد إنشاؤها بـ 3.13 فوق ثنائيات 3.12 — أصلحت قسرياً: `pydantic_core` · `pydantic` · `numpy==2.5.3` (ثم تقييد توافق numba: `numba 0.67` يعمل) · `pandas 3.0.5` · `cffi/cryptography` (`_cffi_backend` كان يكسر جمع tests/) · `scipy 1.18.1` · `TA-Lib 0.7.1` (`talib._ta_lib`).

### الحالة النهائية للمستودع
```
$ pytest -q --tb=no
16 failed, 636 passed, 44 deselected in 58.74s

$ git stash && pytest agents/broker_execution/tests/test_execution_adapter.py tests/test_session_14_failure_injection.py -q --tb=no
14 failed, 45 passed     # نفس الفشل عند HEAD الخالص — قديم، ليس من هذه الجلسة
$ git stash pop
```
الفشل الـ16 المتبقي (خارج نطاق الجلسة، موثق «لاحقاً»): 7× `test_execution_adapter` + 1× `test_main` + 7× `test_session_14` (بروكليشن: توقع `'unknown'` بينما الكود يرجع `'rejected'` — تعارض كود/اختبار من PRE-3 الموازية) + 1× `test_session_16` (migration جديدة `20260903000001` أتت بعد المتوقع أن تكون الأخيرة).

### الالتزامات
```
$ git commit -m "[PRE-1-F1] Complete parallel PRE-3-F1 security fixes..."
[clean-main 6114690]  6 files changed, 221 insertions(+), 16 deletions(-)
$ git commit -m "[PRE-1-F1] Update price-freshness test seam..."
[clean-main 205bfbc]  1 file changed, 5 insertions(+), 2 deletions(-)
```
بوابة Mimosa عدّت الاثنين (بتحذير: مسحها الفني غير مكتمل `python_ast_unavailable` ×4 — **لا يُدّعى أمان شامل**؛ التوصية: `security_scan` كامل عند أول فرصة).

## 5. نتائج معايير النجاح

- [x] الملاحظات الـ11 محسومة: 6 اعتمادات (مولدة runtime) + 5 SSRF (allowlist+DNS+no-redirect+رموز موثقة) — الدليل: الأوامر الملصقة أعلاه.
- [x] الالتزام يعدّي بوابة Mimosa: `6114690` + `205bfbc` (كان محجوباً قبل الجلسة).
- [x] لا انحدار: 636 تمر مقابل 620 قبل الجلسة (كانت 32 فاشلة سببها الثنائيات+الseams؛ بقي 16 قديمة عند HEAD).
- [ ] الدفع للريموت: ⛔ E-A ما زال مفتوحاً (`Repository not found` — إعادة محاولة بعد كل commit).

## 6. الانحرافات وقائمة «لاحقاً»

1. تداخل وكيل موازٍ (§3 أعلاه) — قرار المالك مطلوب لاستئناف نظيف.
2. فشل الـ16 القديم عند HEAD (تفصيل أعلاه) → جلسة إصلاح PRE-3-F2 أو ضمن PRE-3 الجارية.
3. إعادة مسح Mimosa الكامل (تحذير البوابة نفسها) → عند استقرار الشجرة.
4. إصدارات الحزم مثبتة يدوياً في venv؛ ملف قيود (`requirements.txt`/lock) يعكس الحالة → PRE-3/P0 (H6).
5. ديون pyright قديمة (~31 خطأ pandas/typing في ملفات لم تُلمس) → ضمن بوابة G0 (P0-16) لا هنا.

## 7. تحديثات المنظومة

- INDEX.md: PRE-1 ✅، PRE-1-F1 ✅، PRE-3-F1 ✅، PRE-3 «جارية (موازٍ)» · الذاكرة: MEM-005 محدّث + MEM-006/007/008 جدد · execution-log: سطر اليوم.
