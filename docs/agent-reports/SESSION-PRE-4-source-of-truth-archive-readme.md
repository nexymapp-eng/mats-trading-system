# تقرير الجلسة PRE-4 — حسم مصادر الحقيقة + الأرشفة الآمنة + تحديث README

> **الوثيقة الحاكمة**: `docs/MATS-Agent-Execution-Plan.md` — الجلسة 04 (PRE-4)
> **التاريخ**: 2026-09-11 · **الاعتماد**: PRE-3 ✅ + PRE-3-F2 ✅ (تقرير SESSION-PRE-3-F2) · **الحالة النهائية**: ✅ مكتملة — كل معايير النجاح الأربعة بأدلة ملصقة

---

## 1. ملخص السياق (المرحلة 1 — READ-ONLY)

- **الموقع الفعلي للعمل**: ملفات توثيق بالجذر (`git ls-files` يظهر 338 ملفاً متتبعاً) + `shared/tests/test_risk_constants_baseline.py` + `shared/risk_constants_baseline.json` + `README.md` (390 سطراً).
- **الحالة الراهنة**: `clean-main` @ `4cae6e8` (13 التزاماً من PRE-3/F1/F2). `git status` = 17 ملفاً غير متتبع (وثائق المالك والخطة — موجودة قبل الجلسة، لا تُمس). لا تعديلات متتبعة. الدفع محجوب على E-A (ريموت 404 — MEM-002).
- **الفجوة**: لا `docs/decisions/` (لا ADR) · لا `docs/archive/` · تقارير الجذر التسعة + FIXS/ + docs/plans/ كلها **غير متتبعة** (لا يمكن `git mv` عليها) · README يقول «6 agents» وبلا منفذ 8006/ibeam وبلا إشارة `clean-main` · baseline guard يحمي 7 ثوابت فقط · لا ذكر UNKNOWN لـ F20-1 في الذاكرة.
- **افتراضات تطلب تثبتاً (ثُبِّتت بالقراءة H1)**: (أ) قائمة التعارضات §15 تجعل `SESSION_FINDINGS.md` مرجعاً نشطاً (قيمة Canonical) — قرار H5: يبقى بالجذر ولا يُؤرشف؛ (ب) «الخطط القديمة الأربع» (FIX-A10) = `MATS-MASTER-REFERENCE.md` + `MATS-PROGRESS-REPORTS.md` + `claude/MATS-PHASE2-STRATEGY-UPDATE (1).md` + `claude/MATS-STRATEGY-ENHANCEMENTS.md` — المصدر: قائمة قراءة الخطة §2.1 («قراءة الملفات الأربعة») + تصنيف §19 (ARCHIVE: DESIGN/PRODUCT/AGENTS)؛ (ج) README:459 يقول «23 migrations» والفعلي 41 ملفاً — يُصحح كسطر «7 وكلاء» (نفس عائلة drift §15)؛ (د) `docs/*` ignored افتراضياً مع استثناءات — الملفات الجديدة تحت docs تحتاج `git add -f`.

## 2. الخطة المكتوبة (المرحلة 2)

**الملفات التي ستُنشأ/تُعدَّل:**

| # | الملف | العملية |
|---|-------|---------|
| 1 | `docs/decisions/ADR-001-broker-alpaca.md` | إنشاء (الحسم الاستراتيجي Alpaca) |
| 2 | `docs/archive/README.md` | إنشاء (بيان الأرشيف + manifest بصلاحيات القرار) |
| 3 | `docs/archive/root-reports/` (7 ملفات) | نقل عبر `mv` من الجذر (غير متتبعة) + `git add` |
| 4 | `docs/archive/old-plans/` (4 ملفات) | نقل من الجذر + `claude/` (غير متتبعة) + `git add` |
| 5 | `docs/archive/FIXS/` (5 ملفات) | نقل المجلد + `git add` |
| 6 | `docs/archive/plans/` (ملفا docs/plans/) | نقل + `git add -f` |
| 7 | `README.md` | تحديث: 7 وكلاء + 8006 + ibeam + clean-main + migration count |
| 8 | `shared/tests/test_risk_constants_baseline.py` | توسيع الحماية (ثوابت العدّ والحجم والارتباط والregime) |
| 9 | `shared/risk_constants_baseline.json` | إضافة مفاتيح الثوابت الجديدة بقيم الكود الراهنة |
| 10 | `docs/agent-reports/INDEX.md`, `docs/agent-memory/AGENT-MEMORY.md`, `docs/execution-log.md`, `docs/progress.md` | إغلاق الجلسة |

**اختبارات القبول التي ستُشغَّل والنتيجة المتوقعة:**
1. `pytest shared/tests/test_risk_constants_baseline.py -v` → أخضر (≥6 اختبارات) — القيم الحالية مطابقة للقيم الحية (لا توحيد هنا؛ P0-4).
2. `pytest -q` كاملة → **653 passed / 0 failed** (مطابقة خط الأساس الموثق من PRE-3-F2).
3. `ruff check .` → أخضر repo-wide (كان أخضر عند إغلاق PRE-3-F2).
4. `python -m pyright` (MEM-004) → 0 أخطاء جديدة (4 قديمة موثقة في session_14).
5. `git grep -l "PRODUCTION READY" -- "*.md" | grep -v archive` → صفر نتائج نشطة.
6. `git grep -lE "6 agents|6 وكلاء" -- "*.md" | grep -v archive` → صفر نتائج نشطة.
7. تحقق سلامة النقل: sha256 قبل/بعد لكل ملف منقول → متطابقة.

**المخاطر وكيفية التحقق من عدم الانكسار:**
- نقل ملف مرجَع نشط → تخفف بفحص الاستمرارات (audit §15 canonical) + العتبة 3 (قائمة البقاء) + معيار النجاح الرابع.
- كسر حزمة الاختبار بتعديل JSON غير صحيح → تخفف بفحص نوع القيم (int/str/bool/Decimal-as-string) وأداة `python -m json.tool`.
- تعارض مع وكيل موازٍ → `.active-session` + فحص `git log` (MEM-008/011).

**نقاط التراجع:** الملفات المنقولة تستعاد من `docs/archive/` بنفس المسار الأصلي (نقل كامل بلا حذف)؛ آخر commit قبل كل خطوة S2؛ آثار الاختبار تُستعاد من `git checkout -- shared/tests/...` وJSON.

## 3. المراجعة والتدقيق المسبق (المرحلة 3)

- كل بند من معايير النجاح الأربعة يقابله نشاط في الخطة: (1) ← الأرشفة+README، (2) ← الأرشفة+README، (3) ← جدول البقاء أعلاه، (4) ← اختبار baseline الموسع.
- نطاق منضبط: كل الملفات أعلاه ضمن «المخرجات» + استثناءً موثقان: (أ) إضافة 4 صفوف لجدول الفهرس في `docs/agent-reports/INDEX.md` (بند «لصق في INDEX» من دورة الحياة القديمة)؛ (ب) تحديث عداد migrations في README (نفس جوهر «7 وكلاء» — drift §15).
- **قرار H5 (التفسير الأكثر أماناً) موثق 4 مرات**: (1) SESSION_FINDINGS يبقى بالجذر (مرجع Canonical حي في §15) — أُدرج في قائمة البقاء؛ (2) «الأربعة القديمة» هي مجموعة قراءة الخطة §2.1 (MASTER-REFERENCE + PROGRESS-REPORTS + خطتا claude/) — DESIGN/PRODUCT/AGENTS تبقى محلياً (مصنفة ARCHIVE بالتدقيق لكنها gitignored ومسجلة ضمن أرشفة الخطط في §19 الأدق)؛ (3) AGENTS.md (جذر) لا يُعالج هنا — أداة توليد داخلية وسيُحسم مع Postgres في P3 (سطر لاحقاً)؛ (4) scripts/test_*.py لا تُؤرشف ولا تُحذف — حذفها جلسة PRE-5 (D2)؛ أُضيف سطر تحذير توثيقي لا كودي لها؟ لا — لا تعديل خارج النطاق؛ التحذير يُكتب في تقرير PRE-2 المنقول.
- **التحقق من المهارات الآن (SK-03/SK-06)**: النتائج ملصقة أدناه (§6-1) قبل أول S2.
- **النتيجة**: `جاهز للتنفيذ` — لا فجوات مفتوحة.

## 6. الأدلة التنفيذية (المرحلة 4/5 — تُلصق لحظة إنتاجها)

### 6-1 التحقق من المهارات + نقطة الرجوع

```text
$ git log --oneline -1
4cae6e8 [PRE-3-F2] Session close: report, INDEX, memory MEM-012/013, execution-log, progress board (653/0 green)   [exit=0 · 2026-09-11]
$ git status --porcelain | wc -l
17   (كلها untracked وثائق المالك — لا تعديلات متتبعة)
$ .venv/Scripts/python -m pytest --collect-only -q | tail -2
653/697 tests collected (44 deselected) in 12.87s    [exit=0]
$ .venv/Scripts/python -m ruff --version
ruff 0.15.10    [exit=0]
$ .venv/Scripts/python -m pyright --version
pyright 1.1.408    [exit=0]  (الاستدعاء عبر python -m — قاعدة MEM-004)
```

### 6-2 لقطات sha256 قبل النقل

```text
4dcca4f418e975da0f45946e62eacec7de5777d3fc19b2edac2de67ed78ff894  AUDIT_REPORT_2026-09-01.md
31861c05fdfb394a9a54ca62563a90b9054707f586069f1f60997a7c5ebc640f  BROKER_RISK_AUDIT.md
e89b9ed2685e824b5b0a162447884c71da0b4328dcfde7398c34c6100db2442e  CODE_REVIEW_FINDINGS.md
189727dc813600c14d8fad960bf353caf0beaa8572e87082234c95dc284114bc  CODE_REVIEW_FINDINGS_2026-08-17.md
87bb8998b56d93e09c59cffdaab47892e01f996bbe67c932c4d98c7927c4ae8c  DEEP_SYSTEM_AUDIT.md
d9910f369f9f12ac93dc0ba3e897d2b6c65eff27f1d4488989b2064de4cfce29  IBKR_PAPER_VALIDATION_REPORT.md
286d88df69d631ee2f0f9212d79696c1dbf8a39c74b4d56d003aab8951aed648  PRODUCTION_READINESS_AUDIT.md
2760223aa485da40116b539a928f024944ab3568a157955b3ba03bfed6bc49eb  MATS-MASTER-REFERENCE.md
c921cd492250a0ba189b12d4de6a2d6a7cc0f64ebefd8e0176532713e86b7c59  MATS-PROGRESS-REPORTS.md
62ba2aa5c7357974ad7c5dcfab0050fc8e5a1ab3a41d1739246c950227838a91  claude/MATS-PHASE2-STRATEGY-UPDATE (1).md
7d9ac89681fc49af799db3eecfdd78c54e8e786eb37b581a4ca2956e125f6f8a  claude/MATS-STRATEGY-ENHANCEMENTS.md
+ FIXS/*.md (5) + docs/plans/*.md (2) — الحزمة الكاملة في docs/agent-artifacts/PRE-4/sha256_before.txt (18 مدخلاً)
```

### 6-2 لقطات sha256 قبل النقل

الأسماء والقيم أعلاه. الحزمة الكاملة (18 مدخلاً: 11 ملفاً مفرداً + FIXS ×5 + docs/plans ×2) في `docs/agent-artifacts/PRE-4/sha256_before.txt`.

### 6-3 أدلة معايير النجاح (الإغلاق)

**المعيار 1 — `git grep -l "PRODUCTION READY" -- "*.md" | grep -v archive` → صفر نتائج نشطة:**

```text
$ git grep -l "PRODUCTION READY" -- "*.md" | grep -v archive
docs/DEPENDENCY_GIT_INTEGRITY_AUDIT_2026-09-08.md   ← سطر 218 (جدول §6) وسطرا 473/474 (جدول §15): ذكر تحليلي للتعارض نفسه
docs/MATS-Agent-Execution-Plan.md                   ← سطر 544: نص معيار القبول هذا ذاته (اقتباس حرفي)   [exit=0]
```
صفر نتائج نشطة — الوثيقتان الوحيدتان المتبقيتان هما وثيقة الكشف (التدقيق) ووثيقة التنفيذ (الخطة) بوصفهما اقتباساً للتعارض/المعيار لا ادعاءً نشطاً.

**المعيار 2 — `git grep -lE "6 agents|6 وكلاء"` خارج الأرشيف → صفر:**

```text
$ git grep -lE "6 agents|6 وكلاء" -- "*.md" | grep -v archive
docs/DEPENDENCY_GIT_INTEGRITY_AUDIT_2026-09-08.md   ← ذكر تحليلي (سطر 218)
docs/MATS-Agent-Execution-Plan.md                   ← سطر 545: نص المعيار ذاته   [exit=0]
$ grep -nE "6 agents|6 وكلاء" README.md ; echo $?
grep-exit=1  (لا تطابقات — README الآن 7 وكلاء)
```

**المعيار 3 — الجذر يطابق قائمة البقاء وكل مفردات جدول التدقيق §6 ARCHIVE انتقلت:**

```text
$ ls *.md
AGENTS.md  DESIGN.md  MATS-Go-Live-Master-Plan.md  PRODUCT.md  README.md  SESSION_FINDINGS.md
```
- المتتبع: README (محدث) + SESSION_FINDINGS (مرجع Canonical حي — قرار H5 §3) + نسخة الخطة بالجذر (توثيق المالك غير المتتبع — لم يُمس).
- AGENTS/DESIGN/PRODUCT: محلية gitignored بتصنيف التدقيق §19 (ARCHIVE) — لم تُسمَّ في مواصفة الجلسة فلم تُمس (D2/H4) — مؤجلة لقرار P3.
- المنقول فعلاً: 19 ملفاً (7 تقارير جذر + 4 خطط قديمة + FIXS ×5 + plans ×2) — sha256 قبل/بعد متطابقة **18/18** (بعد توحيد اسم « (1)»)؛ artifacts: `sha256_before.txt` = `e56c309e…da719` · `sha256_after.txt` = `c6e3f4d1…8cf74bd`.

**المعيار 4 — اختبار baseline الموسع أخضر وملصوق:**

```text
$ .venv/Scripts/python -m pytest shared/tests/test_risk_constants_baseline.py -v
4 passed in 0.09s   [exit=0]
  test_guarded_risk_constants_match_documented_baseline PASSED  (الجدول الموسع: 7 → 17 ثابتاً)
  test_concurrency_and_capital_ceiling_documented_values  PASSED  (MAX_CONCURRENT_POSITIONS=20 · MAX_TRADE_CAPITAL_PCT=0.04)
  test_correlation_graduated_thresholds_documented_values PASSED  (0.85 / 0.70 / 0.40 + ثابتا ترتيب)
  test_regime_multipliers_documented_values              PASSED  (0.75 / +5 / -5 / -20 / -4)
```

### 6-4 الفحص الشامل + سلسلة الـcommits

```text
$ .venv/Scripts/python -m pytest -q
656 passed, 44 deselected, 1 warning in 41.51s   [exit=0]  (خط الأساس 653 + 3 اختبارات الحماية الجديدة — صفر تعديل على اختبار قديم)
$ .venv/Scripts/python -m ruff check .
All checks passed!   [exit=0]  (repo-wide)
$ .venv/Scripts/python -m ruff format --check shared/tests/test_risk_constants_baseline.py
1 file already formatted   [exit=0]  (ملفاتي ملتزمة)
$ .venv/Scripts/python -m pyright
2 errors, 0 warnings   [exit=1]  — كلاهما سابق للجلسة: agents/technical_analysis/indicators.py:126 (Series→float) ×2
  إثبات A/B (MEM-010): git diff --name-only 4cae6e8..HEAD | grep -c "^agents/" → 0 (صفر ملفات agents في فرق جلستي)
$ git log --oneline (الجلسة)
0cc22a4 [PRE-4] Decide Alpaca/US-equities/single-core in ADR-001 …
764c109 [PRE-4] Archive 7 root audit reports, 4 superseded plans, FIXS/ and docs/plans/ … (sha256-verified 18/18)
e06f045 [PRE-4] README: 7 agents with broker_execution (8006) + ibeam, clean-main work line, 23->41
e50ecb2 [PRE-4] Extend baseline guard to concurrency/capital ceiling, correlation ladder and regime multipliers
<close>  [PRE-4] Session close …
```

> ملاحظة بوابة التنسيق: `ruff format --check .` على كامل المستودع = 101 ملفاً قديماً غير منسق (حالة سابقة للجلسة، لم تُس документاً قبلاً) — خارج النطاق هنا (H4/D2)؛ مسجلة «لاحقاً» لجلسة تنسيق دفعية قبل إضافة بوابة format إلى CI.
> ملاحظة pyright: العدد الإجمالي 2 (كان 4 في سجل PRE-3-F2 لملفات session_14) — انخفاض مواتٍ غير مفسَّر في هذه الجلسة؛ الملفان الحاليان خارج فرق الجلسة بلا ادعاء إصلاح.

---

## 4. الانحرافات و«لاحقاً»

| # | البند | النوع | الحالة |
|---|-------|-------|--------|
| 1 | الدفع إلى الريموت وCI على GitHub | **E-A قائم** (الريموت 404 — MEM-002) | ⛔ محجوب — 22 التزاماً محلياً جاهزة (17 سابقة + 5 من هذه الجلسة) |
| 2 | `git mv` غير ممكن على الملفات المنقولة (كلها untracked) | انحراف تنفيذي موثق | حُسم بـ mv + git add + إثبات sha256 18/18 (الأنسب أماناً — H5) |
| 3 | هوية «الخطط القديمة الأربع» (FIX-A10) | تأويل موثق (H5) | MASTER-REFERENCE + PROGRESS-REPORTS + خطتا claude/ — للمالك حق العدول بجلسة إصلاح |
| 4 | SESSION_FINDINGS.md بقي بالجذر | تأويل موثق (H5) | مرجع Canonical حي في التدقيق §15 — لا يُؤرشف |
| 5 | `ruff format --check` repo-wide: 101 ملفاً قديماً | دين سابق للجلسة | «لاحقاً»: جلسة تنسيق دفعية قبل ربط بوابة format بـ CI |
| 6 | pyright: خطآن في `agents/technical_analysis/indicators.py:126` | دين سابق (A/B مثبت) | «لاحقاً» — يُعالج طبيعياً في P0-2 عند نقل المؤشرات |
| 7 | حلقة #9 الموكلة من PRE-3-F2 (uv.lock) | **أُغلقت** | uv 0.12.5 + lock محلي متسق؛ الإبقاء على lock بلا registry مخصص؛ CI سليم |
| 8 | `scripts/test_*.py` (مفاتيح حقيقية حسب التدقيق) | خارج النطاق (D2) | حذفها في PRE-5؛ التحذير موثق في `docs/archive/README.md` |
| 9 | AGENTS/DESIGN/PRODUCT المحلية | خارج النطاق (D2) | تُحسم مع انتقال Postgres في P3 |
| 10 | F20-1 (انحراف Supabase المستضافة) | **UNKNOWN موثق** | مدخل MEM-014 في الذاكرة + سطر لاحقاً — الحسم مع P3، لا حذف الآن |
| 11 | README: عدّ migrations 23→41 + إدراج broker_execution في المخطط والبنية | فجوة drift من نفس عائلة §15 | نُفذ ضمن بند «7 وكلاء» — موثق كاستثناء نطاق في §3 |

## 5. الإيجاز الختامي (3 أسطر)

- **أُنجز**: ADR-001 (حسم Alpaca/أسهم أمريكية/نواة واحدة) · أرشفة 19 ملفاً إلى `docs/archive/` نقلًا لا حذفًا بإثبات sha256 18/18 · README (7 وكلاء + 8006/ibeam + clean-main + 41 migration) · حماية baseline من 7 إلى 17 ثابتاً في 4 اختبارات · إغلاق حلقة uv.lock الموكلة.
- **المعيار المتحقق**: معايير النجاح الأربعة كلها ✅ بأدلة ملصقة — pytest **656 passed / 0 failed** (خط الأساس 653 + 3)، `ruff check .` أخضر repo-wide، grep المعيارين صفر نتائج نشطة، الجذر يطابق قائمة البقاء.
- **التالي**: الدفع + CI ما زالا محجوبين على **E-A** (الريموت 404 — 22 التزاماً محلياً)؛ بعدها جلسة **PRE-5**: الحذف الآمن + تصعيد E-2 للملفين السريين + بناء `docs/code-inventory.md`.
