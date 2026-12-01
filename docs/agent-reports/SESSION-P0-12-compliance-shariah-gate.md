# تقرير الجلسة P0-12 — وحدة compliance/ + جدول shariah_reviews (البوابة البشرية)

| الحقل | القيمة |
|-------|--------|
| التاريخ | 2026-09-12 |
| رقم الجلسة | 17 |
| المعرّف | P0-12 |
| المسار/اليوم | P0 / D7 |
| الحالة النهائية | ✅ مكتملة (كل معايير النجاح الثلاثة بأدلة ملصوقة) |
| commit(s) | `4fb0f84` (params v0.5.0) · `2a843e4` (migration + اختباراتها) · `8064ac5` (وحدة compliance + البوابة) · `9e8b05e` (format-only params) · `a340a7f` (إغلاق المنظومة + artifacts) |

## 1. ملخص السياق (مرحلة التقصّي — كُتب قبل أي كود)

- `core/compliance/` قائمة منذ P0-1 كهيكل فارغ: `__init__.py` وحيد بdocstring حاكم («Shariah gate: unclassified means blocked (R8); reviews are human-approved.») — لا كود.
- وكيل الشريعة القديم `agents/shariah_compliance/` يحمل المنطق المرجعي: `criteria.py:32-62` قوائم HARAM_SECTORS/HARAM_INDUSTRIES، `criteria.py:65-78` HARAM_SUBSTRINGS_INDUSTRY، و`criteria.py:96-137` الدالة النقية `check_haram_sector(sector, industry)` (قطعي للقطاع ← قطعي للصناعة ← substring للصناعة ← substring للقطاع، case-insensitive). الوكيل القديم كثيف I/O (yfinance + Supabase + Gemma) — **لا يُنقل منه إلا الفلترة الثابتة النقية**.
- المكدس الجديد: migrations النواة في `db/migrations/` (آخرها `20260912130000_optimistic_lock_version.sql` من P0-9)؛ اختبارات الـmigration بنيوية بلا DB حي؛ التطبيق الحي يأتي مع P0-14.
- نمط البوابات fail-closed قائم: `core/pipeline/risk_gate.py::run_risk_check` («the gate is agnostic») و`evaluate_cooldown` كنموذج تركيب (kernel نقي + غلاف)، و`core/pipeline/__init__.py:1` يوثق الترتيب الملزم: `signal, validate, shariah_gate, risk, size, execute, journal` — **shariah_gate قبل risk وsize حرفياً**.
- `params.yaml` عند v0.4.0 بلا كتلة compliance.

**الفجوة:** لا يوجد (أ) فلتر ثابت نقي في core/compliance، (ب) جدول `shariah_reviews` بمخطط §14.3، (ج) بوابة `compliance.gate(symbol)` fail-closed، (د) بذرة §7.5، (هـ) إثبات أن الحجب يسبق risk/sizing.

**الافتراضات التي ثُبتت خلال الجلسة:**

1. القوائم الثابتة ثوابت حاكمة → جُسدت في `params.yaml` v0.5.0 (R5 + سابقة MEM-023) وتُقرأ عبر المحمّل — صفر قوائم في الكود.
2. قائمة KNOWN_HALAL_STOCKS **لم تُنقل** (قرار موثق §6): «تجاوز معروف-الحلال» يفتح مسار القرار بلا اعتماد بشري موثق — تناقض بنيوي مع R8؛ والبوابة البشرية هي مسار التصحيح لأي إيجابية كاذبة.
3. أفق إعادة المراجعة 6 أشهر (§11.1) جُسد `compliance.shariah_gate.re_review_months: 6` — يُستهلك عند كتابة الاعتمادات (سابقة MEM-023: التثبيت قبل الحاجة).
4. جدول الاعتمادات append-only بروح §11.2: migration الجلسة CREATE+INSERT فقط (بلا UPDATE/DELETE/ALTER/DROP) والبذرة `ON CONFLICT DO NOTHING`.

## 2. الخطة المكتوبة (قبل التنفيذ)

**ملفات أُنشئت (كما خطط):**

| الملف | المحتوى |
|-------|---------|
| `db/migrations/20260912140000_shariah_reviews.sql` | جدول §14.3-5 حرفياً + بذرة §7.5 (10 رموز: 8 needs_review + JPM/BAC rejected) idempotent |
| `core/compliance/static_filters.py` | نقي: `screen_static(sector, industry, screens)` — نقل حرفي لسلوك `check_haram_sector` بقوائم من params |
| `core/compliance/gate.py` | `gate(symbol, ...)` fail-closed: فحص ثابت مُنهِك ← قراءة اعتماد تحت `run_risk_check` ← إرسال الحالات |
| `core/compliance/tests/{conftest,test_static_filters,test_gate,test_shariah_reviews_migration,test_compliance_structure}.py` | 46 اختباراً |
| `core/config/tests/test_params.py` (امتداد) | فئة `TestComplianceBlock` — 5 اختبارات |

**ملفات عُدّلت (كما خطط):** `params.yaml` (v0.5.0) · `core/config/params.py` (نماذج Compliance/ShariahGate/StaticScreens/HaramScreenEntry) · ملفات المنظومة (§7).

**نقاط التراجع:** ملفات جديدة — التراجع حذفها؛ التعديلات عبر `git checkout --`؛ آخر حالة خضراء قبل الجلسة = `99bcbb9`.

## 3. مراجعة ما قبل التنفيذ

- **تغطية معايير النجاح بنداً بنداً:** (1) اختبار الحجب المبكر → `TestGoverningEarlyBlock` + حارس ترتيب الـpipeline ✅ مخطط · (2) الجدول بالمخطط الحرفي + اختبار CHECK → `test_shariah_reviews_migration.py` ✅ مخطط · (3) بذرة §7.5 (JPM/BAC مرفوضان) → اختبارات البذرة ✅ مخطط.
- **فحص النطاق:** كل الملفات داخل «المخرجات» (core/compliance/ + migration + بذرة) باستثناء امتداد params المحتمِل منطقياً (القوائم يجب أن تسكن params وفق R5 — مبرر موثق §1-أعلاه).
- **المهارات:** SK-01/SK-03/SK-08 مثبتة من جلسات سابقة في نفس البيئة — ✅ جاهز للتنفيذ.

## 4. سجل التنفيذ

### 4.1 params.yaml v0.5.0 (commit `4fb0f84`)

- كتلة `compliance.shariah_gate`: `re_review_months: 6` + `static_screens` (1 قطاع محرم، 17 صناعة، 12 substring — منقولة **حرفياً** من `criteria.py:32-78`).
- نماذج pydantic بـ`extra="forbid"` + validators (أسماء/أسباب غير فارغة، أفق مراجعة ∈ [1, 120]) وحقل `Params.compliance`.
- تشغيل فوري بعد التعديل (المرحلة 4: تحقق بعد كل تغيير جوهري):

```
$ python -m pytest core/config -q
33 passed in 2.95s          # 28 قائمة + 5 جديدة (TestComplianceBlock)
```

### 4.2 migration shariah_reviews (commit `2a843e4`)

- `db/migrations/20260912140000_shariah_reviews.sql`: مخطط §14.3-5 حرفي (symbol PK · status CHECK ∈ approved/rejected/needs_review · debt_ratio · non_haram_income_ratio · source_url NOT NULL · reviewed_by NOT NULL · reviewed_at · next_review_due NOT NULL) + بذرة §7.5 idempotent.
- **صفر صف approved في البذرة** (برهان R8: الاعتماد بشري حصراً) — `reviewed_by='system:P0-12'` يميز البذرة الآلية عن أي اعتماد بشري.

### 4.3 وحدة compliance (commit `8064ac5`)

- `static_filters.py`: `StaticScreenResult(haram, reason)` + `screen_static(...)` — تفضيلات المطابقة الإرثية الأربعة حرفياً؛ purity: صفر I/O وحتمية C6.
- `gate.py`: `gate(symbol, *, read_review, today, timeout_s, screens, sector=None, industry=None, executor=None, logger=None)` — ترتيب الحكم: **حجب ثابت مُنهِك** (يتجاوز حتى صف approved ولا يقرأ الجدول أصلاً) ← قراءة الاعتماد تحت `run_risk_check` (فشل/timeout → `shariah_state_unavailable` حاجب) ← إرسال الحالات (unclassified/rejected/needs_review/expired/unknown). التصنيفات الثمانية ثوابت مسماة؛ `today` و`read_review` حقنان (C6 — لا ساعة داخلية ولا I/O مباشر).

### 4.4 عوائق سُجلت أولاً بأول

1. **ruff على الملفات الأولى (3 محاولات قبل الاستقرار):** TC003 (`date` إلى TYPE_CHECKING) · F401 (`RiskCheckAvailable` غير مستخدم) · RUF022 (ترتيب `__all__`) · RUF002 (`×` في docstring) — كلها نمطية وحُسمت بأمر `ruff --fix` + تعديل يدوي واحد. **الدرس المطبق (MEM-025):** تشغيل ruff فور كل ملف جديد.
2. **حارس P0-7 البنيوي أمسك توكن "override" في موثقاتي** (`gate.py:23,191` و`static_filters.py:54` — «cannot override it») — تكرار عملي لسابقة MEM-026 (الحارس يقرأ كل نص الملف خارج risk/config حتى التعليقات). الحل: إعادة صياغة إلى «cannot lift it» — **الحارس لم يُلمس** (صرامته سليمة). الفشل التشغيلي الكامل ظهر في repo-wide الأول (1 failed 1123)، وبعد إعادة الصياغة: أخضر.
3. **انعكاس منطق سائق الاختبار الحاكم** (كتبتُ `if not verdict.allowed: risk/sizing()` فانفصل التوقع عن التنفيذ في الاتجاهين) — أمسكه الاختبار نفسه فوراً؛ الصواب `if verdict.allowed` (المحاكاة الحرفية لتركيب الـpipeline: المحجوب يتوقف، المسموح يمر). أُصلح قبل أي اعتماد.
4. **`git grep --untracked` بعد النمط = خطأ** (`fatal: unable to resolve revision: --untracked`) — الخيار يجب أن يسبق النمط (`git grep --untracked -nEi ...`) كما في أدلة P0-11؛ سُجل MEM-033.
5. **فشل عابر وحيد في repo-wide** (1 failed/1123 ثم 1124/0 بتشغيلات متتالية بلا أي تغيير كودي بينها) — أُعيد الاختبار منفرداً: ناجح؛ وهي `test_performance_sc_003` الإرثية المعروفة (تكرار ثانٍ موثق لسابقة MEM-032 — عتبة زمنية حائطية تحت حمل التشغيل الكامل).

## 5. نتائج معايير النجاح (القائمة الكاملة من مواصفة الجلسة)

- [x] **اختبار الحجب المبكر أخضر (الحجب يسبق risk/sizing — إثبات ترتيب ملصوق)**

```
$ python -m pytest "core/compliance/tests/test_gate.py::TestGoverningEarlyBlock" -v
test_unapproved_symbol_blocks_before_risk_and_sizing PASSED   # رمز بلا صف → محجوب؛
                                                              # spy calls == ["review_read"] فقط
test_approved_symbol_lets_risk_and_sizing_run     PASSED     # الوجه الموجب: approved →
                                                              # ["review_read","risk","sizing"]
```
  إثبات الترتيب على مستويين: (أ) سائق الاختبار يحاكي التركيب الملزم حرفياً — البوابة أولاً وحكمها وحده يقرر تشغيل ما بعدها؛ (ب) حارس بنيوي دائم `test_mandated_pipeline_order_puts_shariah_gate_before_risk_and_size` يقرأ docstring التركيب المثبت منذ P0-1 (`signal, validate, shariah_gate, risk, size, execute, journal`) ويؤكد موضع shariah_gate قبل risk وsize — أي تحريف مستقبلي للترتيب يحمرّ CI. التركيب الفعلي الكامل ملك P0-14 (D2 — لا نقل مهمة).

- [x] **الجدول موجود بالمخطط الحرفي + اختبار CHECK للحالات**

```
$ python -m pytest core/compliance/tests/test_shariah_reviews_migration.py -q
13 passed                    # الأعمدة الثمانية حرفياً · CHECK domain كامل ·
                             # idempotent (IF NOT EXISTS) · append-only (لا UPDATE/DELETE/ALTER/DROP)
                             · صفر توكنات أمنية محظورة · التسمية والتسلسل الزمني
```
  البند الحرفي: `status TEXT NOT NULL CHECK (status IN ('approved', 'rejected', 'needs_review'))` — مطابق §14.3-5 قيمةً قيمة (اختبار `test_status_check_constraint_matches_plan_domain`).

- [x] **قائمة §7.5 مزروعة بحالات صحيحة (JPM/BAC مرفوضان)**

```
$ python -m pytest core/compliance/tests/test_shariah_reviews_migration.py -q -k "seed"
...                          # test_seed_covers_the_full_start_list_with_correct_statuses PASSED:
                             # needs_review = {AAPL,MSFT,NVDA,AMD,XOM,CVX,KO,PEP} · rejected = {JPM,BAC}
                             # test_seed_contains_zero_approved_rows PASSED: 10 صفوف، صفر approved
                             # test_seed_rows_carry_evidence_pointer_reviewer_and_due_date PASSED:
                             # كل صف يحمل مصدر §7.5 + reviewed_by=system:P0-12 + due=2026-09-12
```

- [x] **الاختبار الحاكم من الخطوة 5 كاملاً:** رمز غير معتمد محجوب قبل أي فحص آخر (أعلاه) + **رمز منتهي المراجعة يُحجب**:

```
test_expired_approval_is_blocked PASSED   # approved + next_review_due < today →
                                          # BLOCK_REVIEW_EXPIRED مع التاريخ بالتفصيل
test_due_date_boundary_is_still_valid PASSED  # الحدّي: due == today لا يزال سارياً (§11.1)
```

**بوابات §4.1 والبوابات البنيوية (الأدلة الكاملة في `docs/agent-artifacts/P0-12/`):**

```
$ python -m pytest -q                    → 1124 passed, 44 deselected (40.70s) — منعزلة (MEM-024)
$ python -m ruff check .                 → All checks passed!
$ python -m ruff format --check .        → 210 files already formatted
$ python -m pyright core                 → 0 errors, 0 warnings, 0 informations
$ git grep --untracked -nEi "override|threshold\s*\+\=|min_score\s*=" -- core/ ':!*tests*'   → exit=1
$ git grep --untracked -nE "0\.02|0\.03|0\.04|..." -- core/ ':!*tests*'                      → exit=1
$ git grep --untracked -nEi "fail.open" -- core/                                             → exit=1
$ git grep --untracked -nE "yfinance|requests|httpx|socket|supabase" -- core/compliance/ ':!*tests*' → exit=1
```

## 6. الانحرافات وقائمة «لاحقاً»

- **قرار حسم (ليس انحرافاً):** KNOWN_HALAL_STOCKS لم تُنقل — تجاوز آلي «معروف-الحلال» يفتح مسار القرار بلا اعتماد بشري موثق فيتناقض بنيوياً مع R8؛ أي إيجابية كاذبة من الفلاتر الثابتة يصححها المراجع البشري عبر صف موثق لا عبر استثناء آلي.
- **لاحقاً-1 (P0-14):** تطبيق الـmigration حياً على Postgres داخل compose + ربط `gate` في تركيب الـpipeline الفعلي (القراءة عبر psycopg — طبقة الاتصال تُبنى هناك، سابقة «لاحقاً-1» من P0-9).
- **لاحقاً-2 (E-C دوري):** الاعتمادات البشرية للرموز العشرة — `debt_ratio`/`non_haram_income_ratio` يبقيان NULL حتى يملأهما المراجع بأرقام موثقة المصدر (§11.1: 10-K/10-Q أو مزوّد)؛ **لا رمز يتداول ورقياً قبلها** — والبوابة الحالية تحجب العشرة كلها (البذرة صفر approved).
- **لاحقاً-3:** غرابة substring الإرثية (`bank`/`adult`…) نُقلت حرفياً — أي إيجابية كاذبة مستقبلية تُعالج بتجربة موثقة (R10) لا بتعديل موضعي.
- **ملاحظة Mimosa (منخفضة، غير حاجبة):** ملاحظتان سابقتا الإرسال في اختبارات risk القائمة (أرقام عشوائية مبذورة لاختبارات خاصية — test-only منذ P0-4/P0-5)؛ خارج نطاق الجلسة، لا جديد أضافته هذه الجلسة.
- **MEM-032 تكرار ثانٍ:** الفشل العابر لاختبار الأداء الإرثي SC-003 تحت الحزمة الكاملة (منفرداً ناجح) — أُثبت التصنيف flaky ولا يزال خارج نطاق core-v2 (الإصلاح مع تفكيك الوكلاء الإرثيين).

## 7. تحديثات المنظومة

- **INDEX.md**: P0-12 → ✅ مكتملة (وفك قفل 🔄 و`.active-session`).
- **الذاكرة**: MEM-033 (وسم git: موضع `--untracked` في git grep) + تحديث MEM-032 (تكرار ثانٍ موثق) — مدخلان.
- **execution-log.md**: سطرا اليوم (ما أُنجز/المعيار المتحقق — ما علِق ولماذا).
- **progress.md**: العدّاد 1073 → **1124** بعد P0-12؛ FIX-R8/بوابة compliance مُغلقة في مؤشرات الصحة.
- **artifacts**: `docs/agent-artifacts/P0-12/` (6 ملفات + manifest.sha256 — بصمات sha256 موثقة أعلاه).
