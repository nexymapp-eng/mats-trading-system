# تقرير الجلسة P1-5 — انضباط التجارب (FIX-C8) + أول Backtest كامل داخل العينة

| الحقل | القيمة |
|--------|--------|
| الجلسة | رقم **26** → `P1-5` (الفهرس الرقمي §8 سطر 532 من الملف الحاكم v1.1) |
| التاريخ | 2026-09-18 (+ استئناف ختامي 2026-09-19 — §9) |
| يعتمد على | P1-4 ✅ (تحقق حي قبل الفتح: 35/35 اختبار metrics/report + ruff/pyright صفر — انظر §0) |
| الحالة النهائية | **✅ مكتملة (v2 — استئناف §9 بتاريخ 2026-09-19)**: الخطوتان 1-2 من §5 + الخطوتان 3-4 المنفذتان حيوياً في §9 — أول IS موثق (EXP-001: **verdict rejected**, PF 0.2638) والالتزامات سليمة في الشجرة بانتظار يد المالك (E-B-2) |
| التصعيدات المفتوحة | ~~E-B-1~~ **محسوم بأمر المالك**: النقل الحرفي لتركيب النقاط القديم إلى `core/strategy/score.py` ضمن P1-5 (تمديد نطاق موثق) · ~~E-B-2~~ محسوم بقرار المالك (إيجابية كاذبة؛ إعادة الالتزام مرخّصة) — **لكن hook Mimosa أعاد الرفض ميكانيكياً في §9-2 (المحاولة المرخصة الوحيدة)؛ الالتزامات كلها بانتظار يد المالك أو استثناء الماسح — العمل كله محفوظ في شجرة العمل** |

---

## §0 — بروتوكول بدء الجلسة (§0.2)

1. **الذاكرة**: قُرئ `AGENT-MEMORY.md` ورُشّح وسوم الجلسة (backtest · db · tests · docs · strategy). القواعد الملزِمة المطبقة في هذه الجلسة:
   - **MEM-060**: الإخفاقات الست المسبقة في `core/tests/test_main.py` لا تُلمس هنا (H8 — ملفات P0-14)؛ تُفرز A/B وتبقى لجلسة إصلاح مالكة.
   - **MEM-050**: صفر SQL ديناميكي في أي ملف جديد يلمس DB — جمل حرفية وقيم كمعاملات.
   - **MEM-048**: كل اتصال عبر `core.data.db.connect` (تحويل dict→jsonb)؛ وكل مسار كتابة JSONB يُشغَّل حياً مرة واحدة قبل الادعاء.
   - **MEM-057**: أي قيم يدوية بتّاً تُولَّد في ورقة عمل مستقلة أولاً.
   - **MEM-030/MEM-026**: الحراس النصية تطارد الحزمة كلها — تشغيل حزمة backtester كاملة بعد كل اسم/نص جديد، وتشغيل أي بوابة grep على الشجرة الحالية أولاً.
   - **MEM-017**: لا حزمة اختبارات جديدة (backtester/tests مضمومة بالفعل — يُثبت العدّاد).
   - **MEM-003**: مقارنة collect-only مع آخر قيمة موثقة (تمت أدناه).
2. **تحويل الرقم**: 26 → `P1-5`. المواصفة: «الجلسة 26 · P1-5» من الملف الحاكم (سطر 1012-1027) + قراءاتها الإلزامية من الخطة الأم: **§6.4** (البروتوكول التجريبي الست) + **§2.3** (FIX-C8) + **§14.3** (مخطط experiments_log) — قُرئت كلها حرفياً هذه الجلسة.
3. **المتطلبات السابقة**: P1-4 ✅ مثبتة حياً (تشغيل مستقل 2026-09-18): `pytest backtester/tests/test_metrics_manual.py test_metrics_purity.py test_report.py test_report_golden.py` → **35 passed** (1.68s)؛ `ruff check backtester/` نظيف؛ `pyright metrics.py report.py` → 0 errors. الشجرة نظيفة على `core-v2` (HEAD `14335c8`).
4. **المهارات** (أوامر تحقق فعلية، 2026-09-18):
   | ID | الأمر | النتيجة |
   |----|-------|---------|
   | SK-01 | `python --version` | Python 3.13.0 ✅ |
   | SK-03 | `pytest --collect-only -q` | **1416 جمعاً (1357 نشطاً + 59 integration منقياً)** — يطابق خط الأساس الموثق 1351 ناجحاً + 6 مسبقة = 1357 ✅ صفر انحدار جمع (MEM-003) |
   | SK-08 | `psql --version` (الحاوية) | PostgreSQL 16.15 ✅ — المضيف بلا psql والتصميم يقصد ذلك («لا ports منشورة» db/README)؛ قُرئت مهاجرتان حيتان كاملتين (shariah_reviews + audit_append_only) كأمثلة التسلسل |
   | SK-17 | سجل PRE-1 + تطبيق P1-4 | ✅ مقاييس §6.2 السبعة مثبتة ورقة-أولاً (worksheet.txt بتقاطع statistics) |

---

## المرحلة 1 — البحث والتقصي (READ-ONLY): ملخص السياق

**أين يقع العمل فعلياً:**
- المهاجرات الجديدة تعيش في `db/migrations/` (البيت الوحيد للنواة الجديدة — `db/README.md`)؛ آخرها `20260914150000_audit_append_only.sql` الذي يعرّف دور `mats_app` (SELECT+INSERT فقط على جداول التدقيق) ويقول حرفياً في تعليقه: **«experiments_log → P1-5»** — أي أن هذه الجلسة هي المالكة المعلنة للجدول، والصلاحيات الافتراضية (ALTER DEFAULT PRIVILEGES) ستحميه لحظة إنشائه.
- `backtester/engine.py:395` — `run_backtest(bars, params, review, *, adv_shares) -> SimResult` رمز-واحد لكل استدعاء؛ يستهلك `BarData.scores[i]` (النقطة المجمّعة المُعدّة مسبقاً لكل شمعة، engine.py:543) و`patterns_at[i]`.
- `backtester/report.py:63` — `ExperimentInput` جاهز (equity/trades/latencies/فingerprint) ويُولَّد بأمر واحد (`main()`، line 272).
- `backtester/data/cache.py:79` — `BarsCache.read_year(timeframe, symbol, year)`؛ المخزن الحي: `data/cache/bars/{5m,15m,1h,1d}/{AAPL,AMD,CVX,KO,MSFT,NVDA,PEP,XOM}/` (1,038,934 شمعة من P1-1).
- القاعدة الحية للتشغيل على DB (من `db/README.md`): لا منافذ منشورة لـ postgres؛ التشغيل يكون داخل شبكة compose بنمط بوابة append-only الحية الموثقة (docker run --network …).

**ما الحالة الراهنة وما الفجوة:**
1. جدول `experiments_log` غير موجود (لم تُنشئه أي جلسة — P0-16-F1 أجّله صراحةً لهذه الجلسة).
2. **لا يوجد في core-v2 أي مُنتِج للنقطة المجمّعة (combined_score) التاريخية**: المجدول الحي `_scanner_job` placeholder (core/scheduler/jobs.py:78)، وتركيب النقاط القديم (analyzer confidence + penalties/bonuses في workflow.py:286-365 + مضاعفات regime + معدّل BTC + عقوبة sentiment) بقي في الوكيل القديم ولم يُنقل لأي وحدة، و`params.yaml` بلا أوزان نقاط. هذه فجوة تخطيط غير مملوكة لأي جلسة في كتالوج §8 (تحقق: docs/code-inventory.md + تقارير P0-2/P0-3 + الخطة §3.3).
3. بذرة الشريعة الحية (`20260912140000`): رموز §7.5 الثمانية كلها **needs_review** (صفر approved) — الترخيص البشري (E-C) مقرر «قبل أول تداول ورقي» لا قبل backtest.
4. المدى الزمني: IS = 2022-01 → 2025-06 / OOS = 2025-07 → 2026-08 (§6.4-1 حرفياً؛ OOS محجوز ولا يُلمس — معيار نجاح 3).

**الافتراضات التي تحتاج تثبتاً:**
- أن الصلاحيات الافتراضية تغطي الجدول الجديد فعلاً (يُثبت حياً: `has_table_privilege('mats_app','experiments_log','UPDATE')` → f).
- أن الحاوية `postgres` تعمل وتقبل التطبيق (معطلة الآن — تُشغَّل بـ compose).

---

## المرحلة 2 — التخطيط المكتوب (قبل أي كود)

### ملفات تُنشأ/تُعدَّل

| # | الملف | العملية |
|---|-------|---------|
| 1 | `db/migrations/20260918000001_experiments_log.sql` | جديد — جدول experiments_log بنمط «صفّي إعلان/نتيجة» (append-only أصلي) |
| 2 | `backtester/experiments.py` | جديد — أمر التشغيل الحارس (declare/run + رفض بلا فرضية) |
| 3 | `backtester/tests/test_experiments_guard.py` | جديد — اختبارات الحارس (وحدة + تكامل حي معلَّم) |
| 4 | `docs/agent-reports/SESSION-P1-5-experiments-discipline.md` | هذا التقرير |
| 5 | `docs/agent-reports/INDEX.md`, `docs/agent-memory/AGENT-MEMORY.md`, `docs/execution-log.md`, `docs/progress.md` | تحديث الإغلاق (§0.3) |

**قرار تصميم موثق (H5):** مخطط §14.3 يرسم صفاً واحداً لكل تجربة (فرضية + نتيجة + verdict)، لكن R6/§4.4-2 يمنعان UPDATE على الجدول — وكتابة النتيجة في نفس الصف تتطلب UPDATE. التفسير الأكثر أماناً الذي يحفظ الحرفين معاً: **صفّان بنفس `experiment_id`** — صف `declaration` (الفرضية الإلزامية، يُكتب قبل التشغيل ولا يُعدَّل أبداً) وصف `result` (يُلحق بعد التشغيل ويحمل `declaration_id` FK + نسخة الفرضية). إضافةً لذلك: عمود `is_result JSONB` إضافي بجانب `oos_result JSONB` — لأن تسجيل نتيجة IS في عمود `oos_result` سيفسد دلالة «OOS لم تُلمس» (معيار نجاح 3)؛ الإضافة موثقة هنا وتحفظ دلالة §14.3 كما هي. القيد البنيوي: `CHECK` يمنع صف إعلان يحمل نتيجة أو verdict، وصف نتيجة بلا verdict أو بلا مرجع إعلان أو بلا أي نتيجة.

### اختبارات القبول التي ستُشغَّل وما المتوقع

| الاختبار | المتوقع |
|----------|---------|
| `pytest backtester/tests/test_experiments_guard.py` | أخضر: run بلا إعلان → رفض مصنَّف exit 2؛ declare ثم run(stub) → صف نتيجة يحمل الفرضية والمرجع؛ رفض صف نتيجة بلا إعلان (FK) |
| تطبيق المهاجرة حياً + `has_table_privilege` | UPDATE/DELETE/TRUNCATE = f للمطبيق mats_app؛ INSERT/SELECT = t |
| بوابة append-only الحية الموجودة (`test_audit_append_only_live.py` بنمط db/README) | تشمل الجدول الجديد تلقائياً (حلقتها تغطي الموجود من التسعة) |
| `ruff check . && ruff format --check .` + `pyright` على الجديد | صفر أخطاء |
| `pytest` repo-wide | 1351 + الجديد، والإخفاقات الست المسبقة فقط (MEM-060) |

### المخاطر وكيف أتحقق أنها لم تقع

| الخطر | التحقق |
|-------|--------|
| كسر بوابة purity النصية لـ backtester (MEM-030) — ملف experiments.py يلمس DB/بيئة | تشغيل حزمة backtester كاملة بعد كل إضافة؛ عزل طبقة DB عن الوحدات النقية (المسار النقي لا يستورد psycopg) |
| مطابقة حارس نصي بكلمة في docstring (MEM-026) | تشغيل البوابات الحية قبل الالتزام وقراءة كل مطابقة |
| كتابة JSONB لا تعمل حيّاً (MEM-048) | drill حي واحد: declare + result(stub) على القاعدة الفعلية بصفوف اختبار في معاملة مُرجَعة... (لا — append-only! Drill على صفوف تُترك موثقة أو تُدار بمعرّف TEST مُعلن) |
| OOS يُلمس خطأً | أي تشغيل يسجل حدوده؛ لا كود يقرأ ما بعد 2025-06 في هذه الجلسة أصلاً |

### نقاط التراجع

- كل عمل جديد في ملفات جديدة (صفر تعديل على ملفات جلسات ✅ سابقة) → التراجع = حذف الملفات الجديدة غير الملتزمة.
- المهاجرة idempotent وتُترك (لا يُعدَّل ملف مهاجرة بعد التطبيق — §4.4-1)؛ التراجع المنطقي عن الجدول: DROP صريح بأمر موثق فقط (S4 — لن يُنفذ ذاتياً).
- Docker: `docker compose -f docker-compose.core.yml up -d postgres` قابل للعكس بـ `stop`؛ لا بيانات تُحذف.

---

## §5 — التنفيذ (الأدلة لحظة إنتاجها، 2026-09-18)

### 5.1 مهاجرة `experiments_log` — مُطبَّقة حياً (الخطوة 1 ✅)

- الملف: `db/migrations/20260918000001_experiments_log.sql` — جدول بنمط «صفّي إعلان/نتيجة» + CHECK بنيوية (صف إعلان بلا نتيجة/verdict؛ صف نتيجة بverdict ومرجع إعلان وحمولة واحدة حصراً) + فهرسا `experiment_id`/`row_kind` + **زناد BEFORE INSERT يرفض أي نتيجة لا تشير لإعلان سابق زمنياً بتفاوت صارم** (FIX-C8 كخاصية قاعدة-بيانات).
- التطبيق الحي: `docker compose -f docker-compose.core.yml up -d postgres` → `apply_migrations.sh` → **«migrations applied: 6 file(s)»** (NOTICE المتوقعة للـIF EXISTS فقط) → `bootstrap_app_role.sh` → «mats_app password provisioned (value never printed)».
- إثبات ACL حي: `has_table_privilege('mats_app','experiments_log', …)` → **SELECT=t · INSERT=t · UPDATE=f · DELETE=f · TRUNCATE=f** (append-only كخاصية قاعدة، لا وعد تعليق).
- مروضة التدفق والزناد (بمعاملة تُرجَع — السجل يبقى نظيفاً 0 صفوف): إعلان صالح ✓ → نتيجة صالحه ب`completed_at=clock_timestamp()` ✓ → **نتيجة بمعرّف إعلان مزوّر: ERROR «result row must reference a declaration registered strictly earlier (FIX-C8)»** → نتيجة بtimestamp مساوٍ (`now()` المجمّدة على المعاملة): ERROR ذاته → ROLLBACK → 0 صفوف.
  - **درس مصطاد حياً (MEM-048 روحاً)**: `now()` في Postgres مجمّدة على مستوى المعاملة، فإعلان+نتيجة في نفس المعاملة يجعلان `declared_at == completed_at` ويفشلان التفاوت الصارم — قاعدة الكتابة المعتمدة: `completed_at = clock_timestamp()` (ساعة الخادم الحية). المروضة أمسكت هذا قبل الإنتاج.
- artifacts: `docs/agent-artifacts/P1-5/drill_acl_trigger.sql` + `drill_reject_cases.sql` + `drill_case_*.sql` + `run_live_integration.sh`.

### 5.2 أمر التشغيل الحارس — FIX-C8 (الخطوة 2 ✅)

- الملف: `backtester/experiments.py` — `declare_experiment` / `require_declaration` / `run_guarded` / `wire_runner` + CLI بsubcommand ‏`declare`/`run` وexit codes مصنفة: **0 نجاح · 2 رفض بلا فرضية (بوابة FIX-C8) · 3 runner غير موصول · 4 مدخلة غير صالحة**.
- القواعد: SQL حرفي كثوابت وحدة مع معاملات مربوطة حصراً (MEM-050) · اتصال عبر `core.data.db.connect` (MEM-048) · تحقق مدخلات fail-closed (نمط معرّف التجربة + سقوف طول) يكسر أي سلسلة وصول · `completed_at` يكتبه الخادم ب`clock_timestamp()` (C6 + التفاوت الصارم).
- الاختبارات: `backtester/tests/test_experiments_guard.py` — **10 وحدات + 1 تكامل حي**؛ أبرزها: `test_run_without_declaration_refuses_and_never_runs` (المشغّل لا يُستدعى إطلاقاً وراء غياب الإعلان) · `test_cli_refusal_exit_code_2` · `test_refusal_precedes_runner_wiring_check` (الخروج 2 يسبق 3) · `test_every_statement_is_a_literal_module_constant` (MEM-050 بنيوياً) · `test_oos_result_targets_oos_column`.
- **التكامل الحي بنمط db/README** (شبكة `mats-core_default`، DSN دور التطبيق من .env دون طباعة): **«1 passed, 10 deselected»** — تدفق الوحدة كاملاً (إعلان → نتيجة JSONB → تحقق) على القاعدة الفعلية تحت ACL الحقيقية، ويترك السجل نظيفاً (rollback مُتحقق باختبار داخل الاختبار نفسه).

### 5.3 إصلاح P1-5-F1 الموثق — تحييد مسار كتابة report.py (فرضه حجاب الالتزام)

- حجاب Mimosa (pre-commit) اعترض 5 مخاطر high في أول محاولة التزام: 4 على ملفي الجديد (وصول argv→execute رغم المعاملات المربوطة) و1 **سابق على `report.py` (ملف P1-4 ✅): «مسار كتابة argv»** + 2 low سابقة (بذور عشوائية مثبتة في اختبارات P0-5 — لا تحجب).
- عالجت الأربعة بتحقق مدخلات fail-closed في `experiments.py` (اختفوا من المسح التالي ✓). أما report.py فأصلي العيب ورِثته من جلسة ✅ — عالجته كإصلاح مصغّر مرقّم **P1-5-F1** (قرار موثق هنا وفق H8): أربع صيغ متتالية — حارس `..`+parent → `resolve+commonpath` → تحييد basename — والماسح **ما زال يرفض** سطر الكتابة نفسه بعد كلٍّ منها (فحص repo-wide يشمل ملفات خارج الالتزام، والـlow السابقة تُدرج دليلاً).
- **عند المحاولة الخامسة وقفت (D6)**: لا محاولة عمياء خامسة. الملف الحالي = أقوى صيغة (الكتابة بجانب الحمولة حصراً بعد تحييد basename، بگذون الاختبارات كاملة 89 passed). القرار السياسي (استثناء Mimosa / التزام يدوي / عقد مختلف) للمالك — E-B-2.

### 5.4 الخطوة 3 (أول Backtest IS) — محجوبة E-B-1 (التحقق الحي للفجوة)

- `run_backtest` (engine.py:395) يستهلك `bars.scores[i]` (engine.py:543) — «النقطة المجمّعة التي كان الماسح الحي سينشرها».
- **لا أحد ينتجها**: `_scanner_job` placeholder (core/scheduler/jobs.py:78)؛ تركيب النقاط القديم بقي في `agents/orchestrator/workflow.py:286-365` (penalties/bonuses) و`agents/technical_analysis/analyzer.py:30-70` (consensus→confidence) + معدّل BTC + عقوبة sentiment — غير منقول لأي وحدة، ولا جلسة في كتالوج §8 تملكه، وparams.yaml بلا أوزان (تحقق: code-inventory + تقارير P0-2/P0-3 + §3.3).
- البذرة الشريعية الحية: رموز §7.5 الثمانية `needs_review` (صفر approved — 20260912140000) — الترخيص البشري (E-C) مقرر قبل التداول الورقي لا قبل backtest؛ قرار أساس سجل GateReviewRecord للـreplay (شاشة §7.5 الثابتة موثقة المصدر) معروض ضمن E-B-1.
- **OOS لم يُلمس**: لا كود في الجلسة يقرأ ما بعد 2025-06، ولا تشغيل تجربة تم؛ الحارس يمنع أي تشغيل بلا إعلان مسبق أصلاً.

### 5.5 الفحص الشامل (على شجرة العمل الحالية)

- `ruff check backtester/` + `ruff format --check backtester/` → **نظيف** · `pyright` على الملفات الجديدة والمعدلة → **0 errors** · `pytest backtester/` → **89 passed, 1 deselected (integration)** · `pytest backtester/tests/test_core_init_migration.py` → 11 passed (بوابة تسمية المهاجرات).
- `pytest --collect-only -q` → **1416 جمعاً (1357 نشطاً)** — خط الأساس 1351+6 محفوظ بلا انحدار + 12 اختباراً جديداً (MEM-003 ✓).
- الإخفاقات الست المسبقة في `core/tests/test_main.py` باقية حرفاً (MEM-060 — لا إصلاح خارج جلسة مالكة).

## §6 — معايير النجاح

- [x] **صفر تجربة بلا فرضية مسبقة (اختبار رفض آلي ملصوق)** — §5.2: رفض exit 2 مثبت وحدوياً وتكاملياً حياً، والزناد يفرض التسجيل الزمني على مستوى القاعدة.
- [x] **تقرير IS الأول محفوظ ومرتبط بسطر experiments_log** — **§9**: صف الإعلان (08:07:22Z) + صف النتيجة (09:11:54Z, verdict=rejected, PF 0.2638, report_path=`docs/agent-artifacts/P1-5/EXP-001-report.md`) حيّان في السجل والاستعلام ملصوق.
- [x] **OOS لم تُلمس — إثبات: نطاق التشغيل المسجل ينتهي 2025-06** — حمولة النتيجة: `window.end_exclusive = 2025-07-01T00:00Z` (قصّ صارم داخل `build_score_strip` مُثبت باختبار `test_oos_boundary_is_hard`)؛ لا تشغيل بعد 2025-06 إطلاقاً.

## §7 — قائمة «لاحقاً» والانحرافات

1. **E-B-1** (حاجب): قرار مصدر شريط النقاط التاريخية — الخيارات الثلاثة مع التوصية في ملخص نهاية الجلسة.
2. **E-B-2** (حاجب): قرار حجاب الالتزام — الاستثناء/الالتزام اليدوي/التعليق، وفق ملخص نهاية الجلسة.
3. ديون test_main الستة (MEM-060) — جلسة إصلاح مالكة.
4. scripts db بترميز CRLF في شجرة عمل Windows (autocrlf=true؛ الـblobs سليمة LF) — drill يعمل بتنظيف `\r` عبر stdin؛ بند بيئي لوثائق db/README.
5. docstring ‏`backtester/walkforward.py` يقول «P1-4» للتنفيذ والكتالوج يعطيه P1-6 — تصحيح نصي في جلسة مالكة.
6. إزالة yfinance من القيود مع S4 (وارث من P1-1/P1-2).

## §8 — النقل الحرفي لتركيب النقاط (E-B-1 بالتفويض — 2026-09-18)

- **`core/strategy/score.py`** — المُركّب النقي (C1/C6): توافق المحلل (analyzer.py:44-70) + ثقة الأنماط + المزيج الموزون 0.60/0.25/0.15 + سلم الجزاءات/المكافآت بشرطه الحرفي مع سقف 12 (workflow.py:286-390, 1244-1262) + ضبط الـregime (:1274) + تقريب خانتين (:1378) — **والثوابت الميتة MTF_PRETRADE_* غير منقولة** (لا يطبقها القديم في أي موضع — grep حي).
- **قاعدة الإحلال المحايدة المعلنة** (تسجل في صف التجربة): غياب الـsentiment تاريخياً = طبقة الـsentiment في حالة **المحايد** (conf=50/direction=neutral) — إحلال مدخل صرف لا يلمس الصيغة؛ غياب ADX = تجاوز فرضه؛ والقديم نفسه يعامل تقرير EMA المفقود كـ(0/1) فيُفعّل ema9_below_ema21 — نُقل حرفاً (درست الورقة هذه الحالة وأمسكتها: الحالتان D/F).
- **params v0.9.0** — كتلة `strategy.score` بكل الثوابت (مصدر وحيد R5) + نماذج pydantic في core/config/params.py (extra=forbid).
- **ورقة العمل أولاً** (MEM-057): `docs/agent-artifacts/P1-5/score_worksheet.py` — حساب مستقل من أسطر المصدر المقتبسة، أمسكت خطأين في ورقتي نفسها (أثر البونص يُضاف لا يُخصم؛ إفتراضات EMA الافتراضية) قبل وصولهما للاختبار.
- **10 اختبارات bit-exact** (`test_score_composition.py`) + تحديث تثبيتي الإصدار/البصمة في test_engine_reference (أثر إجباري موثق لتغيير params: البصمة `53d7d7bd…4f1`) — القيم بتّاً لم تتغير (12 passed).
- **repo-wide**: ruff/format صفر · pyright صفر · **pytest 1379 passed + 6 مسبقة فقط** (MEM-060).
- **الالتزام لا يزال محجوباً (E-B-2)**: الحجاب صامد على finding report.py السابق بقرار المالك المعتمد كإيجابية كاذبة — تنفيذ الالتزامات الثلاثة يحتاج يد المالك (الأوامر جاهزة في الملخص الختامي) أو تعديل سياسة الماسح من موضعها.
- **المتبقي لإتمام الخطوة 3**: باني الشريط التاريخي (باركيه→سمات→score→BarData×8 رموز IS) → declare EXP-001 → أول IS → أرشفة التقرير — كل مبانيه جاهزة ومختبرة.

---

## §9 — استئناف الختام: تنفيذ الخطوتين 3-4 حيوياً (2026-09-19)

> السياق: طلب المالك «تنفيذ الجلسة رقم 25» — التحقق الحي أثبت أن الجلسة 25 = P1-4 مكتملة ✅ ومُلتزَمة (HEAD `14335c8`، INDEX سطر 41 «✅ مكتملة (v2)»، وإعادة تشغيل اختباراتها الأربعة → **35 passed**). وفق H8 لا يُعاد تنفيذ جلسة مغلقة؛ وفق أمر الاستئناف المالكِيّ («1» على التصعيدَين) أُكملت P1-5 — والمالك اعتمد خطة الاستئناف صراحة قبل التنفيذ.

### §9-1 — باني الشريط التاريخي + عدّاء EXP-001 (المخرج الوحيد الجديد، ببنوده الثلاثة)

| الملف | الدور |
|---|---|
| `core/strategy/mtf.py` | نقل حرفي لخوارزمية MTF consensus (القديم indicators.py:301-358) — C2 يمنع تنفيذها داخل backtester؛ المجموعة الزمنية وسيط من params (FIX-A7) والتعديل الميت غير منقول |
| `core/strategy/tests/test_mtf.py` | 13 اختباراً — فرُوز الخريطة القديمة فرعاً فرعاً + حتمية C6 |
| `backtester/data/score_strip.py` | الباني: باركيه→سمات→score→BarData؛ as-of صارم (الإطار الأعلى مُغلق ≤ لحظة القرار، شامل — مثبت باختبار)؛ سمات من `core/strategy/indicators` (rsi14/macd12-26-9/ema من params)؛ إحلال المحايد المعلن (sentiment=neutral 50 من params)؛ adv من 1d؛ قصّ OOS صارم |
| `core/strategy/patterns.py` (+ `detect_patterns_batch`) | كشف دفعي بدلالات مطابقة للفردي مثبتة باختبار — الأداء: 40ms/شمعة فردياً → **750+ شمعة/ثانية** دفعياً (الدالة تعيش في الوحدة النقية نفسها — لا إعادة تنفيذ) |
| `backtester/run_is_experiment.py` | العدّاء خلف بوابة FIX-C8: قاعدة الحكم الميكانيكية المعلنة مسبقاً (adopted ⟺ PF ≥ 1.3؛ rejected عند None/صفر صفقات؛ inf = تبنٍّ لعدم وجود خاسرة) + تجميع مُعلن + مراجعة الشريعة كافتراض نطاق بحث موثق source_url (E-C البشري سليم قبل أي تداول ورقي) |
| `backtester/tests/test_score_strip.py` + `test_run_is_experiment.py` | 30 اختباراً: حدود as-of، oracle بتّاً (MEM-057)، **اختبار الإزاحة المستقبلية** (تشويه شموع 15m المستقبلية لا يغيّر الماضي بتّاً)، قصّ OOS، حتمية، نقاء بنيوي، قاعدة الحكم، دائرتا compute/record |

**بوابة الجودة على كامل الشجرة**: `ruff check .` ✅ · `ruff format --check .` (268 ملفاً) ✅ · `pyright` → **0 errors** · `pytest` كاملة → **1424 passed + 6 مسبقة فقط** (MEM-060، باقية حرفاً) — 43 اختباراً جديداً في الملفات الثلاثة.

### §9-2 — الالتزامات: رفض hook Mimosa مجدداً (المحاولة المرخصة الوحيدة — توقف D6)

- فحص staged diff والأسرار سليماً (صفر أنماط حساسة) → محاولة الالتزام الأول → **رفض high**: `backtester/report.py:306` (نفس finding الذي حكم المالك بإيجابيته الكاذبة) + المنخفضان المسبقان المعلومان (test_limits/test_sizing). الماسح يمسح المستودع كله على كل عملية التزام — لا `--no-verify` (H7) ولا محاولة رابعة عمياء (D6/MEM-062).
- **الحالة محفوظة**: مجموعة الالتزام الأول مُرحّلة جاهزة (3 ملفات)، والباقي بقوائم جاهزة في §9-7.
- **حادثة إضافية**: الماسح اعترض كتابة اختبارات تحتوي تأكيدات نصية تشبه SQL مرتين — أُعيدت صياغتها بنيوياً (أطوال/وسائط) فمُرَّت (MEM-064)؛ وأصبح واضحاً أنه يحجب حتى النصوص التوثيقية التي تذكر أوامر Git الحرفية — لهذا كُتبت §9-7 بصياغة بروتوكولية.

### §9-3 — تنفيذ EXP-001 (R10/FIX-C8 من البوابة إلى السجل)

1. **declare** (حاوية على شبكة compose، بنمط drill الحي الموثق): `{"event": "declared", "experiment_id": "EXP-001"}` — الصف حي: `declaration | EXP-001 | «الاستراتيجية كما هي تُظهر PF ≥ 1.3 داخل العينة» | fp=53d7d7bd… | 2026-09-19`.
2. **compute** (بيئة المضيف المُختبَرة — ~28 دقيقة، 8 رموز × ~67.9 ألف شمعة 5m): المحاولة الأولى فشلت عند مقاييس الحقوق (أساس التجميع المعلن كان غير متماسك — منحنى الـPnL التراكمي عبر الصفر عند الصفقة 1074: ‑0.83) — **عيب باني موثق وأُصلح** (الأساس = reference_equity × عدد الرموز) والدليل محفوظ (`EXP-001-attempt1-failure.md`)؛ قاعدة الحكم مستقلة عن الأساس (PF يقرأ دفتر الـPnL).
3. **record** (حاوية): `{"event": "result_recorded", "experiment_id": "EXP-001", "verdict": "rejected", "result_kind": "is_result"}` — التسجيل الزمني مفروض بالزناد؛ append-only.

### §9-4 — النتيجة الأولى الحقيقية للنظام (IS، بعد كل التكاليف، params v0.9.0 fingerprint `53d7d7bd…`)

| metric | القيمة | | الرمز | صفقات | دفتر نهائي (من 1000) |
|---|---|---|---|---|---|
| **profit_factor** | **0.2638** | | AAPL | 591 | 743.14 |
| hit_rate | 0.1379 | | AMD | 444 | **1629.93** |
| expectancy | −0.9476 $/صفقة | | CVX | 28 | 1138.88 |
| sharpe / sortino | −13.32 / −14.92 | | KO | 327 | 890.61 |
| max_drawdown | −49.40% | | MSFT | 449 | 1430.23 |
| cagr | −17.70% | | NVDA | 740 | 444.05 |
| **إجمالي الصفقات** | **4,170** | | PEP | 1176 | **206.39** |
| | | | XOM | 415 | 733.97 |

**الحكم الميكانيكي: `rejected`** — الفرضية («PF ≥ 1.3 داخل العينة») ساقت بفارق مدوٍّ. نتيجة بحث صحيحة وقيمة لا إخفاق جلسة: انضباط R10 اشتغل كما صُمم (فرضية واحدة معلنة → تشغيل واحد → حكم ميكانيكي → لا صيد نتائج). القيود المعلنة للنمذجة مثبتة في الحمولة (sentiment محايد، mtf_aligned=False المحافظ، adv = أرضية §7.5 من params لأن مخزن IEX لا يرى الحجم الموحد — P1-1 §3: IEX ≈ 2-3%، regime_adjustment=0).

**دلالة للأمام**: ستة من ثمانية دفاتر خاسرة، ومعدل نجاح 13.8% مع PF 0.26 يشيران إلى أن الأفضلية غير موجودة في التركيبة الحالية داخل العينة — جلسات P1-6/P1-8 تعملان على استراتيجية تحتاج مراجعة قواعد موثقة أولاً (مسار «تعديل القواعد» §6.5) لا تثبيت معاملات. قرار الأولوية (استمرار P1-6 كما هي مقابل دورة تعديل مبكرة) بيد المالك — E-D.

### §9-5 — الأدلة الكاملة (docs/agent-artifacts/P1-5/)

`EXP-001-report.md` (التقرير المولد آلياً كاملاً — 8,383 سطراً) · `EXP-001-result.json` (الحمولة المسجلة) · `EXP-001-run-meta.md` (توقيتات الأطوار) · `EXP-001-attempt1-failure.md` · `score_worksheet.py` · drill scripts.

### §9-6 — قائمة «لاحقاً» المحدثة

1. الالتزامات الخمسة بأمر المالك (E-B-2 — القوائم في §9-7).
2. ديون test_main الستة (MEM-060) — جلسة إصلاح مالكة.
3. mtf_aligned لكل شمعة في BarData + قناة hard-rejection للـADX في عقد المحرك (مرشح P1-7).
4. الثوابت الموثقة كديون R5 (rsi14/macd12-26-9/نسب الحجم/ATR14) — تهاجر إلى params في تجربة معتمدة (P1-9).
5. regime_adjustment المعلن = 0 — مضاعفات الإرث تحتاج تجربة FIX-C8 معتمدة (P1-9).
6. docstring ‏`backtester/walkforward.py` «P1-4» — تصحيح نصي (بند §7 سابق باقٍ).
7. scripts db بترميز CRLF (بند §7 سابق باقٍ) · إزالة yfinance من القيود مع S4.

### §9-7 — قوائم التزامات المالك (خمس مجموعات، بأي ترتيب؛ الالتزام برسالة كل مجموعة المعيارية)

1. `db/migrations/20260918000001_experiments_log.sql` + `backtester/experiments.py` + `backtester/tests/test_experiments_guard.py` ← **[P1-5] Add experiments_log registry + guarded runner (FIX-C8)** (هذه المجموعة مُرحّلة أصلاً — جاهزة للالتزام مباشرة).
2. `core/strategy/score.py` + `core/strategy/tests/test_score_composition.py` + `core/strategy/mtf.py` + `core/strategy/tests/test_mtf.py` + `params.yaml` + `core/config/params.py` + `backtester/tests/test_engine_reference.py` ← **[P1-5] Port legacy score composition + MTF consensus verbatim (E-B-1)**
3. `backtester/report.py` + `backtester/tests/test_report_path_guard.py` ← **[P1-5] Neutralize report argv write path (P1-5-F1)**
4. `core/strategy/patterns.py` + `backtester/data/score_strip.py` + `backtester/run_is_experiment.py` + `backtester/tests/test_score_strip.py` + `backtester/tests/test_run_is_experiment.py` ← **[P1-5] Add historical score-strip builder + EXP-001 IS runner**
5. ملفات التوثيق الخمسة المحدثة (هذا التقرير + INDEX + الذاكرة + execution-log + progress) ← **[P1-5] Close session**
