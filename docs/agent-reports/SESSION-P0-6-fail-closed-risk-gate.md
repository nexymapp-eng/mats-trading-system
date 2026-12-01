# تقرير الجلسة P0-6 — FIX-A1: Fail-Closed مطلق في فحوص المخاطر

| الحقل | القيمة |
|-------|--------|
| التاريخ | 2026-09-12 |
| رقم الجلسة | 11 |
| المعرّف | P0-6 |
| المسار/اليوم | P0 / D4-أ |
| الحالة النهائية | ✅ مكتملة |
| commit(s) | `81ae00c` (الكود + الاختبارات) + commit الإغلاق (التوثيق + artifacts) |

## 1. ملخص السياق (مرحلة التقصّي — يُكتب قبل أي كود)

- **الأثر الفعلي الثغر**: فحص cooldown في المسار القديم (`agents/orchestrator/workflow.py`) يكمل التداول عند فشل الفحص — الموقع الحي المصحح بالاسم (MEM-022): **`:517-532`** (`except httpx.TimeoutException` → log → `return False, None` = «غير محجوب») وليس `:536-551` كما في نص الوثائق (ذلك النطاق يحوي `_check_correlation` اليوم). تقييم المخاطر (:618) fail-closed صحيح — نموذج الإصلاح.
- **حالة المسار الجديد**: `core/risk/` مكتمل من P0-4/P0-5 كطبقة نقية صفر-I/O (limits/heat/cooldown/sizing) ترفع على أي مدخل غير مفهوم، لكن **لا يوجد غلاف تنفيذي**: `core/pipeline/` فارغ (`__init__.py` docstring فقط). القارئ المستقبلي للبيانات (DB adapter) يُبنى في P0-14 — الغلاف يُصمم الآن على حقن دالات القراءة (callables) ليستقبل أي adapter.
- **الفجوة**: لا آلية مهلة صارمة، لا تصنيف موحد لأسباب الرفض عند تعذر الفحص (`RISK_CHECK_UNAVAILABLE`)، ولا ضمانة بنيوية أن فشل قراءة `trade_cooldowns` يعني «cooldown قائم» (عكس الإرث حرفياً).
- **الافتراضات المثبتة في هذه الجلسة**: (1) grep التوكنات الممنوعة في `core/` صفر اليوم (خط أساس بنيوي نظيف)؛ (2) اختبارات params لا تثبت مجموعة مفاتيح جامدة (إضافة قسم `pipeline:` آمنة)؛ (3) `concurrent.futures.TimeoutError` اسم بديل لـ`TimeoutError` المدمج منذ 3.11 — فبيئة الجلسة 3.13 تقبل فرعاً واحداً للالتقاط.
- **قراءة الذاكرة (وسم risk/execution/tests)**: MEM-022 (إعادة تحديد الثغر بالاسم قبل النقل — طُبق أعلاه) · MEM-023 (التفسير الأكثر أماناً يوثق في docstring الوحدة — مطبق) · MEM-018 (مقارنة أعداد الاختبارات مع execution-log قبل العمل — 987/44 مطابق).
- **المهارات (§3)**: SK-01 = Python 3.13.0 ✅ · SK-03 = pytest 9.0.3، جمع 987/44 ✅ · SK-09 = fastapi 0.135.3 ✅ (لا endpoint في هذه الجلسة — الفحوص في-process داخل النواة الواحدة، قاعدة C3؛ SK-09 مثبتة للت continuity).

## 2. الخطة المكتوبة (قبل التنفيذ)

**الملفات المُنشأة:**
1. `core/pipeline/risk_gate.py` — غلاف الفحوص fail-closed: `run_risk_check` (مهلة صارمة + تصنيف فشل) + `evaluate_cooldown` (بوابة cooldown: فشل القراءة = cooldown قائم) + ثوابت أسباب الرفض المصنفة.
2. `core/pipeline/tests/test_risk_gate.py` — اختبارات السيناريوهات الثلاثة + اختبار grep البنيوي.

**الملفات المُعدَّلة:**
3. `core/config/params.py` — قسم `Pipeline` جديد (`risk_check_timeout_ms`) + حقل على `Params` + `__all__` (مبرر: R5 — قيمة المهلة رقم حاكم لا يُكتب literal في الكود).
4. `params.yaml` — `pipeline.risk_check_timeout_ms: 2000` + bump `meta` إلى 0.4.0 (القيمة = أضيق timeout مخاطري في الإرث: `COOLDOWN_TIMEOUT_SECONDS = 2`، وليس 5s الخاص بـ/assess).
5. `core/config/tests/test_params.py` — اختبارات القسم الجديد (قبول/حد/رفض §4.5).

**اختبارات القبول ونتائجها المتوقعة:**
- timeout محاكى على فحص مخاطر → `available=False` + `reject_reason=RISK_CHECK_UNAVAILABLE` + سجل — أخضر (أساس G0-6).
- إسقاط DB أثناء القرار (رفع `ConnectionError`) → REJECT + سجل + **استمرار النظام** (فحص تالٍ سليم يُسمح به، لا استثناء يهرب) — أخضر (أساس G0-5).
- فشل قراءة cooldown (`OSError`/timeout) → `blocked=True` بسبب `COOLDOWN_STATE_UNAVAILABLE` — أخضر.
- grep البنيوي: صفر `fail_open`/`fail-open`/`FAIL-OPEN`/`PROCEED` في `core/` — pytest دائم + إخراج grep ملصوق.
- `pytest core/` أخضر كاملاً؛ `ruff check . && ruff format --check .` صفر؛ `pyright` صفر (النطاق المعتاد).

**المخاطر:**
- خيط عامل متخلف بعد timeout لا يُقتل في Python — نتيجته تُهدر؛ التوثيق في docstring + المراقبة لاحقاً (P0-14). لا يؤثر على قرار fail-closed.
- `shutdown(wait=False)` إلزامي: `with ThreadPoolExecutor` الافتراضي ينتظر الخيط العالق عند الخروج فيُبطل المهلة — سبب اختيار shutdown صريح.
- ملخص الاستثناء قد يحمل أجزاء connection string → تعقيم (إزالة أسطر جديدة + حد 200 حرف) قبل السجل.
- flake اختبار المهلة → هامش 20x (timeout=0.05s مقابل sleep=1.0s).

**نقاط التراجع:**
- كل التغييرات في فرع `core-v2` محلياً؛ نقطة الرجوع = HEAD `bdd8a8c` (شجرة نظيفة قبل الجلسة).
- ملفان جديدان فقط يُحذفان بالكامل إن فسد التصميم؛ تعديلات params/params.py قابلة للعكس بـ`git checkout --`.

## 3. مراجعة ما قبل التنفيذ

| بند معايير النجاح (مواصفة الجلسة) | النشاط المقابل في الخطة |
|---|---|
| timeout → REJECT أخضر ملصوق (G0-6) | `test_timeout_is_rejected_fail_closed` + إخراج ملصوق في §5 |
| إسقاط DB → لا صفقة + سجل + استمرار أخضر (G0-5) | `test_db_drop_rejects_logs_and_system_continues` + إخراج ملصوق |
| grep صفر fail-open في `core/` ملصوق | `test_no_fail_open_tokens_in_core` + grep حي في §5 |
| المخرجات: غلاف في `core/pipeline/` + اختبارات الفشل الثلاثة | `risk_gate.py` + `test_risk_gate.py` (السيناريوهات الثلاثة) |

- الخطوة 1 (تغليف risk assess/correlation/cooldown بمهلة): `run_risk_check` عام يُغلَّف به أي فحص، و`evaluate_cooldown` يقوم على نفس الآلية — correlation لا يوجد بعد في core (يُبنى P0-14) ويستخدم نفس الغلاف؛ موثق في docstring.
- الخطوة 2 (cooldown fail-closed بنيوياً): `evaluate_cooldown` — أي فشل قراءة/تقييم = blocked.
- فحص النطاق: `params.py` + `params.yaml` + `test_params.py` خارج قائمة «المخرجات» حرفياً — **مبرر مكتوب**: R5 يمنع كتابة قيمة المهلة literal في `risk_gate.py`، وسابقة P0-4/P0-5 (MEM-023) تضيف ثوابت إلى params مع bump meta. لا ملفات أخرى.
- المهارات/الأدوات متوفرة الآن (§1). **النتيجة: جاهز للتنفيذ.**

## 4. سجل التنفيذ

**الخطوة 1 — الغلاف** (`core/pipeline/risk_gate.py`، 304 سطراً):
- `run_risk_check[T]` (`:171`): يشغّل أي فحص في worker بمهلة صارمة `future.result(timeout_s)`؛ التصنيف: `TimeoutError` (يشمل `concurrent.futures.TimeoutError` منذ 3.11) → `timeout` · `OSError` (يشمل `ConnectionError`) → `connection_error` · `except Exception` موثّق = فرض R2 الحرفي → `unexpected_error`. كل الفروع → `RiskCheckUnavailable(reject_reason=RISK_CHECK_UNAVAILABLE)` + `logger.error` موحد (`_reject_unavailable`) + `future.cancel()` ثم `shutdown(wait=False, cancel_futures=True)` — لا حجب خلف worker متخلف. قرارات كل فرع مكتوبة في تعليقاته (قاعدة 4.3-4).
- `evaluate_cooldown[T]` (`:244`): يركّب الغلاف مع النواة النقية (most_restrictive_record + is_symbol_blocked)؛ أي فشل قراءة/تقييم → `blocked=True` بسبب `COOLDOWN_STATE_UNAVAILABLE` — عكس سلوك الإرث حرفياً (الخطوة 2).
- أسباب مصنفة (`:90`, `:93`) + اتحاد مبسّم `RiskCheckOutcome[T] = RiskCheckAvailable[T] | RiskCheckUnavailable` (`:120`) — تصغير pyright بنمط tagged-union بلا أي `cast`.
- تعقيم ملخص الاستثناء (سطر واحد + حد 200 حرف) قبل السجل.

**الخطوة 2 — params (مبرر R5)**: `params.yaml` `pipeline.risk_check_timeout_ms: 2000` (`:67`) — القيمة = أضيق timeout مخاطري في الإرث (`COOLDOWN_TIMEOUT_SECONDS = 2`)؛ `meta` → 0.4.0. `params.py` `class Pipeline` (`:356`) بمحقق `(0, 60000]`.

**الخطوة 3 — الاختبارات** (`core/pipeline/tests/test_risk_gate.py`، 266 سطراً): 11 اختباراً — السيناريوهات الثلاثة + فرع الـcatch-all لخطأ driver قاعدي + تعقيم الملخص + سوء استخدام البوابة + مرور القرار النقي السليم (محجوب/منتهٍ/لا سجلات) + الحارس البنيوي الدائم.

**ملاحظة تنفيذية**: أول تشغيل ruff أظهر I001 (ترتيب استيراد) على الملفين الجديدين — السبب: `core` غير مدرجة في `[tool.ruff] src` فيصنَّف طرفاً ثالثاً فتُدمج كتلة استيرادها مع pytest؛ صُحح بترتيب `concurrent.futures` قبل `dataclasses` (حرفياً) و`--fix` للدمج — درس موثق (MEM-025).

## 5. نتائج معايير النجاح

- [x] **اختبار timeout → REJECT أخضر ملصوق (بند G0-6)** — `test_timeout_is_classified_reject_and_logged`: مهلة محقونة 0.05s مقابل نوم 1.0s (هامش 20x) → `RiskCheckUnavailable(reject_reason=RISK_CHECK_UNAVAILABLE, failure_kind="timeout")` + سجل `risk_check_unavailable` مؤكد بcaplog:
  ```
  core/pipeline/tests/test_risk_gate.py::TestTimeoutScenario::test_timeout_is_classified_reject_and_logged PASSED
  core/pipeline/tests/test_risk_gate.py::TestCooldownFailClosed::test_timeout_on_read_means_cooldown_exists PASSED
  ```
- [x] **اختبار إسقاط DB → لا صفقة + سجل + استمرار أخضر (بند G0-5)** — `test_connection_drop_rejects_logs_and_system_continues`: `ConnectionError` أثناء القرار → REJECT مصنف + سجل + **استمرار** (لا استثناء يهرب، وفحص تالٍ سليم يُسمح به في نفس الجلسة):
  ```
  core/pipeline/tests/test_risk_gate.py::TestDbDropScenario::test_connection_drop_rejects_logs_and_system_continues PASSED
  core/pipeline/tests/test_risk_gate.py::TestDbDropScenario::test_driver_style_db_exception_is_also_classified_reject PASSED
  ```
- [x] **grep صفر fail-open في `core/` ملصوق** — الأداة الحية + الحارس الدائم `test_no_lenient_failure_markers_in_core`:
  ```
  $ grep -rn -E "fail_open|fail-open|FAIL-OPEN|PROCEED" core/ --include="*.py" | grep -v __pycache__
  (exit code: 1 — صفر تطابقات)
  ```
- [x] **فشل cooldown → حجب (الخطوة 3-ج)** — `test_read_failure_means_cooldown_exists` + `test_evaluation_failure_means_cooldown_exists` (سجل naive يرفضه النواة النقية يحجب أيضاً) + السيناريو السليم `test_healthy_read_passes_the_pure_decision_through`:
  ```
  core/pipeline/tests/test_risk_gate.py::TestCooldownFailClosed::test_read_failure_means_cooldown_exists PASSED
  core/pipeline/tests/test_risk_gate.py::TestCooldownFailClosed::test_evaluation_failure_means_cooldown_exists PASSED
  core/pipeline/tests/test_risk_gate.py::TestCooldownFailClosed::test_healthy_read_passes_the_pure_decision_through PASSED
  ```

**بوابات §4.1 الكاملة** (كلها في `docs/agent-artifacts/P0-6/`):
```
ruff check .            → All checks passed!                     (ruff-check-final.txt)
ruff format --check .   → 191 files already formatted            (ruff-format-final.txt)
pyright                 → 0 errors, 0 warnings, 0 informations   (عبر python -m — MEM-004)
pytest -q (كاملة منعزلة) → 1002 passed, 44 deselected (كان 987 → +15 جديداً)  (MEM-024)
pytest core/pipeline core/config/tests -q → 37 passed            (pytest-gate-tests.txt)
```
التحذير الوحيد في المجموعة الكاملة = `Pandas4Warning` من `pandas_ta` الإرثية (قائم قبل الجلسة، خارج core/).

## 6. الانحرافات وقائمة «لاحقاً»

- **لم يُنجز من نطاق الجلسة: لا شيء.** السيناريوهات الثلاثة + الغلاف + grep البنيوي كلها منفذة بأدلة.
- **خارج المخرجات الحرفية مبرراً**: `params.py` + `params.yaml` + `test_params.py` (R5: قيمة المهلة لا تُكتب literal — سابقة P0-4/P0-5 بbump meta).
- **E-D إشعاري 1**: إدخال execution-log بتاريخ 2026-09-11 وسمّ P0-5-F1 «الجلسة رقم 11» بينما الفهرس الرقمي §8 يعيّن 11 لـP0-6 (P0-5-F1 جلسة إصلاح خارج الترقيم، H8) — لم أعدّل المدخل القديم؛ ترقيم هذه الجلسة يتبع الفهرس.
- **E-D إشعاري 2**: معرفة المالك بالحد `60_000` ms (سقف sanity للمهلة في params.py) — قراءة أمان بنيوية داخل نطاق المُحمّل، قابلة للتعديل عبر params دون كود.
- **«لاحقاً» (سُجلت ولم تُنفذ — H4)**:
  1. تمرير timeout من params إلى الغلاف يحدث عند تركيب pipeline الفعلي (P0-14): `params.pipeline.risk_check_timeout_ms / 1000.0` — القيمة موجودة الآن في المصدر الوحيد.
  2. فحص correlation يستخدم نفس الغلاف عند بنائه (P0-14) — الضمانة البنيوية موثقة في docstring الوحدة.
  3. عامل المهلة المتخلف (thread لا يُقتل في Python) تُظهره مراقبة P0-14 — توثيق مقبول لوضع Paper.
  4. تنسيق JSON المنظم للسجلات (4.3-5) ملك P0-14؛ السجلات الآن token + key=value قابلة للـgrep.

## 7. تحديثات المنظومة

- **INDEX.md**: صف P0-6 → ✅ مكتملة بتقريره.
- **الذاكرة**: MEM-025 (وسم deps — تصنيف ruff لcore/) — المجموع 25.
- **execution-log.md**: سطرا اليوم (ما أُنجز + المعيار / ما علِق).
- **progress.md**: 987 → **1002** اختباراً · الذاكرة 24 → 25 · عدّاد الالتزامات يتزحزح +2.
- **artifacts**: `docs/agent-artifacts/P0-6/` (ruff check/format + pytest البوابة + grep + manifest بhashes).
- **params.yaml**: v0.4.0 (المصدر الوحيد — fingerprint يتتبعه اختبار الحساسية القائم).

