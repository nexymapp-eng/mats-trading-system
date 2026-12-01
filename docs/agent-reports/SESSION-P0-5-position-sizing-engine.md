# تقرير الجلسة P0-5 — محرك حجم المراكز من ميزانية المخاطرة (FIX-C2)

| الحقل | القيمة |
|-------|--------|
| التاريخ | 2026-09-11 |
| رقم الجلسة | 10 |
| المعرّف | P0-5 |
| المسار/اليوم | P0 / D3-ب |
| الحالة النهائية | ✅ مكتملة — كل معايير النجاح الثلاثة + بوابات §4.1 بأدلة ملصقة |
| commit(s) | `198798b` (params v0.3.0) · `fc1bc2d` (sizing engine) · `15dccc7` (اختبارات) · + commit الإغلاق هذا |

## 1. ملخص السياق (مرحلة التقصّي — كُتب قبل أي كود)

- **المواصفة**: الجلسة رقم 10 = `P0-5` من الوثيقة الحاكمة v1.1 (سطور 748-762). تعتمد على P0-4 ✅ (آخر commit `3772cd5`، pytest repo-wide 915/0). المرجع الحاكم للمعادلة: **الخطة الأم v2.0 `docs/MATS-Go-Live-Master-Plan.md:305-327` (§4.4 سلسلة الاشتقاق)** + §4.3 كتلة sizing — قُرئا حياً هذه الجلسة (وليس من الذاكرة — H1/H3).
- **أين يقع العمل فعلياً**: `core/risk/` (limits/heat/cooldown من P0-4 — نقية، صفر I/O) ينتظر وحدته الرابعة. `core/risk/limits.py:163` ينص حرفياً: «The risk-budget derivation itself belongs to sizing (P0-5); this primitive (`apply_notional_cap`) is that chain's final shrink step».
- **الحالة الراهنة لكتلة params**: `params.yaml` v0.2.0 يحوي `risk.sizing` (method/stop_type/worst_case_buffer_bps:50/min_stop_to_spread_k:3.0) و`risk.position` (max_notional_pct_of_equity:0.40/min_notional:50.00) و`risk.risk_per_trade.fraction:0.02` — كلها **مُتحقق منها في `core/config/params.py` لكن غير مستهلكة** (grep حي: المستهلك الوحيد اختبارات config). ثابتا §4.4 `ATR(14) × 1.2` و`price × 0.4%` **غير موجودين في params**.
- **الفجوة**: لا يوجد `core/risk/sizing.py`. المنطق القديم `agents/risk_management/dynamic_sizer.py:157-212` يشتق الحجم من السقوف (base_fraction من MAX_POSITION_SIZE_PCT×ثقة×تقلب×heat×streak ثم قصّ) — الاتجاه المعكوس الذي يصححه FIX-C2؛ **لا يُنقل، يُستبدل بسلسلة §4.4**.
- **فحص Kelly (قبل البدء)**: `grep -rni kelly core/ agents/ shared/ tests/ scripts/` = **صفر نتائج** — لا يوجد كود Kelly إطلاقاً في المستودع؛ «استبدال Kelly المعطوب» في §4.4 يعني استبدال سلسلة السقوف المعكوسة أعلاه.
- **الافتراضات المثبتة**: (1) 915/959 اختباراً مجمّعة (44 integration مستبعدة) مطابق لوثيقه P0-4؛ (2) الشجرة المتتبعة نظيفة (غير المتتبع = الحالة المحمولة الموثقة: MATS-Go-Live-Master-Plan.md، SESSION_FINDINGS.md، go live phase/، scripts/test_*.py)؛ (3) دروس الذاكرة الموسومة risk/strategy/tests مقرأة ومطبقة (MEM-022: إعادة تحديد المواقع الحية بالاسم — تم؛ MEM-017: testpaths يشمل core — مؤكد).
- **درس MEM-022 مطبقاً**: أرقام أسطر الإرث أعلاه (dynamic_sizer.py:157-212) مُثبتة بقراءة حية هذه الجلسة لا منسوخة من التدقيق.

## 2. الخطة المكتوبة (قبل التنفيذ)

**ملفات تُنشأ/تُعدَّل**:
1. `params.yaml` — تعديل: `risk.sizing.atr_stop_multiplier: 1.2` + `risk.sizing.min_stop_pct_of_price: 0.004` (قيم §4.4 حرفياً) + meta → 0.3.0.
2. `core/config/params.py` — تعديل: حقلان جديدان في `Sizing` مع validators fail-closed (إلزامي: `extra="forbid"` سيرفض params الجديدة بدونهما).
3. `core/config/tests/test_params.py` — تعديل: assert للقيمتين + اختبارا رفض نطاق.
4. `core/risk/sizing.py` — **جديد**: `SizingConfig` (frozen + `from_params` + إعادة تحقق)، `SizingDecision` (كل القيم الوسيطة)، `StopAnomalyVerdict`، `compute_position_size(...)`، `detect_stop_anomaly(...)`.
5. `core/risk/__init__.py` — تعديل سطر توثيقي (sizing لم يعد «قادماً»).
6. `core/risk/tests/test_sizing.py` — **جديد**: ورقة العمل + الخاصية + الحدود.
7. `docs/agent-reports/SESSION-P0-5-position-sizing-engine.md` + `docs/agent-artifacts/P0-5/` + INDEX/progress/execution-log/AGENT-MEMORY (MEM-023) + `docs/code-inventory.md` (إغلاق صف FIX-C2).

**اختبارات القبول ونتائجها المتوقعة**: جدول ≥ 10 حالات يدوية بتطابق بتّاً؛ خاصية 600 حالة مبذورة (seed مثبت) — أسوأ خسارة ≤ risk_cash؛ أرضية الجودة (spread عريض → رفض، الحد == يمر)؛ أرضية min_notional (→ رفض)؛ floor لا يرفع المخاطرة؛ تحقق مدخلات fail-closed؛ STOP_EXECUTION_ANOMALY (> فقط)؛ params-reflection؛ البوابات ruff/format/pyright/pytest.

**المخاطر**: أثر ulp في خاصية ≤ risk_cash (علاج: floor + سماحية 1e-9 موثقة)؛ تعديل params.py قد يكسر config (علاج: نفس الـcommit + تشغيل فوري)؛ تطابق بتّاً لورقة العمل (علاج: قيم ثنائية-نظيفة + تحقق عشري مستقل).

**نقاط التراجع**: كل commit مستقل قابل لـrevert؛ تغيير params معزول في commit 1؛ لا push (S3 غير مسمى)، لا migrations، لا لمس للملفات الإرثية.

## 3. مراجعة ما قبل التنفيذ

**تغطية معايير النجاح بنداً بنداً**:
| بند المواصفة | النشاط المقابل في الخطة |
|---|---|
| جدول ≥ 10 حالات يدوية يطابق بتّاً | اختبار 1 + ورقة عمل §5 من هذا التقرير |
| خاصية أسوأ حالة ≤ risk_cash على ≥ 500 حالة | اختبار 2 (600 مبذورة) |
| صفر منطق Kelly قديم (grep ملصق) | بند §6 من هذا التقرير (grep قبل/بعد) |
| سلسلة §4.4 بلا حذف | تنفيذ حرفي بخطوات مرقمة في sizing.py |
| STOP_EXECUTION_ANOMALY | `detect_stop_anomaly` + اختبارات |

**فحص النطاق**: الملفات 1-6 داخل المخرجات/التبعيات المباشرة للمواصفة. الملف 7 = بروتوكول الإنهاء §0.3 الإلزامي (خارج «المخرجات» بمواصفة الجلسة لكنه واجب الحاكم). تعديل params.yaml/params.py مبرر مكتوباً في قرار التفسير 2 أدناه.

**قرارا تفسير موثقان (H5 — يُسجلان أيضاً في الذاكرة MEM-023)**:
1. **التقريب floor لا «أقرب»**: §4.4 تقول «أقرب كسر مسموح»، لكن معيار قبول الجلسة الإلزامي «تقريب الكسور لا يرفع المخاطرة فوق risk_cash» يحسم الاتجاه: بعد إعادة الارتكاز `qty = risk_cash / worst_case` الكمية على الحد تماماً، فأي تقريب للأعلى (بما فيه nearest) يخالف المعيار. القرار: **floor إلى 3 خانات** (شبكة Alpaca fractional) — التفسير الوحيد المتسق مع FIX-C2، وهو الأكثر أماناً.
2. **تجسيد ثابتَي §4.4 في params**: `atr_stop_multiplier: 1.2` و`min_stop_pct_of_price: 0.004` تُضاف إلى `risk.sizing` بقيم §4.4 حرفياً (لا تغيير معادلة) لأن R5 («صفر أرقام سحرية في الكود») قاعدة فوق-جلسة، ونمط core/risk يقرأ الثوابت من params حصراً عبر `from_params`. السبق: P0-4 أضافت heat/cooldown لنفس السبب (commit `169e279`).

**تحقق المهارات (نفذ قبل التنفيذ — لا افتراض)**: Python 3.13.0 · pytest 9.0.3 · ruff 0.15.10 · pyright 1.1.408 (من سجل PRE-1، يُعاد تشغيله في البوابات) · جمع 915/959 (44 مستبعدة) — كلها ناجحة هذه الجلسة.

**النتيجة**: `جاهز للتنفيذ` — لا فجوات مفتوحة.

## 4. سجل التنفيذ

| الخطوة | الدليل |
|---|---|
| Commit 1 — params (meta 0.3.0 + مفتاحا §4.4) + نموذج Sizing + اختباران رفض | `198798b` · `pytest core/config` → **22 passed** (كانت 20 + اختبارا الرفض) |
| Commit 2 — `core/risk/sizing.py` (336 سطراً) + خريطة الحزمة | `fc1bc2d` · ruff/format نظيف · pyright sizing.py → **0 errors** · pytest core/risk+config → 126 passed (يشمل purity test الموسع آلياً للملف الجديد) |
| Commit 3 — `core/risk/tests/test_sizing.py` (637 سطراً، 70 اختباراً) | `15dccc7` · `pytest core/risk` → **174 passed** (104 P0-4 + 70) · pyright → 0 errors |
| البوابات §4.1 (repo-wide) | `ruff check .` → **All checks passed** · `ruff format --check core/` → **31 files already formatted** · `ruff format --check .` → 100 ملفاً قديماً = دين «لاحقاً-3» الموثق من PRE-4/P0-3 **دون أي زيادة** من هذه الجلسة · `pyright core/` → **0 errors, 0 warnings** · `pytest -q` → **987 passed, 44 deselected** (915 + 72 جديدة = 987 بالضبط، صفر فشل، ~40 ثانية) |
| artifacts | `docs/agent-artifacts/P0-5/`: `gates-output.txt` + `worksheet-and-property.txt` + `greps.txt` + `manifest.txt` (sha256) |

المخرجات الكاملة غير الحساسة محفوظة في `docs/agent-artifacts/P0-5/` (بلا أسرار — سياسة PRE-1).

## 5. نتائج معايير النجاح (القائمة الحرفية من مواصفة الجلسة)

### [x] بند 1 — جدول ≥ 10 حالات يدوية محسوبة مسبقاً يطابق مخرجات الدالة بتّاً

**ورقة العمل: 13 حالة** (params: fraction 0.02، buffer 50bps، k 3.0، ATR×1.2، أرضية سعر 0.4%، سقف 0.40، min_notional 50). الحساب اليدوي العشري لكل حالة أدناه، والتطابق **بتّاً** مثبت باختبار `TestHandComputedWorksheet` (literals حرفية) — المخرجات الدقيقة في `agent-artifacts/P0-5/worksheet-and-property.txt`:

| # | equity/price/atr14/spread | الحساب اليدوي (عشري) | النتيجة |
|---|---|---|---|
| 1 | 1000/100/1.0/0.02 | risk 20؛ stop=max(1.20, 0.40)=1.20؛ worst=1.20+0.50=1.70؛ 20/1.7=11.76 لكن cap 400/100=4.0 يربح؛ 4×1.70=**6.80** | مقبولة — cap-bound |
| 2 | 1000/100/5.0/0.05 | stop=6.00؛ worst=6.50؛ 20/6.5=3.07692؛ floor→**3.076**؛ 3.076×100=307.60؛ ×6.5=**19.994** | مقبولة — risk-bound |
| 3 | 1000/50/0/0.01 | stop=أرضية السعر 0.20؛ worst=0.45؛ cap 400/50=8.0؛ 8×0.45=**3.60** | مقبولة |
| 4 | 1000/200/1.0/0.4 | stop=1.20 والأرضية 3×0.40=1.20 — **تعادل رياضي** لكن float: 3.0×0.4=1.2000000000000002 → رفض | **مرفوضة fail-closed** عند التعادل (موثق §6) |
| 4b | 1000/93.75/0/0.125 | تعادل **ثنائي-دقيق**: 93.75×0.004=3×0.125=0.375 بالضبط → يُقبل؛ worst=0.84375؛ cap 4.2667→floor 4.266؛ **399.9375**؛ ×0.84375=**3.5994375** | مقبولة — يثبت أن التساوي الحقيقي يمر |
| 5 | 1000/100/0/0.2 | stop=0.40 < 3×0.20=0.60 | مرفوضة جودة |
| 6 | 100/100/0/0.01 | risk 2؛ worst=0.90؛ cap 40/100=0.40 سهم؛ notional=40 < 50 | مرفوضة حد أدنى |
| 7 | 2000/50/2.5/0.02 | risk 40؛ stop=3.00؛ worst=3.25؛ 40/3.25=12.3077؛ floor→12.307؛ 615.35؛ ×3.25=**39.99775** | مقبولة ≤ 40 |
| 8 | 1000/97/6.1/0.02 | stop=7.32؛ worst=7.805؛ 20/7.805=2.56246؛ floor→2.562؛ **248.514**؛ ×7.805=**19.99641** | مقبولة — floor لا يرفع المخاطرة |
| 9 | 1000/200/4.0/0 | stop=4.80؛ worst=5.80؛ cap 400/200=2.0؛ 2×5.80=**11.60** | مقبولة — صفر spread يمر |
| 10 | 2000/100/1.0/0.02 | risk 40؛ worst=1.70؛ cap 800/100=8.0؛ 8×1.70=**13.60** | مقبولة |
| 11 | 1000/20/2.0/0.01 | stop=2.40؛ worst=2.50؛ 20/2.5=**8.0 بالضبط**؛ 8×2.50=**20.00 = risk_cash بالضبط** | مقبولة — أضيق حالة FIX-C2 (≤) |
| 12 | 125/100/0/0.01 | risk 2.5؛ worst=0.90؛ cap 50/100=0.50؛ notional=**50.00 = min_notional بالضبط**؛ 0.5×0.90=0.45 | مقبولة — الحد يمر (< يرفض فقط) |

### [x] بند 2 — اختبار الخاصية (أسوأ حالة ≤ risk_cash) أخضر على ≥ 500 حالة

`TestWorstCaseProperty.test_property_600_seeded_cases` — **600 حالة مبذورة** (`random.Random(42)`)، خضراء. التحقق المسبق (نفس ترتيب السحب): **549 مقبولة / 51 مرفوضة**، وأقصى تجاوز `worst_case_loss − risk_cash` على الحالات المقبولة = **−0.000105** (سالب — الحد لم يُلمس حتى؛ سماحية 1e-9 في الاختبار headroom لتمثيل float فقط وموثقة). كما يثبت الاختبار في كل حالة: السقف لا يكبّر (`notional ≤ equity×0.40`)، والاتجاه الصحيح (`qty_final ≤ qty_risk_budget` — الحجم من المخاطرة لا من السقوف)، وشبكة 3 خانات، ومفردات الرفض المصنفة.

### [x] بند 3 — صفر استدعاء لأي منطق Kelly قديم في المسار الجديد

```
$ git grep -ni kelly -- core agents shared tests scripts
core/risk/sizing.py:8:legacy chain is NOT ported; only the §4.4 chain exists here (zero Kelly
```
إصابة واحدة = **جملة توثيق في docstring** تنص على غياب Kelly — ليست استدعاءً. الاستدعاءات/الاستيرادات الفعلية:
```
$ git grep -nE "^\s*(from|import)\s+\S*(dynamic_sizer|risk_constants)" -- core
ZERO RESULTS
```
(المراجع النثرية الثلاثة لـ`dynamic_sizer` في docstrings توثق الأصل وما لم يُنقل — `greps.txt` كامل). المسرى الجديد سلسلة §4.4 حصراً.

### معايير إضافية من خطوات الجلسة
- **STOP_EXECUTION_ANOMALY**: `detect_stop_anomaly` — anomaly عند **أكبر من** حصراً (المساواة ليست anomaly وفق نص §4.4)، event باسم الحدث الحرفي + overage، والتسجيل للمستدعي (C1) — 10 اختبارات بما فيها جسر «كل مقاس مقبول مدقق بأسوأ خسارته يخرج نظيفاً».
- **تحقق المدخلات fail-closed**: 13 حالة ValueError (صفر/سالب/inf/nan لكل مدخل) + 15 حالة لـSizingConfig.
- **params-reflection**: 4 قلبات سلوكية (k 3→10 يقلب قبول→رفض جودة؛ fraction 0.02→0.04 يضاعف risk_cash 20→40؛ buffer 50→100bps يرفع worst 1.7→2.2؛ min_notional 50→200 يقلب حد القبول) — صفر كود.
- **purity test** (test_structural_purity.py من P0-4) يغطي sizing.py آلياً — أخضر ضمن 174.

## 6. الانحرافات وقائمة «لاحقاً»

1. **تعادل ulp عند أرضية الجودة (اكتشاف موثق)**: الحالة 4 متساوية رياضياً (stop 1.20 = 3×0.40) تُرفض لأن تمثيل float يجعل 3.0×0.4 = 1.2000000000000002. القرار (H5): هذا هو الاتجاه الآمن fail-closed عند تعادل بعرض 1 ulp؛ وأضيفت الحالة 4b (تعادل ثنائي-دقيق) لتثبت أن التساوي الحقيقي يُقبل. أي تخفيف (epsilon) كان سي loosening أرضية الجودة — مرفوض.
2. **قرارا التفسير من §3 أعلاه** (floor بدل «أقرب»؛ تجسيد ثابتَي §4.4 في params v0.3.0) — منفذان وموثقان في MEM-023.
3. **SizingConfig يجمع ثلاث كتل params** (risk_per_trade/sizing/position) في config واحد — لأن سلسلة §4.4 تستهلكها معاً؛ كل حقل ما زال يُقرأ من params حصراً عبر `from_params`.
4. **لاحقاً (خارج النطاق، D2)**: (أ) ربط `params_fingerprint` بسجل القرار عند بناء pipeline (P0-6/P0-14)؛ (ب) استهلاك `SizingDecision` في مسار القرار الفعلي — P0-6 يبني غلاف الفحوص حولها؛ (ج) دين ruff format لـ100 ملف legacy — «لاحقاً-3» قبل G0 (بلا زيادة من هذه الجلسة).
5. **ملاحظة Mimosa منخفضة المخاطر (غير حاجبة)**: «insecure random» في test_limits.py:127 (P0-4) وtest_sizing.py:325 — عشوائية اختبارية ببذرة مثبتة للحتمية (C6) وليست عشوائية أمنية؛ مقصودة وموثقة.
6. **ملاحظة D2 (سُجلت لم تُنفذ)**: صفّا FIX-A3/A4 في `docs/code-inventory.md` (سطرا 77-78) ما زالا «مفتوح» رغم أن P0-4 أغلقهما فعلياً — خارج نطاق هذه الجلسة؛ يُغلقان في جلسة المالك/جلسة لاحقة.

## 7. تحديثات المنظومة

- INDEX.md: صف P0-5 → ✅ مكتملة · الذاكرة: **MEM-023** (وسم risk) · execution-log: سطر اليوم · progress.md: P0-5 مكتملة · code-inventory.md: صف FIX-C2 → مغلق.
- commits: `198798b` · `fc1bc2d` · `15dccc7` + commit الإغلاق.

