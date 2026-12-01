# تقرير الجلسة P0-9 — FIX-A6: استعادة القفل التفاؤلي الصحيح

| الحقل | القيمة |
|-------|--------|
| **الجلسة** | رقم 14 → معرّف `P0-9` (الفهرس الرقمي §8) |
| **التاريخ** | 2026-09-12 |
| **يعتمد على** | P0-8 ✅ (تقرير `SESSION-P0-8-db-anon-elimination.md`، شجرة نظيفة عند `80de733`) |
| **الحالة النهائية** | ✅ مكتملة (تُختم في نهاية التقرير) |

---

## 1. ملخص السياق (المرحلة 1 — READ-ONLY)

- **المرجع الحاكم**: الخطة الأم `MATS-Go-Live-Master-Plan.md` §2.1 صف FIX-A6 (سطر 106): «FIX-2/FIX-3 القديمة أزالت optimistic lock بدل إصلاح NULL. المطلوب: `version NOT NULL DEFAULT 0` + كل التحديثات عبر `WHERE version = $n`» — معيار القبول: «اختبار تعارض تحديثين متزامنين يُظهر فشل أحدهما بأمان».
- **الكود القديم `shared/optimistic_lock.py`** (قراءة فعلية كاملة، 250 سطراً): `OptimisticLockError(table, record_id, expected_version, current_version)` + `optimistic_update` (يزيد version في الpayload ويشترطه في WHERE عبر عميل Supabase) + `optimistic_update_with_retry` (فكرة معياره: **منع Last-Write-Wins** — على تعارض تحديثات ثابتة يفحص تعارضاً دلالياً ويوقف بدل الكتابة العمياء؛ درس عيب S1). **هذا مرجع دلالي لا نقل أعمى**: المكدس الجديد Postgres 16 داخل compose (قرار v2.0) لا Supabase؛ العميل المباشر و`get_with_version` بالاستثناء-الابتلاع (`except Exception → return None`) لا يُنقلان.
- **الجداول المتغيرة في مخطط النواة اليوم**: `system_state` (§14.3-9، PK `key TEXT` — تُحدَّث باستمرار: trading_halt/EOD) و`go_live_checklist` (§14.3-8، PK `item_no SMALLINT` — تُحدَّث عند كل بند فحص). هما الوحيدتان الموجودتان في المكدس الجديد (P0-8). جداول التدقيق append-only (§11.2) لا تستقبل UPDATE إطلاقاً فلا version لها.
- **الفجوة**: لا يوجد أي عمود version ولا مساعد تحديث في `core/` — `core/data/` يضم `__init__.py` واختبار P0-8 البنيوي فقط. migration `20260912120000_core_init.sql` منشورة ومطبَّقة (تطبيق حي مزدوج في P0-8) — **لا تُعدَّل** (H7/§4.4-1)؛ يُنشأ migration جديد.
- **حسم مسبق (H5)**: صيغة الجلسة `WHERE id=$id` عامة بينما PK الجدولين فعلياً `key`/`item_no` — المساعد يُعامِم `pk_column` (افتراضي `id`) بشرط التحقق الصارم من معرفات SQL (`^[a-z][a-z0-9_]*$`) والقيم مرتبطة معلمات دائماً. القرار الأكثر أماناً: التعميم المُتحقَّق منه لا تخمين اسم PK.
- **حسم مسبق (H5) — لا driver جديد هذه الجلسة**: المساعد duck-typed على واجهة DBAPI الدنيا (`cursor/execute/rowcount/fetchone/description/commit/rollback`) بلا استيراد psycopg؛ اختيار الdriver وتثبيته (H6) مع طبقة الاتصال في P0-14. الدليل الحي على المحرك الحقيقي عبر `psql` داخل الحاوية (منهج P0-8 نفسه) — الاختبار الحصمي في pytest على scripted cursors.

## 2. الخطة المكتوبة (المرحلة 2)

### الملفات التي ستُنشأ/تُعدَّل
| # | الملف | العملية |
|---|-------|---------|
| 1 | `db/migrations/20260912130000_optimistic_lock_version.sql` | إنشاء — ALTER ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 0 للجدولين المتغيرين |
| 2 | `core/data/optimistic_lock.py` | إنشاء — `OptimisticLockConflict` + `optimistic_update` + `optimistic_update_with_retry` (إعادة محاولة مقصودة تعيد الحساب من الصف الطازج — منع LWW بالبناء) |
| 3 | `core/data/tests/test_optimistic_lock.py` | إنشاء — اختبارات التزامن + الحدودية + بوابات بنيوية (صفر UPDATE ملتف + سلامة migration) |
| 4 | `docs/agent-reports/SESSION-P0-9-optimistic-lock.md` | هذا التقرير |
| 5 | `docs/agent-artifacts/P0-9/` + manifest | أدلة التشغيل الحي والفحوص |
| 6 | `docs/agent-reports/INDEX.md` · `docs/progress.md` · `docs/execution-log.md` · `docs/agent-memory/AGENT-MEMORY.md` | إغلاق §0.3 |

### اختبارات القبول التي ستُشغَّل والنتيجة المتوقعة
1. `pytest core/data` → كلها خضراء (تزامن + حدودية + بنيوية ≈ 15+ اختباراً جديداً).
2. التمرين الحي: `UPDATE ... WHERE key='trading_halt' AND version=0` بعد فوز كاتب آخر → `UPDATE 0` (تعارض آمن) ثم إعادة محاولة مقصودة بإصدار طازج → `UPDATE 1`.
3. `ruff check . && ruff format --check .` → صفر أخطاء · `python -m pyright core/` → صفر أخطاء · `pytest` repo-wide منعزلة → 1015+ جديد/0 فاشل.

### المخاطر وكيف أتحقق أنه لم ينكسر
- **كسر اختبارات P0-8 البنيوية** (`test_core_init_migration.py` يتحقق من الملف الوحيد `*_core_init.sql`): migration الجديدة ملف مستقل بالتسمية القياسية — تحقق: `pytest core/data` كامل.
- **بوابة grep البنيوية تطابق docstrings** (MEM-026): ملفات الاختبار والمساعد تُكتب دون حرفيّ `UPDATE <table>` خارج نقطة الإنشاء الوحيدة؛ الفحص نفسه يجمع النمط ديناميكياً من الـmigrations.
- **pyright على Windows** (MEM-004): عبر `python -m pyright` دائماً.
- **pytest منعزلة** (MEM-024): لا تُشغَّل متوازية مع أداة ثقيلة.

### نقاط التراجع
- كل ملف جديد في commit منفصل — الرجوع = `git revert <commit>` أو حذف الملف قبل الالتزام.
- التمرين الحي على حاوية `mats-core` مؤقتة بحجم volume جديد يُدمَّر `down -v` (نفس إجراء P0-8؛ الحالة قبل الجلسة: لا حاوية ولا volume — مُثبت أعلاه).

## 3. المراجعة والتدقيق المسبق (المرحلة 3)

| بند نجاح الجلسة | النشاط المقابل في الخطة |
|----------------|--------------------------|
| migration `version NOT NULL DEFAULT 0` للجداول المتغيرة | الملف 1 + تمرين حي يطبقه ويعيد تطبيقه (idempotent) |
| مساعد تفاؤلي وحيد في `core/data/` بالصيغة الحرفية + `OptimisticLockConflict` | الملف 2 |
| اختبار تزامن: تحديثان → أحدهما يفشل بأمان + إعادة المحاولة المقصودة تنجح | الملف 3 (pytest) + التمرين الحي بجلستي psql |
| فحص بنيوي: صفر UPDATE على الجداول المشمولة خارج المساعد | اختبار بنيوي دائم داخل الملف 3 + grep حي ملصوق |

- متطلبات سابقة: P0-8 ✅ · `git status` نظيف ✅ · لا `.active-session` ولا 🔄 في INDEX (MEM-011) ✅.
- المهارات: SK-01 ✅ (Python 3.13.0) · SK-03 ✅ (pytest جمع نظيف) · SK-08 ✅ (قراءة migration المنشورة + صيغة `YYYYMMDDHHMMSS_*.sql` — وpsql غير محلي، التطبيق عبر docker exec كما وثّق P0-8).
- **نتيجة المراجعة**: جاهز للتنفيذ.

---

## 4. التنفيذ والأدلة (المرحلة 4-5)

### 4.1 المخرجات (commits متزايدة)
| Commit | المحتوى |
|--------|---------|
| `41e4791` | migration `db/migrations/20260912130000_optimistic_lock_version.sql` — `ALTER TABLE system_state / go_live_checklist ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 0` |
| `db8253b` | `core/data/optimistic_lock.py` — `OptimisticLockConflict` + `optimistic_update` (البوابة الوحيدة) + `optimistic_update_with_retry` |
| `159b818` | `core/data/tests/test_optimistic_lock.py` — 25 اختباراً (تزامن + حدودية + بنيوية) |

### 4.2 القرارات التوثيقية المحسومة (H5/H3)
1. **`pk_column` مُعامَم**: صيغة الجلسة `WHERE id=$id` عامة؛ الجدولان الفعليان PKهما `key`/`item_no`. المساعد يأخذ `pk_column` (افتراضي `id`) بتحقق صارم `^[a-z][a-z0-9_]*$` وقيم مرتبطة معلمات دائماً — التعميم المُتحقَّق منه لا تخمين اسم PK.
2. **لا driver جديد هذه الجلسة**: المساعد duck-typed على واجهة psycopg-3 الدنيا (Protocols موثقة) بلا استيراد psycopg — اختيار الdriver وتثبيته (H6) مع طبقة الاتصال في **P0-14** (لاحقاً-1). الدليل على المحرك الحقيقي عبر `psql` داخل الحاوية (منهج P0-8).
3. **إعادة المحاولة معاد الحساب فقط**: واجهة الretry تقبل `update_fn(fresh_row)` حصراً — لا تحديثات ثابتة أصلاً، فثغرة Last-Write-Wins التي دافع عنها الكود القديم (عيب S1 بفحصه الدلالي) **مستحيلة بنيوياً** في الجديد. فحص الكود القديم الدلالي لم يُنقل (غير قابل للحدوث بالتصميم).
4. **N818 مقابل الاسم الملزم**: ruff يطالب بلاحقة `Error` بينما المواصفة تلزم حرفياً `OptimisticLockConflict` (H3: المعرّفات تُنسخ من الوثيقة الحاكمة). الحل النطاقي: `# noqa: N818` على سطر التعريف + المبرر في docstring الصنف — لا تعديل على إعدادات ruff المشتركة ولا على الاسم. (MEM-029)
5. **بوابة البنيوية على نص الجلسة**: الفحص = صفر `UPDATE <جدول مشمول>` **خارج `core/data/`** (حرفياً) — ملفات الاختبار داخل `core/data/` لا تُطوَّف، والنمط يُجمَّع ديناميكياً من الـmigrations حتى لا يطوّش نفسه (MEM-026).

### 4.3 الأدلة التنفيذية

**(أ) pytest الجديدة — 36/36 في `core/data` (25 جديدة + 11 حارس P0-8):**
```
$ .venv/Scripts/python -m pytest core/data -q
....................................                                     [100%]
36 passed in 0.38s
```
سيناريو المعيار الحاكم (ملصوق من `test_two_concurrent_writers_one_loses_safely_and_deliberate_retry_wins`):
- B يكتب بإصدار متوقع 0 → يفوز (v0→v1)؛ A يكتب بإصداره العتيق 0 → `OptimisticLockConflict` (current_version=1) وكتابة B **سليمة** (لا تحديث مفقود صامت)؛ A يعيد المحاولة عمداً بإعادة حساب من الصف الطازج → ينجح (v1→v2) **مع الحفاظ على قيمة B** — النيةتان معاً.

**(ب) التمرين الحي على Postgres 16 الحقيقي** (`live-01/02` في artifacts — حاوية `mats-core` مؤقتة دُمّرت `down -v` كما وُجدت):
```
$ docker exec -i mats-core-postgres-1 psql -v ON_ERROR_STOP=1 -U mats -d mats < db/migrations/20260912120000_core_init.sql
CREATE TABLE / CREATE TABLE        exit=0
$ docker exec -i ... < db/migrations/20260912130000_optimistic_lock_version.sql
ALTER TABLE / ALTER TABLE          exit=0
$ إعادة تطبيق الاثنين
NOTICE: column "version" of relation "system_state" already exists, skipping ...
NOTICE: column "version" of relation "go_live_checklist" already exists, skipping ...   exit=0 (idempotent)
$ \d system_state → version | integer | not null | 0   ✓ (ومثلها go_live_checklist)
```
سلسلة التعارض (كل نداء psql جلسة/اتصال مستقل):
```
[setup]   INSERT trading_halt → version=0
[B فائز]  UPDATE ... WHERE key='trading_halt' AND version=0 RETURNING ...   → UPDATE 1 (v0→v1)
[A عتيق]  نفس الصف وما زال يتوقع version=0                                   → UPDATE 0  ← التعارض: خسارة آمنة
[تحقق]    SELECT → value = {"halted": true, "reason": "eod_flatten_failed"}, version=1  (كتابة B سليمة)
[A retry] قراءة الإصدار الطازج (1) ثم UPDATE ... AND version=1 RETURNING      → UPDATE 1 (v1→v2)
[نهائي]   version=2 بقيمة التصفير اليدوي — النيتان محفوظتان تاريخياً
```
وضع الأمان أثناء الحاوية healthy: `connect_ex(('127.0.0.1',5432)) = 10061` (لا منافذ منشورة — FIX-A5 باقٍ) · teardown `down -v` تم: صفر حاويات/حجم/شبكة متبقية.

**(ج) الفحص البنيوي الحرفي (خطوة 4)** — `live-03-structural-gate.txt`:
```
$ git grep -nEi "update[[:space:]]+(system_state|go_live_checklist)" -- core/ ':!core/data/*'
exit=1   ← صفر مطابقات: لا تحديث على الجداول المشمولة خارج core/data/
$ بدون إقصاء (شفافية): المطابقة الوحيدة اختبار شكل العبارة داخل core/data/tests (الدليل المصرّح به)
core/data/tests/test_optimistic_lock.py:91: "UPDATE system_state SET value = %s, version = %s "
```
وحارس بنيوي دائم مكافئ داخل pytest: `test_zero_bypassed_versioned_writes_outside_core_data` (يجمع الجداول المشمولة من الـmigrations ويطوّف `core/**/*.py` خارج `core/data/`) — أخضر.

**(د) بوابات §4.1 repo-wide** — `lint-type-final.txt`:
```
$ ruff check .                 → All checks passed!        exit=0
$ ruff format --check .        → 196 files already formatted  exit=0
$ python -m pyright core/      → 0 errors, 0 warnings, 0 informations
$ pytest -q (منعزلة — MEM-024) → 1040 passed, 44 deselected, 1 warning in 67.80s
                                 (1015 سابقة + 25 جديدة بالضبط)
```

**(هـ) ملاحظات Mimosa على الـcommits**: أقل درجة **low** — بذور random قديمة في `core/risk/tests/test_limits.py:127` و`test_sizing.py:325` (fixtures مبذورة من P0-4/P0-5، غير حاجبة، خارج نطاق هذه الجلسة — D2). لا ملاحظات على ملفات P0-9.

## 5. معايير النجاح — الحكم النهائي

- [x] **اختبار التعارض أخضر ملصوق (فشل أحدهما بأمان)** — الدليل: (أ) 36/36 pytest · (ب) التمرين الحي بجلستين على Postgres: `UPDATE 0` للعتيق وكتابة الفائز سليمة، ثم retry مقصود `UPDATE 1` — أُثبت على المحرك الحقيقي لا محاكاة فقط.
- [x] **الفحص البنيوي صفر تحديثات ملتفة** — الدليل: (ج) `git grep ... ':!core/data/*'` → exit=1 + الحارس البنيوي الدائم أخضر.

**معايير إضافية من خطوات الجلسة (كلها منفذة)**:
- [x] migration `DEFAULT 0 NOT NULL` idempotent على الجداول المتغيرة، مطبقة حياً مرتين.
- [x] مساعد واحد في `core/data/` بالصيغة الحرفية (`WHERE pk AND version` + `RETURNING`) والاستثناء المصنَّف بحقول تشخيصية.
- [x] إعادة المحاولة المقصودة تنجح (unit + حي) بلا أي ثغرة LWW.

## 6. قائمة «لاحقاً» (خارج النطاق — D2)
1. **لاحقاً-1 (P0-14)**: اختيار وتثبيت psycopg-3 (H6) مع طبقة الاتصال في `core/data/` وربط `docker-compose.core.yml` بخدمات النواة.
2. **لاحقاً-2**: بذور random المُنخفضة (LOW) في اختباري P0-4/P0-5 — تُعالج ضمن جلسة تنظيف اختبارات إن رأى المالك.

## 7. الختم

| البند | القيمة |
|-------|--------|
| **الحالة** | ✅ **مكتملة** — كل معايير النجاح بأدلة تنفيذية |
| **تصعيدات مفتوحة** | لا جديد — E-A (الريموت 404) قائم لا يمنع P0-10 · E-2 قائم (تدوير المفاتيح) |
| **اللحظة الأدق** | سلسلة التعارض الحية: كاتب عتيق على إصدار مستهلك → `UPDATE 0` بلا أي كتابة صامتة |
| **التالي** | **P0-10** (الجلسة رقم 15) — FIX-A8: VWAP جلسي مرسى على الافتتاح (يعتمد على P0-2 المكتملة) |
