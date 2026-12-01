# تقرير الجلسة P0-4 — وحدة risk/ على params.yaml حصراً + FIX-A3 + FIX-A4

| الحقل | القيمة |
|-------|--------|
| التاريخ | 2026-09-11 |
| رقم الجلسة | 09 |
| المعرّف | P0-4 |
| المسار/اليوم | P0 / D3-أ |
| الحالة النهائية | ✅ مكتملة |
| commit(s) | `169e279` (params schema) · `94ef061` (limits) · `e1ac2fc` (heat) · `efdc7ef` (cooldown) · `a3ce0f9` (reflection/purity/min_score) · `+ close commit` (هذا التقرير والمنظومة) — كلها على `core-v2` محلياً (الدفع معلق على E-A) |

## 1. ملخص السياق (مرحلة التقصّي — كُتب قبل أي كود)

- **أين يقع العمل فعلياً**: المسار الجديد `core/risk/` موجود كـ placeholder فارغ (`__init__.py` فقط، P0-1). مصدر المنطق المراد نقله: `agents/risk_management/portfolio_heat.py` (النقي: `classify_portfolio_heat` :18-26، رياضيات التعرض :72-107؛ الـI/O: استعلام trades :63-69 و`get_portfolio_balance` :29-40)، `agents/risk_management/cooldown_tracker.py` (النقي: `cooldown_until = closed_at + timedelta(hours=…)` :92 ومقارنة `cooldown_until > now` :70؛ الـI/O: استعلاما trades وtrade_cooldowns)، حدود المراكز/السقف بين `agents/risk_management/dynamic_sizer.py:156-214` و`agents/orchestrator/risk_manager.py:224-314` (كلاهما ملتهم بـDB/HTTP).
- **الحالة الراهنة**: `params.yaml` (v0.1.0، P0-1) يحمل أصلًا قيم FIX-A3/A4 المعتمدة: `risk.position.max_concurrent: 4`، `max_notional_pct_of_equity: 0.40`، `min_notional: 50.00`، `stops` (0.05/0.10/0.25)، `strategy.min_score: 65`. المحمّل `core/config/params.py` (526 سطرًا) يفرض schema صارم (`extra="forbid"`) ونمط الاستهلاك المعمول به في core (regime.py/rules_engine.py): **عتبات إلزامية تُمرَّر كوسائط عبر dataclasses مجمّدة بفحص `__post_init__`، صفر I/O**.
- **الفجوة**: لا توجد وحدة risk نقية في المسار الجديد إطلاقًا؛ وثابتا heat (عتبات warm/hot/critical) ونافذة post-trade cooldown غير موجودين في params.yaml — وكتابتهما في الكود = أرقام سحرية تخالف R5 ومعيار النجاح 1. أيضًا مفاتيح heat/cooldown الجديدة يجب أن يعرفها schema المحمّل وإلا رفض الإقلاع (`extra="forbid"`).
- **الخلل القديم الذي لا يُنقل**: cooldown fail-open موثق في `workflow.py:517-532` (هربا `TimeoutException` و`HTTPError/ValueError/KeyError/TypeError` يعيدان `return False, None` = غير محجوب). ملاحظة تصحيحية للتدقيق: النطاق المقتبس قديمًا (:536-551) انزاح إلى :517-532 في HEAD الحالي؛ النطاق الحالي :536-551 يحوي `_check_correlation` وهو fail-closed. أضعاف الإرث (`COOLDOWN_HOURS=4` في risk_constants.py:113) ملكة المسار القديم ولا تُقرأ في الجديد.
- **افتراضات ثبتت بالقراءة (H1)**: (أ) `MAX_CRYPTO_CONCURRENT`/`MAX_STOCK_CONCURRENT` غير موجودين في الكود كله (grep صفر — جرد code-inventory:17 صحيح)؛ (ب) `min_score` يصل محرك القواعد عبر `ConfirmationGateInputs.effective_threshold` كوسيط إلزامي (rules_engine.py:153,373) — التبنّي في المسار الجديد = إثبات أن القيمة تأتي من params؛ (ج) `shared/tests/test_risk_constants_baseline.py` يثبّت قيم الإرث (20/0.04/…) — عدم لمس الإرث يجعله أخضر.
- **دروس الذاكرة المطبقة**: لا مدخلات موسومة `risk` سابقًا (هذه أول جلسة بالوسم)؛ طُبقت MEM-018 (لا نقل دوال مملوكة لجلسات لاحقة: لا sizing → P0-5، لا correlation → غير مسماة في المخرجات، لا مضاعفات regime → ملكة workflow)، MEM-003 (عدّاد collect-only مقابل خط الأساس)، MEM-017 (إثبات ارتفاع العدّاد)، MEM-020 (مطابقة أسماء/قيم params عند النقل).

## 2. الخطة المكتوبة (قبل التنفيذ)

**ملفات تُنشأ**:
- `core/risk/limits.py` — `RiskLimits` (+`from_params`)، `check_concurrent_positions`، `apply_notional_cap` (يُقلّص فقط)، `evaluate_halts` (daily/weekly/kill)، `is_three_losing_days_pause`
- `core/risk/heat.py` — `HeatThresholds` (+`from_params`)، `OpenPositionRisk`، `position_risk_at_stop`، `compute_heat_exposure`، `classify_heat`
- `core/risk/cooldown.py` — `CooldownConfig` (+`from_params`)، `CooldownRecord`، `cooldown_until`، `is_symbol_blocked`
- `core/risk/tests/{test_limits,test_heat,test_cooldown,test_params_reflection,test_structural_purity}.py`
- `core/strategy/tests/test_min_score_from_params.py` (ملف جديد إضافي — لا يمس ملفات P0-3)
- `docs/agent-artifacts/P0-4/` (مخرجات كاملة + manifest بـhashes)

**ملفات تُعدَّل (إضافي فقط)**:
- `params.yaml`: +`risk.heat {warm: 0.20, hot: 0.40, critical: 0.60}`، +`cooldown_after_trade_close_hours: 4`، `meta.version: 0.1.0 → 0.2.0` + `changed_by/change_reason`
- `core/config/params.py`: model `Heat` جديد + حقلان في `Risk` + validators (ترتيب صارم warm<hot<critical؛ cooldown ≥ 0) + `Heat` في `__all__`
- `core/risk/__init__.py`: خريطة الوحدات (docstring)
- `docs/agent-reports/INDEX.md`، `docs/progress.md`، `docs/execution-log.md`، `docs/agent-memory/AGENT-MEMORY.md`

**اختبارات القبول ونتائجها المتوقعة**:
1. `pytest core/config core/risk core/strategy` → أخضر بالكامل (لا تراجع في 20+132 القائمة).
2. اختبار «السقف يقلّص فقط»: notional ضخم (مثلاً 5,000 على equity 1,000) يُقلَّص إلى 400.00 (= equity×0.40)؛ وحالة property-style ببذرة مثبتة (≥ 500 حالة): الناتج ≤ المدخل **دائمًا** و≤ السقف — لا تكبير أبدًا.
3. اختبار انعكاس params (معيار النجاح 3): tmp params.yaml بـ`max_concurrent: 6` → عدّ 5 مراكز يصير مسموحًا (محجوب مع 4)؛ `heat.critical: 0.80` → تصنيف heat يتغير؛ `cooldown_after_trade_close_hours: 8` → `cooldown_until` يتزحزح — **دون أي تعديل كود**.
4. اختبار purity بنيوي: صفر توكنات I/O في `core/risk/**` (نمط TestStructuralPurity).
5. اختبار min_score: `load_params()` → `strategy.min_score == 65` → بوابة `decide` ترفض 64.9 وتقبل 65 عند استخدام القيمة من params مباشرة.
6. `pytest` repo-wide → 808 + الجديد (~40) = ~850/0 (إثبات ارتفاع العدّاد — MEM-017).
7. `git grep -nE "0\.02|0\.03|0\.04|threshold = 65|MAX_CONCURRENT|MAX_TRADE_CAPITAL" core/` → صفر خارج tests (لصق في القسم 5).
8. `ruff check core/ && ruff format --check core/` + `pyright core/risk core/config` → صفر.

**المخاطر وكيف أتحقق أنه لم ينكسر**:
- تعديل schema قد يرفض yaml القائم → pytest core/config فور التعديل + `yaml.safe_load` + تحميل كامل.
- حدود floats عند قيم القطع (0.60 مثلاً تمثيلها التام دقيق؛ 0.20/0.40 ليست تمثيلًا تامًا) → الاختبارات الحدية تستخدم قيمًا قابلة للتمثيل التام أو مقارنات اتجاهية، والدلالة (≥/>) موثقة كما في الإرث.
- كسر اختبارات config القائمة بإضافة حقول إلزامية → الإضافة على `Risk` بإلزامية `heat` الجديدة تعني yaml قديم بلا heat يُرفض — **مقصود** (fail-closed R2)، لكن yaml الريبو يُحدَّث في نفس الcommit؛ اختبارات test_params.py القائمة تقرأ yaml الريبو (`_write_params` من المصدر) فتبقى خضراء.

**نقاط التراجع**: كل commit مستقل قابل لـ`git revert`؛ تعديل params.yaml/params.py في commit أول معزول؛ لا migrations ولا دفع ولا لمس الإرث (`shared/risk_constants.py` و`agents/**` بلا تعديل).

## 3. مراجعة ما قبل التنفيذ

تغطية معايير النجاح بندًا بندًا:

| بند المواصفة | النشاط المقابل في الخطة |
|---|---|
| صفر أرقام سحرية في core/risk (grep ملصوق) | الخطوة 7 من القسم 2 + قيود docstrings (منع أسماء الثوابت القديمة الحرفية خارج tests) |
| اختبار «السقف يقلّص فقط» أخضر | `apply_notional_cap` + اختباران (حدّي + property-style مبذور) |
| اختبار انعكاس params على سلوك risk/ | `test_params_reflection.py` عبر `load_params` → `from_params` → دوال نقية |
| الخطوة 1 (limits/heat/cooldown عبر params.py فقط) | الوحدات الثلاث بعتبات إلزامية + `from_params` |
| الخطوة 2 FIX-A3 (ثابت مراكز واحد) | `position.max_concurrent` من params فقط؛ grep أسماء الإرث في core/ = صفر |
| الخطوة 3 FIX-A4 (سقف 40% يقلّص فقط) | `apply_notional_cap` يحل محل ثابتَي الحجم القديمين في المسار الجديد |
| الخطوة 4 (min_score 65 من params) | `test_min_score_from_params.py` (إضافي) |
| الخطوة 5 (grep المعايير) | القسم 5 أدناه |

فحص النطاق: كل ملف أعلاه داخل «المخرجات» أو تعديل إضافي مبرر (params = شرط مسبق لمعيار النجاح 1؛ ملفات المنظومة = بروتوكول §0.3). لا ملفات خارجها.

المهارات/الأدوات: SK-01 ✅ (Python 3.13.0) · SK-03 ✅ (pytest 9.0.3؛ collect-only = 808/852 مطابق خط الأساس — لا انحدار MEM-003) · SK-04 ✅ (ruff 0.15.10) · SK-05 ✅ (pyright 1.1.408) · SK-14 ✅ (yaml.safe_load نظيف).

**النتيجة: جاهز للتنفيذ.**

## 4. سجل التنفيذ

### commit 1 — `169e279` params: add risk.heat thresholds + post-trade cooldown window, bump meta 0.2.0
- `params.yaml`: `risk.heat {warm: 0.20, hot: 0.40, critical: 0.60}` + `risk.cooldown_after_trade_close_hours: 4` + `meta.version 0.1.0 → 0.2.0` (`changed_by: agent:P0-4`، `change_reason` موثق). تمييز مقصود عن `cooldown_after_daily_halt_hours` (آليتان مختلفتان).
- `core/config/params.py`: model `Heat` (validators: نطاق (0, 1] + ترتيب صارم `warm < hot < critical`) + حقلان في `Risk` + validator جديد للنافذة (≥ 0) + `Heat` في `__all__` — تعديل إضافي خالص، لا تغيير أي رسالة خطأ قائمة.
- دليل فوري: تحميل v0.2.0 ناجح (heat 0.2/0.4/0.6، النافذتان 4) · `pytest core/config` → **20 passed** · بصمة params: `412d83a891da8b3e5899be4e8bf79c2355d2d15d3ef33f50de5fc4505c3ecf09`.

### commit 2 — `94ef061` Add pure risk limits module (35 tests)
- `core/risk/limits.py`: `RiskLimits` (إلزامي + `from_params` + `__post_init__` fail-closed) · `check_concurrent_positions` (دلالة الإرث حرفياً: `open_count >= limit` يحجب — risk_manager.py:273) · **`apply_notional_cap`** (`min(notional, equity × cap)` — FIX-A4: يُقلّص فقط) · `evaluate_halts` (سلّم 0.05/0.10/0.25 بترتيب الشدة kill > weekly > daily، حدود شاملة `>=` كما في قاطع الإرث :421-423) · `is_three_losing_days_pause`.
- `core/risk/tests/test_limits.py`: 35 اختباراً — منها property-style مبذور (seed 42، 600 حالة) يثبت أن السقف لا يكبّر أبداً.
- إصلاح أثناء التنفيذ (موثق): رسالة خطأ ترتيب عتبات الـhalt لم تكن تذكر أسماء الحقول ففشلت 3 اختبارات مطابقة — وُسّعت الرسالة لتسمي الحقول الثلاثة (لا تغيير سلوك).

### commit 3 — `e1ac2fc` Add pure portfolio heat module (35 tests)
- `core/risk/heat.py`: `HeatThresholds` (+`from_params`) · `OpenPositionRisk` (صورة نقية لصفقة مفتوحة؛ الكمية = المتبقية) · `position_risk_at_stop` (max(0,·) للاتجاهين — :86-89 حرفياً) · `compute_heat_exposure` (الرياضيات :72-107 حرفياً: risk-at-stop مقياس أساسي + gross مكشوف) · `classify_heat` (الترتيب المتدرج الشامل `>=` مع **backstop الإجمالي أولاً** :102-107) · `measure_portfolio_heat`.
- `core/risk/tests/test_heat.py`: 35 اختباراً بورقة عمل يدوية (§5 أدناه).
- إصلاحان أثناء التنفيذ (موثقان): (أ) اختبار «الرفض قبل التراكم» لمس الرفض عند بناء الـdataclass نفسه — أُعيد صياغته ليختبر الرفض عند البناء (أشد fail-closed)؛ (ب) قيمة 9.9 غير قابلة للتمثيل التام في floats — استُبدلت الحالة بـ(stop 9.00, balance 100) قابلة للتمثيل التام.

### commit 4 — `efdc7ef` Add fail-closed post-trade cooldown core (23 tests)
- `core/risk/cooldown.py`: `CooldownConfig` (+`from_params`) · `CooldownRecord` (يرفع على صلاحية naive أو معرفات فارغة — يغلق فرع الإرث المتساهل :59-64) · `cooldown_expiry` (closed_at + window — :92 حرفياً) · `most_restrictive_record` (انتقاء الأحدث حصراً — دلالة ORDER BY DESC LIMIT 1 :33-43 + رفض خلط رموز) · `is_symbol_blocked` (`cooldown_until > now` حرفياً :70؛ مفردات الأسباب الإرثية `cooldown_active`/`not_blocked`؛ `now` وسيط إلزامي بلا قراءة ساعة).
- ثغرة fail-open الإرثية (workflow.py:517-532) **لم تُنقل**: لا try/except مبتلع في الوحدة؛ البيانات غير المفهومة ترفع. الغلاف fail-closed للـDB = P0-6.
- `core/risk/tests/test_cooldown.py`: 23 اختباراً — ورقة العمل: إغلاق 10:00 UTC + 4h → 14:00؛ محجوب 12:00، مفتوح تماماً عند 14:00 (حد صارم).

### commit 5 — `a3ce0f9` params-reflection + purity + min_score tests + package map
- `test_params_reflection.py` (10): **معيار النجاح 3** — تغيير `max_concurrent 4→6` يقلب بوابة العدد، `max_notional_pct 0.40→0.25` يقلب السقف (300 يبقى 300 مقابل 250)، `heat.critical 0.60→0.80` يقلب التصنيف CRITICAL→HOT، النافذة `4→8` تقلب الحجب عند +5h — كلها عبر `load_params → from_params` بلا أي تعديل كود + 3 اختبارات رفض schema (ترتيب heat، خارج النطاق، نافذة سالبة).
- `test_structural_purity.py` (1): فحص توكنات I/O على `core/risk/**` (نمط TestStructuralPurity) → صفر.
- `core/strategy/tests/test_min_score_from_params.py` (3 — ملف إضافي لا يمس P0-3): `load_params()` → `min_score == 65`؛ بوابة `decide` ب-effective_threshold من params: 65 يمر، 64.9 يُرفض. (الخطوة 4.)
- `core/risk/__init__.py`: خريطة الوحدات.

### التحقق الشامل (أوامر وexit codes)
```
$ python -m pytest -q                                        → 915 passed, 44 deselected in 48.08s  (كان 808)
$ python -m pytest --collect-only -q | tail -1               → 915/959 tests collected (44 deselected)
$ python -m ruff check core/                                 → All checks passed! (exit 0)
$ python -m ruff format --check core/                        → 29 files already formatted (exit 0)
$ python -m pyright core/risk core/config                    → 0 errors, 0 warnings, 0 informations
$ git diff --stat db5b630..HEAD -- shared/ agents/           → (فارغ — الإرث لم يُلمس)
$ python -m pytest shared/tests/test_risk_constants_baseline.py → 4 passed (حارس الإرث أخضر)
```
المخرجات الكاملة في `docs/agent-artifacts/P0-4/` (pytest-repo-wide.txt، lint-typecheck.txt، collect-count-params-identity.txt، grep-magic-numbers-core.txt، grep-legacy-names-core.txt).

## 5. نتائج معايير النجاح

- [x] **صفر أرقام سحرية في `core/risk/` (grep ملصوق)** — `git grep -nE "0\.02|0\.03|0\.04|threshold = 65|MAX_CONCURRENT|MAX_TRADE_CAPITAL" -- core/` → كل المطابقات في ملفات tests فقط (المسموح بنداً بنداً: «صفر خارج params/tests»)؛ صفر في `core/risk/**` و`core/config/params.py`. الدليل: `docs/agent-artifacts/P0-4/grep-magic-numbers-core.txt`. إضافةً: `git grep "MAX_CRYPTO_CONCURRENT|MAX_STOCK_CONCURRENT|MIN_CONFIDENCE" -- core/` → صفر مطلق (`grep-legacy-names-core.txt`).
- [x] **اختبار «السقف يقلّص فقط» أخضر** — `TestNotionalCapShrinkOnly::test_oversized_notional_capped_to_equity_share`: 5000 على equity 1000 → **400.0** بالتمام؛ `test_small_notional_unchanged`: 250 يبقى 250 (لا تكبير نحو السقف)؛ `test_property_shrink_only_600_seeded_cases` (seed 42): الناتج ≤ المدخل **و** ≤ equity×0.40 في 600/600 حالة.
- [x] **اختبار انعكاس params دون لمس كود** — `TestParamsChangeFlipsBehaviour` (4 اختبارات، كلها خضراء): التفليفات الأربعة موصوفة في commit 5 أعلاه، عبر `load_params → from_params` فقط.

**ورقة العمل الحسابية اليدوية (كلها مثبتة في اختبارات خضراء):**

| الحالة | المدخلات | الحساب اليدوي | النتيجة |
|---|---|---|---|
| السقف FIX-A4 | notional 5000، equity 1000، cap 0.40 | min(5000, 1000×0.40)=min(5000, 400) | 400.0 يُقلَّص |
| السقف لا يكبّر | notional 250 | 250 < 400 → يبقى | 250.0 |
| حد يومي | daily −50، equity 1000 | 50/1000 = 0.05 ≥ 0.05 | DAILY (حد شامل) |
| حد أسبوعي | daily −10، weekly −100 | weekly 0.10 ≥ 0.10 | WEEKLY |
| قاطع كلي | daily −250 | 0.25 ≥ 0.25 | KILL |
| heat COOL | 3 مراكز: (BUY 10@10, stop 9) + (SELL 5@20, stop 21) + (BUY 20@5, stop 5.5) | risk = 10+5+0 = 15 → 0.015؛ gross = 300 → 0.30 | COOL |
| heat WARM | BUY 55@10, stop 6 | risk 55×4 = 220 → 0.22 ≥ 0.20؛ gross 0.55 | WARM |
| heat HOT | BUY 58@10, stop 3 | risk 58×7 = 406 → 0.406 ≥ 0.40؛ gross 0.58 < 0.60 | HOT |
| heat backstop | BUY 10@10, stop 9، balance 100 | gross 100/100 = 1.0 ≥ 0.60 (والأساسي 0.10 فقط) | CRITICAL |
| cooldown | إغلاق 10:00 UTC، نافذة 4h | 10:00+4h = 14:00؛ محجوب 12:00، مفتوح تماماً 14:00 | `> now` صارم |

- [x] **معايير إضافية للجلسة**: الخطوة 4 (min_score 65 من params تحل محل 48 الإرثي في المسار الجديد) — 3 اختبارات خضراء؛ الخطوة 5 (grep) — أعلاه؛ FIX-A3 (ثابت مراكز واحد من params، صفر أسماء إرث في core/) — أعلاه؛ pytest repo-wide **915/0** (ارتفاع العدّاد 808 → 915 = +107 — MEM-017)؛ ruff/format/pyright صفر؛ حارس baseline الإرث أخضر (4/4).

## 6. الانحرافات وقائمة «لاحقاً»

**لم يُنجز — بلا شيء من نطاق الجلسة.** كل بنود الخطوات 1-5 ومخرجاتها منفذة بأدلة.

**انحرافات موثقة عن الإرث (كلها مقصودة وآمنة الاتجاه — H5):**
1. وحدات heat بوحدات كسور (0.60) لا نسب 0-100 إرثية — اتساقاً مع اصطلاح params؛ الدلالات الحدية (≥) وكود الفرع حرفيان.
2. `PositionSide.from_raw` يرفع على اتجاه مفقود/مجهول — الإرث كان يسكت ويفترض buy (portfolio_heat.py:82)؛ افتراض اتجاه = fail-open مرفوض (R2).
3. سجل cooldown بصلاحية None/فاسدة يرفع — الإرث كان يعتبره not_blocked (cooldown_tracker.py:59-64)؛ تفسير «غير مفهوم = لا صفقة» (R2).
4. حارس «صفقة مفتوحة تحجب الرمز» الإرثي (:17-31) لم يُنقل — فحص حالة محفظة لا سجل cooldown؛ تركيبته ملك pipeline (P0-14) لتجنب ازدواج الملكية (MEM-018).
5. floats بدل Decimal — اتساقاً مع أنواع المحمّل؛ sizing (P0-5) يقرر وحداته.
6. الإرث `shared/risk_constants.py` (20/0.04/48/…) بقي كما هو عمداً: حذفه يكسر ~808 اختبارات المسار القديم وحارس baseline وهو خارج مخرجات الجلسة (H4/H8). المسار الجديد لا يقرأه إطلاقاً (grep أعلاه).

**قائمة «لاحقاً» (سُجلت ولم تُنفذ — D2):**
1. إزالة ثوابت الإرث من `shared/risk_constants.py` عند تفكيك الوكلاء القدامى (يتطلب جلسة مالكة موثقة + تحديث baseline JSON) — **E-D للمالك**: لا توجد جلسة مجدولة صراحة لتفكيك الوكلاء القدامى في كتالوج §8؛ يُقترح ربطها ببوابة G0 أو بعده.
2. تنبيه ماسح Mimosa المتكرر (low): `random.Random(42)` في test_limits.py:129 — إنذار كاذب مقصود: بذرة ثابتة لاختبار property (شرط حتمية C6) وليست استخداماً تشفيرياً؛ لا تعديل.
3. إعادة تنسيق ruff لـ100 ملف إرثي قبل G0 (لاحقاً-3 موروث من P0-3 — لم يُمس).
4. تنبيه hook Mimosa عند الcommits («لم يُنل scanning كامل قبل commit») — رسالة أداة خارجية بلا أثر على المحتوى؛ الأداة نفسها صنفت أعلى مستوى low غير حاجب.
5. تحديث رقم الالتزامات المعلقة في progress.md (31 → 37 بعد هذه الجلسة) عند رفع E-A.

## 7. تحديثات المنظومة

- **INDEX.md**: صف الجلسة 09 / P0-4 → ✅ مكتملة (2026-09-11) برابط التقرير.
- **AGENT-MEMORY.md**: مدخل جديد **MEM-022** (وسم `risk` — الأول) + تصحيح جدول الفهرس الركيك (كان يقول git=7/security=4/docs=3 والفعلي git=6/security=3/docs=2 قبل هذا المدخل).
- **execution-log.md**: سطر يوم 2026-09-11 — P0-4.
- **progress.md**: عدّاد الاختبارات 808 → 915، الالتزامات المحلية 31 → 37، حالة P0-4.
- **artifacts**: `docs/agent-artifacts/P0-4/` (5 ملفات أدلة) + `MANIFEST.sha256`.
