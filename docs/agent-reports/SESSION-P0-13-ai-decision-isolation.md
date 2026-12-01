# تقرير الجلسة P0-13 — FIX-A9: إسكات AI عن مسار القرار + نقل news/sentiment إلى advisor/

| الحقل | القيمة |
|-------|--------|
| التاريخ | 2026-09-13 |
| رقم الجلسة | 18 |
| المعرّف | P0-13 |
| المسار/اليوم | P0 / D8 |
| الحالة النهائية | ✅ مكتملة (كل معايير النجاح الثلاثة بأدلة ملصوقة) |
| commit(s) | `3a6b084` (migration + اختباراتها) · `44762b4` (وحدة advisor + اختباراتها) · `9c802e3` (الحاكم السلوكي) · `64cb3f5` (حارس الاستيراد AST) · `72bab66` (إصلاح pyright) · `2184d3d` (إغلاق المنظومة + الأدلة — آخر جلسة-ملكية؛ يليه التزامان تدوينيان: `15d8517` ثم تصحيح جدول الهاشات هذا) |

## 1. ملخص السياق (مرحلة التقصّي — كُتب قبل أي كود)

- **المصدر الحاكم**: FIX-A9 (الخطة الأم §2.1): «حذف كاش AI من مسار القرار — "لا يُخزَّن إذا confidence ≤ 50%" يخلق انحيازاً؛ مع تحويل AI للمراقبة يصبح الكاش تقاريرياً فقط — **وحدة AI لا تستدعى من `decide()` أصلاً**». + قاعدة R7 (§1.3-6): Gemma للتقارير والتنبيهات فقط. + مواصفة الجلسة 18 (الوثيقة الحاكمة §8، الجلسة 18): إنشاء `core/advisor/` بجمع الأخبار/المشاعر كوظيفة تقارير تكتب `ai_advisory_log` (§14.3-6) فقط بميزانية `daily_budget_requests: 300`، وحذف أي استدعاء AI من مسار `decide()`/`rules_engine` بما فيه قراءة كاش الإشارات، + اختبارا الحاكم (استيراد آلي + سلوك بلا تأثير).
- **جذر الانحياز في الإرث (مقروء حرفياً)**: `shared/ai_cache.py:46-58` — `_should_skip_cache` لا يخزّن الاستجابات المحايدة ذات `confidence <= 50`، فالكاش يعرض متسلاً منحازاً للاتجاهية لمن يقرؤه. المستهلكون في الإرث: `agents/news_sentiment/analyzer.py:36-37` (يستورد `get_cached_response` + `cache_response` + `generate`)، و`agents/technical_analysis/analyzer.py`، و`agents/shariah_compliance/classifier.py`، و`agents/orchestrator/main.py` — كلها إرثية خارج `core/`.
- **الحالة الراهنة في المسار الجديد (أثبتت بgrep حي)**: `core/` نظيف **صفر استيراد** لأي وحدة AI (`ai_cache`/`ai_client`/`google.genai`) — القرار النقية `decide()` في `core/strategy/rules_engine.py:362` دالة خالصة، و`core/pipeline/` لا يحوي سوى `risk_gate.py`. **إذن FIX-A9 في المكدس الجديد = (أ) بناء طبقة advisor التقاريرية، (ب) سجن العزل الاستيرادي الحاكم يمنع أي تسرّب مستقبلاً، (ج) عدم نقل انحياز الكاش الانتقائي إطلاقاً.**
- **params.yaml v0.5.0 جاهزة**: `strategy.uses_ai_signal: false` (سطر 90) + كتلة `ai_advisor` كاملة حرفياً من §14.2 (سطور 138-142: enabled/gemma_model/daily_budget_requests: 300/writes_to_decision_path: false) — **لا تعديل مطلوب على params**.
- **هيكل core/advisor**: حزمة فارغة من P0-1 (`__init__.py` وحيد) — موضع التنفيذ.
- **migration النواة**: `db/migrations/` آخرها `20260912140000_shariah_reviews.sql` (P0-12)؛ اختبارها بنيوي بلا DB حي (التطبيق الحي P0-14) — نفس النمط سيُحاكى.
- **المرجع النقية القابلة للنقل من `agents/news_sentiment/analyzer.py`**: `_sanitize_json_response` (:181-198)، `_parse_ai_result` (:249-299)، `_neutral_ai_result` (:302-310)، `_build_news_fingerprint` (:313-329). ومن `credibility.py`: `calculate_credibility_score` (:43-87) نقية لكنها تقرأ `datetime.now()` داخلياً للحداثة — تُنقل **بساعة محقونة** (حتمية C6 + سابقة P0-2/VWAP). **لا يُنقل**: استدعاءات Gemma والكاش والتخزين (I/O إرثي) ولا المجمعات (collectors — شبكة إرثية يملكها تفكيك الوكلاء لاحقاً، D2).
- **نمط الوصول لقاعدة البيانات في core**: duck-typed psycopg-3 بلا استيراد سائق (نمط `core/data/optimistic_lock.py`) — الكاتب الجديد لـ`ai_advisory_log` يتبعه: INSERT فقط (append-only §11.2)، بلا UPDATE/DELETE.
- **إصلاح بيئة قبل البدء (موثق)**: `pandas_market_calendars` كانت غائبة من venv (خطأ جمع وحيد 1116/1160) — ثُبتت `5.4.0` وفق قيد `pyproject.toml:23` (H6: مثبتة الإصدار، مبررة: تبعية مقيدة موجودة في pyproject لجلسة P0-11؛ لا ملف قيود جديد). الجمع بعدها نظيف 1124/0 واختبارات calendar خضراء 8/8.

## 2. الخطة المكتوبة (قبل التنفيذ)

**ملفات تُنشأ/تُعدَّل:**

1. `db/migrations/20260913000000_ai_advisory_log.sql` — **جديد**: §14.3-6 حرفياً (id UUID PK, signal_id UUID, symbol TEXT, advisory_direction TEXT, advisory_confidence DECIMAL(5,2), why_wrong TEXT, created_at) — idempotent + append-only (CREATE/INSERT فقط).
2. `core/advisor/sentiment_report.py` — **جديد**: الدوال النقية المنقولة الأربع من analyzer.py (تسمية عامة، docstring يوثق مصدر السطر) + `calculate_credibility_score` بساعة محقونة.
3. `core/advisor/advisory.py` — **جديد**: `AdvisoryRecord` (dataclass بأعمدة الجدول) · `build_advisory_record` (تجميع نقي) · `check_daily_budget(used, limit)` → `AdvisoryBudgetExhausted` (مصنَّف) · `write_advisory_log(conn, record)` INSERT-only بنمط duck-typed.
4. `core/advisor/__init__.py` — **تعديل**: docstring حاكم (طبقة تقارير فقط — ممنوع استيرادها من strategy/pipeline) + exports.
5. `core/advisor/tests/test_ai_advisory_log_migration.py` — **جديد**: نمط P0-12 (وجود/تسمية/ترتيب، idempotent، أعمدة حرفية، append-only، صفر توكنات أمنية).
6. `core/advisor/tests/test_sentiment_report.py` — **جديد**: اختبارات المنقول (حالة طبيعية + حدّية + فاشلة؛ fingerprint مستقر؛ credibility بأسعار/حدود).
7. `core/advisor/tests/test_advisory.py` — **جديد**: تجميع السجل · الميزانية (رفض عند 300) · الكاتب INSERT-only عبر اتصال mock DBAPI.
8. `core/advisor/tests/test_no_decision_effect.py` — **جديد**: الاختبار السلوكي الحاكم (معيار 4): نفس مدخلات `decide()` مرتين — بواحدة توليد advisory وبواحدة advisor معطّل — قرار مطابق بتّاً + بنيوياً `DecisionInputs` لا حقل فيه advisory.
9. `core/pipeline/tests/test_ai_isolation.py` — **جديد**: الاختبار الحاكم (معيار 3) — فحص استيراد آلي (AST import-graph) يثبت أن كل ملفات `core/strategy/` و`core/pipeline/` (اختباراتها داخلة) لا تستورد أي وحدة AI/advisor — توكنات محظورة مجمّعة بالتسلسل (MEM-026).
10. `docs/agent-reports/SESSION-P0-13-ai-decision-isolation.md` — هذا التقرير.
11. `docs/agent-artifacts/P0-13/` — المخرجات الكاملة + manifest.

**لا تعديل**: `params.yaml` (الكتلتان جاهزتان v0.5.0) · `core/strategy/**` (نقية، صفر تعديل) · الوكلاء الإرثيون (ملكيتها تفكيك لاحق).

**اختبارات القبول (المعايير الثلاثة للجلسة):**

- [ ] اختبار الاستيراد أخضر ملصوق (`decide()` بلا AI) — `pytest core/pipeline/tests/test_ai_isolation.py`.
- [ ] اختبار «بلا تأثير على القرار» أخضر — `pytest core/advisor/tests/test_no_decision_effect.py`.
- [ ] `params.yaml`: `uses_ai_signal: false` + `writes_to_decision_path: false` (grep ملصوق).
- [ ] الفحص الشامل: `ruff check . && ruff format --check .` · `python -m pyright` · `pytest` منعزلة (MEM-024) — repo-wide أخضر وعدّاد الجمع يرتفع بعدد الاختبارات الجديدة (MEM-017).

**المخاطر وكيف أتحقق أنها لم تنكسر:**

1. حارس `core/strategy` النصي (صفر I/O) قد يطارد أسماء/نصوص ملفاتي الجديدة (MEM-030) → أختبر الحزمة كاملة وأختار أسماء خالية من توكنات I/O الشائعة.
2. بوابات grep قد تطارد docstrings ملفاتي (MEM-026/031) → أشغّل البوابات بـ`--untracked` واقرأ كل مطابقة.
3. ruff تصنيف core طرفاً ثالثاً (MEM-025) → أنسخ نمط كتلة الاستيراد من أقرب ملف قائم وأفحص كل ملف فوراً.
4. testpaths يشمل core منذ P0-1 (MEM-017) → أتحقق أن العدّاد repo-wide ارتفع فعلاً.

**نقاط التراجع:** commits صغيرة لكل وحدة؛ أي فشل: `git reset --hard` إلى آخر commit أخضر (الشجرة نظيفة عند البدء `da95d28`) — داخل جلسة فقط، بلا أي أثر بعيد (S1/S2).

## 3. مراجعة ما قبل التنفيذ

| معيار النجاح (المواصفة) | النشاط المقابل في الخطة | الحالة |
|---|---|---|
| اختبار الاستيراد آلي أخضر (معيار FIX-A9 الحرفي) | `core/pipeline/tests/test_ai_isolation.py` AST | ✅ مقابَل |
| اختبار سلوكي: تعطيل advisor لا يغيّر قراراً | `core/advisor/tests/test_no_decision_effect.py` | ✅ مقابَل |
| `uses_ai_signal: false` + `writes_to_decision_path: false` (grep) | موجودة في params v0.5.0 — دليل ملصوق | ✅ مقابَل |
| إنشاء `core/advisor/` وجمع المشاعر كتقارير تكتب `ai_advisory_log` فقط بميزانية 300 | `sentiment_report.py` + `advisory.py` + migration + اختباراتها | ✅ مقابَل |
| حذف أي استدعاء AI من مسار decide()/rules_engine بما فيه كاش الإشارات | الإرث لا يُنقل إليه؛ core نظيف بنيوياً + الحاكم يسجّنه | ✅ مقابَل |

- **فحص النطاق**: كل الملفات العشرة ضمن المخرجات؛ الاستثناء الوحيد خارج قائمة المخرجات = إصلاح البيئة (تثبيت تبعية مقيدة موجود أصلاً في pyproject — إصلاح بيئة بلا أثر مستودع، موثق §1).
- **المهارات**: SK-01 (3.13.0 ✅) · SK-03 (pytest 9.0.3، جمع نظيف 1124/0 ✅) · SK-08 (نمط migration محاكى من P0-12 ✅).
- **الخلاصة: جاهز للتنفيذ.**

## 4. سجل التنفيذ

| # | الخطوة | الأمر/الدليل | النتيجة | commit |
|---|--------|---------------|---------|--------|
| 1 | بدء الجلسة §0.2: الذاكرة (33 مدخلاً) · لا قفل جلسة · P0-12 ✅ · نظافة الشجرة `da95d28` | `git status --porcelain` فارغ | جاهز | — |
| 2 | **إصلاح بيئة**: خطأ جمع وحيد `ModuleNotFoundError: pandas_market_calendars` (تبعية مقيدة في `pyproject.toml:23` غائبة عن المفسّر) | `pip install "pandas-market-calendars>=5.4.0"` → 5.4.0 | جمع نظيف 1124/1168 · calendar 8/8 | — (لا أثر مستودع) |
| 3 | **وحدة 1**: migration `20260913000000_ai_advisory_log.sql` (§14.3-6 حرفياً) + اختبارها البنيوي (9 اختبارات) | `pytest core/advisor/tests/test_ai_advisory_log_migration.py -q` | **9 passed** — بعد أن أمسك الاختبار تعليقًا في SQL كتبتُه («UPDATE/DELETE ever» حرفياً في التعليق) فأعدت الصياغة (نمط MEM-026 للمرة الثالثة) | `3a6b084` |
| 4 | **وحدة 2**: `sentiment_report.py` (4 دوال منقولة حرفياً + credibility بساعة محقونة) + `advisory.py` (سجل/ميزانية/كاتب INSERT-only) + `__init__.py` حاكم + اختباران | `pytest core/advisor/tests/ -q` + `ruff check --fix` (RUF022/I001 آليتان) | **37 passed** · ruff نظيف | `44762b4` |
| 5 | **وحدة 3**: الحاكم السلوكي `test_no_decision_effect.py` (نفس المدخلات → نفس القرار مع/بدون advisor + بنيوياً لا حقل advisory في `DecisionInputs`) | `pytest core/advisor/tests/test_no_decision_effect.py -q` | **3 passed** | `9c802e3` |
| 6 | **وحدة 4**: حارس الاستيراد AST `core/pipeline/tests/test_ai_isolation.py` (فحص كل ملفات strategy+pipeline شاملة اختباراتها؛ توكنات مجمّعة بالتسلسل — MEM-026) | `pytest core/pipeline/tests/test_ai_isolation.py -q` ثم pyright | **19 passed**؛ pyright أعطى خطأ `str \| None` على `ast.ImportFrom.module` فُصل بنقيض `is not None` | `64cb3f5` + `72bab66` |
| 7 | **التحقق**: البوابات الثلاث + الفحص الشامل منعزلاً | انظر §5 والأدلة 01-05 | كلها خضراء | — |

- Mimosa hook (كل الـcommits): تعليقان **low** متكرران في `core/risk/tests/test_limits.py:127` و`test_sizing.py:325` («عشوائية غير آمنة») — عشوائية مزروعة البذرة بقصد الحتمية C6 منذ P0-4/P0-5، خارج نطاق الجلسة، لا إجراء (E-D).

## 5. نتائج معايير النجاح

- [x] **اختبار الاستيراد أخضر ملصوق (`decide()` بلا AI)** — `pytest core/pipeline/tests/test_ai_isolation.py -q` → `19 passed in 0.17s` (فحص AST آلي — لا مراجعة عينية — لكل ملفات `core/strategy/` و`core/pipeline/` شاملة الاختبارات، ضد توكنات: ai_client/ai_cache/advisor/gemma/genai/google مجمّعة بالتسلسل + اختبار تغطية يثبت أن الحارس يرى الحزمتين). **الدليل**: artifacts/04.
- [x] **اختبار «بلا تأثير على القرار» أخضر** — `pytest core/advisor/tests/test_no_decision_effect.py -q` → `3 passed in 0.09s` (نفس `DecisionInputs` مرتين: بدورة تقارير كاملة بينهما parse→build→write INSERT وبلاها → `EngineDecision` متطابق؛ + بنيوياً حقول `DecisionInputs` = {gate, pending_rows, now} بلا أي حقل advisory). **الدليل**: artifacts/04.
- [x] **`params.yaml`: `uses_ai_signal: false` + `writes_to_decision_path: false` (grep)** — `git grep --untracked -n "uses_ai_signal\|writes_to_decision_path" -- params.yaml` → سطرا 90 و142 بقيمتَي false، `exit=0`. **الدليل**: artifacts/02.
- [x] **الفحص الشامل (بوابة §4.1)**: `ruff check .` → All checks passed · `ruff format --check .` → 217 files already formatted · `pyright core/advisor core/pipeline/tests/test_ai_isolation.py` → **0 errors** (و`pyright core` كاملة → 0 errors) · `pytest -q` منعزلة → **1183 passed, 44 deselected, 0 failed** (70.52s) — الخط الأساسي 1124 + 59 جديداً = 1183 (عدّاد MEM-017 تحرك بالضبط بعدد اختبارات الجلسة). **الدليل**: artifacts/02, 03, 05.
- [x] **الخطوات 1-2 من مواصفة الجلسة** (إنشاء advisor بجمع المشاعر كتقارير تكتب `ai_advisory_log` فقط بميزانية 300 + حذف أي استدعاء AI من مسار القرار): نُفذت بإنشاء `core/advisor/` (سجل/ميزانية `check_daily_budget`/كاتب INSERT-only) + **عدم نقل** استدعاءات Gemma وكاش الإشارات إطلاقاً (مستخدمو `ai_cache/ai_client` الإرثيون محصورون في agents/ — grep موثق §1) + migration + بذرة لا شيء (الجدول فارغ بنيوياً — الكتابة عبر `write_advisory_log` فقط).

## 6. الانحرافات وقائمة «لاحقاً»

- **لا انحراف عن مخرجات المواصفة**: كل الملفات العشرة المخططة نُفذت؛ لا ملف خارج النطاق (إصلاح البيئة بلا أثر مستودع).
- **لم يُنقل (موثق عن قصد)**:
  - `build_enhanced_sentiment_response` (analyzer.py:109-178) — تشكيل استجابة API إرثي؛ قيمته مع التقارير المجدولة — **لاحقاً-1** (مع P0-14/المجدول).
  - المجمعات (`collectors/` — RSS/yahoo/binance/community، شبكة إرثية) — ملكية تفكيك الوكلاء — **لاحقاً-2** (موثق منذ الجلسة 18 في الكتالوج).
  - كاش الإشارات الانتقائي (`ai_cache`) — **لم يُنقل إطلاقاً**؛ هذا هو موضوع FIX-A9 (انحياز «لا يُخزَّن إذا confidence ≤ 50»).
- **E-D (ملاحظات Mimosa low متكررة)**: عشوائية مزروعة البذرة في اختبارات risk القديمة — مقصودة (C6)، خارج النطاق، لا إجراء.
- **فجوة منظمة اكتُشفت وأُصلحت**: `docs/progress.md` لم يُحدَّث صف P0 عند إغلاق P0-11/P0-12 (ظهرا في عدّاد الصحة فقط) — عولج في إغلاق هذه الجلسة بتحديث اللوحة حتى P0-13.
- **قاعدة المحاولات الثلاث**: لا عائق استهلك أكثر من محاولة واحدة (تعليق SQL الذي أمسكه الاختبار: إعادة صياغة فورية؛ خطأ pyright النوعي: إصلاح فوري).
- **التقويم**: D8 نُفذ في 2026-09-13 (مطابق للمرجعي D1=2026-09-13 — لا انحراف).

## 7. تحديثات المنظومة

- **INDEX.md**: صف P0-13 → ✅ مكتملة (أُزيل سطر 🔄 وقفل `.active-session`).
- **الذاكرة**: `MEM-034` (وسم deps — تبعية مقيدة غائبة عن المفسّر بعد تغير بيئة: عالج بالتثبيت وفق قيد pyproject وأعد التحقق، لا تصنفها انحدار كود) + تحديث فهرس الدروس.
- **execution-log.md**: سطر 2026-09-13 (ما أُنجز / المعيار المتحقق / ما علِق).
- **progress.md**: صف P0 محدث حتى P0-13 (مع إصلاح فجوة P0-11/P0-12) + «آخر تحديث».
- **artifacts**: `docs/agent-artifacts/P0-13/` — 5 ملفات أدلة + `manifest.json` ببصمات sha256 (لا أسرار).
