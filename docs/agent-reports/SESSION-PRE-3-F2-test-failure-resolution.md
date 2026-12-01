# تقرير الجلسة PRE-3-F2 — إصلاح الـ16 فشلاً اختبارياً القديماً

| الحقل | القيمة |
|-------|--------|
| التاريخ | 2026-09-10 |
| رقم الجلسة | جلسة إصلاح مرقمة خارج الفهرس الرقمي (مصرّحة في MEM-009 + تقرير PRE-3 §9-4 + صف INDEX) وباختيار المالك المباشر |
| المعرّف | PRE-3-F2 |
| المسار/اليوم | PRE / بعد PRE-3 ✅ محلياً |
| الحالة النهائية | ✅ مكتملة — كل معايير القبول الستة بأدلة ملصقة |
| commit(s) | `f4ad035` · `331a30c` · `284b2ef` (ثلاثة كلها عبر بوابة Mimosa بلا التفاف — H7) |

## 1. ملخص السياق (مرحلة التقصّي — قبل أي كود)

- الحالة عند البدء: `clean-main` @ `39b7dcd`، الشجرة نظيفة (0 معدل / 0 محذوف، 17 غير متتبع). الجلسات السابقة موثقة في INDEX: PRE-1/PRE-1-F1/PRE-2/PRE-3/PRE-3-F1 كلها ✅ (الدفع ⛔ على E-A: الريموت 404).
- المطلوب: إصلاح الـ16 فشلاً الموثقة (MEM-009 + تقرير PRE-3 §4-ب): `test_execution_adapter` (7) + `test_main` (1) + `test_session_14_failure_injection` (7) + `test_session_16` (1).
- التشخيص المثبت بالقراءة الفعلية (H1): الـ15 فشلاً الكودية **ليست تعارض دلالة** بين الكود والاختبار — بوابة fail-closed للإلحاق المسبق (`agents/broker_execution/execution_adapter.py:313-355`) تُرجع `rejected` قبل وصول الأمر لمسار تصنيف الوسيط، لأن الـfixtures لا تحقن عميل order-store؛ `conftest.py:10` يضبط `SUPABASE_URL=""` فيفشل `get_supabase_client()`، ومع `LIVE_TRADING_ENABLED=True` (المُرضَع في تلك الاختبارات) يُرجع السطر 345 `rejected` برسالة «Order intent persistence failed…». توقعات الاختبارات (`unknown`/`rejected` + `requires_reconciliation` وفق عيوب B1/B2/B9 في SESSION_FINDINGS) سليمة — «الـassertion عرض وليس السبب» (تدقيق 2026-09-01 P0-1 حرفياً).
- الفشل 16: `tests/test_session_16_modify_trade_rpc_defense.py:50-54` يشترط أن تكون migration الجلسة **الأخيرة** ترتيباً — أي migration أحدث تكسره بالتصميم (تدقيق 2026-09-01 P0-2).
- الافتراضات التي ثبتت: `agents/broker_execution/tests/__init__.py` موجود (وحدة قابلة للاستيراد من الجذرين) · `shared/tests/test_migration_static.py` موجود · root `conftest.py` يضبط بيئة الاختبار.

## 2. الخطة المكتوبة (قبل التنفيذ — معتمدة من المالك عبر ExitPlanMode)

- ملفات تُنشأ/تُعدَّل: `agents/broker_execution/tests/fake_order_store.py` (جديد) · `test_execution_adapter.py` · `test_main.py` · `tests/test_session_14_failure_injection.py` · `tests/test_session_16_modify_trade_rpc_defense.py` · تقرير + artifacts + ملفات المنظومة.
- اختبارات القبول: الملفات الأربعة خضراء (متوقع 92) ثم المجموعة الكاملة (متوقع 653/0) + ruff + pyright + Mimosa.
- المخاطر: تعقّد عقد `persist_order_request` فوق قدرة fake (بديل معتمد: patch نقطة `_store_client`) · حجب Mimosa مشروع → معالجة/تصعيد بلا التفاف · التراجع: `git reset --hard 39b7dcd` (لا push إطلاقاً — E-A قائم وS3 غير مسمى).

## 3. مراجعة ما قبل التنفيذ

- تغطية معايير النجاح بنداً بنداً: البنود الستة كلها لها نشاط مقابل في الخطة ✓.
- فحص النطاق: لا ملف خارج قائمة المخرجات — الاستثناء الوحيد المبرر لاحقاً: `tests/migrations/test_session22_anon_write_lockdown.py` (W292 — انظر §6-1).
- المهارات/الأدوات: pytest/ruff/pyright عاملة (من PRE-1)؛ pyright عبر `python -m pyright` (MEM-004) ✓. لا مكتبات جديدة (H6: الاعتماد الوحيد `unittest.mock` من المكتبة القياسية).

## 4. سجل التنفيذ

### 4-أ إعادة إنتاج الـ16 فشلاً (قبل أي تعديل)

```
$ pytest agents/broker_execution/tests/test_execution_adapter.py agents/broker_execution/tests/test_main.py \
      tests/test_session_14_failure_injection.py tests/test_session_16_modify_trade_rpc_defense.py -q --tb=no
16 failed, 75 passed in 5.20s        (القائمة الكاملة: docs/agent-artifacts/PRE-3-F2/failed-list-before.txt)
```

### 4-ب بناء الاختبار الوهمي (seam الاختباري)

- قراءة `order_store.py` كاملة (188 سطراً) وتحديد السطح المستخدم فعلياً: `table().select/eq/in_/execute()` · `upsert(payload, on_conflict, ignore_duplicates)` · `update().eq().eq().select()` — مع دلالتَي postgrest: upsert مع ignore_duplicates يُرجع `[]` للمكرر، وupdate بنسخة قديمة يُرجع `[]` (تعارض القفل التفاؤلي).
- **محاولة 1 (حُجبت)**: class يدوي بأسلوب query-builder — بوابة Mimosa قبل الكتابة صنّفته SQL-injection (إيجابي كاذب؛ الملف بلا أي SQL). وفق MEM-005: لا التفاف — أُعيدت الهيكلة إلى **نمط المستودع المعتمد** (MagicMock-facade مثل `_make_supabase` القائم في session_14) → عدّت البوابة.
- **محاولة 2 (خطأ مني، أُصلح فوراً)**: `KeyError('broker_orders')` — `_run_request` فهرس `tables` مباشرة دون `setdefault`؛ كشفه اختبار 92/92 فوراً وأُصلح بتعديل سطر واحد.
- الناتج: `make_fake_order_store_client()` — مصنع MagicMock بحالة داخلية يُقرأ للـassertions عبر `client.tables`، معلّق كاملاً بالtypes (§4.1) ونظيف التنسيق بالكامل (`ruff format`: 1 file already formatted).

### 4-ج الحقن في مواضع الـfixtures الثلاثة (عبر seam الـDI المصمَّم: معامل `supabase_client`)

- `test_execution_adapter.py`: fixture `fake_order_store` + حقن في **الاختبارات التسعة التي يمر مسارها فعلاً بالـstore** (7 الفاشلة + `test_gateway_not_sent_rejects_order` + `test_broker_rejection_maps_to_rejected` — هذان كانا يمران «بالصدفة» لأن كلا المسارين يُرجع rejected؛ الآن يمران لسببِهما الصحيح وتُسجَّل نتائجهما فعلياً في الـstore). **صفر تعديل على أي assertion قديم** — الدليل: `git diff 39b7dcd..HEAD | grep assert` يُظهر الأسطر الجديدة لاختبار fail-closed الجديد فقط.
- `test_main.py`: حقن عبر `patch.object(adapter, "supabase_client", make_fake_order_store_client())` (الـadapter العالمي في main.py لا يقبل constructor arg دون تعديل كود إنتاج).
- `tests/test_session_14_failure_injection.py`: حقن في `_make_adapter` (نقطة واحدة تغذي كل اختبارات broker).
- `tests/test_session_16_modify_trade_rpc_defense.py`: استبدال تأكيد «الأخيرة ترتيباً» بثابت دائم — الملف موجود + يترتب بعد سابقه `20260828000001_session11_schema_integrity.sql` (بلا حذف اختبار — §4.5؛ اسم الدالة وُثّق ليعكس المعنى الجديد).

### 4-د اختبار fail-closed الجديد (توصية التدقيق P0-1 حرفياً)

`test_persistence_failure_rejects_live_order_fail_closed` في test_execution_adapter.py: store مكسور (execute يرفع RuntimeError) + `LIVE_TRADING_ENABLED=True` → `status == "rejected"` + `"Order intent persistence failed" in reason` + `requires_reconciliation is False` + **بوابة الوسيط لم تُستدعَ إطلاقاً**. أخضر.

### 4-هـ التحقق النهائي (بعد كل التعديلات)

```
$ pytest -q                                              → 653 passed, 44 deselected, 1 warning in 31.89s
$ ruff check .                                           → All checks passed!
$ ruff format --check fake_order_store.py                → 1 file already formatted
$ python -m pyright <الملفات الخمسة>                     → 4 errors (كلها قديمة في session_14 — انظر §6-2)، صفر أخطاء جديدة
$ pytest <الملفات الأربعة> -q                            → 92 passed (كان 75 passed/16 failed)
```
الأرتيفاكتس: `docs/agent-artifacts/PRE-3-F2/` — `failed-list-before.txt` · `reproduction-4files.txt` · `after-fix-4files.txt` · `full-suite-after.txt` · `full-suite-final.txt` + manifest بالـhashes.

## 5. نتائج معايير النجاح

- [x] **`pytest -q` كاملة: 0 failed** — الدليل: `653 passed, 44 deselected, 1 warning in 31.89s` (full-suite-final.txt) — بالضبط كما خُطط (652 + الاختبار الجديد).
- [x] **الـ15 الكودية تمر بتوقعاتها الأصلية دون تعديل** — الدليل: `git diff 39b7dcd..HEAD` على الملفات الثلاثة يُظهر صفر تغيير على أي assertion قائم (أسطر assert الجديدة الوحيدة = اختبار fail-closed الجديد).
- [x] **اختبار fail-closed الجديد أخضر** — الدليل: ضمن 92/92 و653/653؛ نصه في §4-د.
- [x] **صفر كود إنتاج** — الدليل: `git diff --stat 39b7dcd..HEAD` = 6 ملفات: 4 ملفات اختبار broker/session_14/session_16 + session22 (W292) + INDEX.md (سطر القفل) — لا ملف إنتاج واحد.
- [x] **ruff + pyright نظيفة على المعدل؛ صفر أسرار؛ Mimosa بلا التفاف** — `ruff check .` أخضر بالكامل repo-wide (أُغلق W292 القديم)؛ pyright: 0 أخطاء في `fake_order_store.py`/`test_execution_adapter.py`/`test_main.py`/`test_session_16` والـ4 المتبقية قديمة عند HEAD (§6-2)؛ الالتزامات الثلاثة عدّت بوابة Mimosa بلا `--no-verify` (H7)؛ لا أسرار (ملفات اختبار فقط).
- [x] **الإغلاق**: تقرير (هذا الملف) + INDEX (✅ + إزالة 🔄) + ذاكرة (MEM-012/013) + execution-log + إزالة `.active-session`.

## 6. الانحرافات وقائمة «لاحقاً»

1. **إصلاح خارج النطاق الأصلي مبرر وموثق**: `tests/migrations/test_session22_anon_write_lockdown.py:172` — W292 (لا سطر جديد عند نهاية الملف) قديم عند HEAD وكان يُبقي `ruff check .` حاجبةً بوابة §4.1 repo-wide. سطر واحد، ملف اختباري، أُغلق بـ`284b2ef` لتكون البوابة خضراء بالكامل.
2. **pyright — 4 أخطاء قديمة في session_14** (512: subscript على Optional · 703×2: float(Decimal|None) · 729: getitem على BaseException) — أثبتت قدمها بإزاحة +8 أسطر الناتجة عن تعديلي (الاستيراد + `_make_adapter`) وبأنها خارج كل hunks تعديلي. لم تُصلح: كلها اختبارات خضراء وأناقشة typing — إصلاحها يمس ملف جلسة 14 دون حاجة (D2) — **لاحقاً**: جلسة تنظيف typing عند الحاجة.
3. **إيجابي كاذب لبوابة Mimosa قبل الكتابة** على محاولة بناء الـtest-double الأول (class يدوي بأسلوب query-builder صنّف SQL-injection بلا أي SQL) — حُل بإعادة الهيكلة لنمط MagicMock-facade المعتمد في المستودع، وموثق كدرس MEM-013. حذار البوابة العائم «python_ast_unavailable» ظهر في الالتزامات الثلاثة — عولج بمسح عميق (§7).
4. **تعارض وثائقي (E-D)**: نسخة v1.1 المسلَّمة (`go live phase/MATS-Agent-Execution-Plan-v1.1.md`) لا تحتوي §0.2-0 (بروتوكول قفل الجلسة) رغم أن MEM-011 ينسبه إليها — طُبّق القفل بحكم قاعدة منع MEM-011 (التفسير الأكثر أماناً — H5) وسُجل في MEM-012.
5. **قائمة لاحقاً**: (أ) E-A ما زال مفتوحاً — الـ16 التزاماً محلية جاهزة للدفع فور عودة الريموت، وعندها فقط بند CI الأخضر (حلقة الفشل #5 + إغلاق PRE-3 الكامل). (ب) حلقة الفشل #9 (uv.lock/قيود فضفاضة) مفتوحة من PRE-3 — مقترحة لـPRE-4. (ج) إعادة تسمية الاختبار في session_16 غيّرت اسم دالة — أي مرجع خارجي للاسم القديم غير موجود (فحص grep داخل الملف).

## 7. تحديثات المنظومة

- INDEX.md: صف PRE-3-F2 → ✅ مكتملة مع ربط هذا التقرير وإزالة سطر 🔄.
- AGENT-MEMORY.md: [MEM-012] (docs: تعارض نسخة v1.1/§0.2-0) · [MEM-013] (security: إيجابي كاذب على test-doubles اليدوية → نمط MagicMock-facade).
- execution-log.md: مدخل الجلسة (سطرا الإنجاز/المعلق).
- progress.md: تحديث صف PRE ومؤشر الاختبارات (653/0).
- قفل الجلسة: `.active-session` أُزيل عند الإغلاق (بروتوكول MEM-011).
- Mimosa deep scan: **0 ملاحظات** — job `scan-job-mtvyrh2q-03c776937fbf551c` · depth=deep · completed · seal `sha256:3dd9479e7c95826af0b8cfbe9b7356c8bbfeaf4dfc7414261f07e613d4365e28` · 669 حزمة · offlineAdvisory معلوماتي (14 حزمة/95 تنبيهاً، verdictEffect: none).
