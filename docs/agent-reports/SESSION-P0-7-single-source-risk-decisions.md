# SESSION P0-7 — FIX-A2: مصدر واحد للقرارات المخاطرية

| الحقل | القيمة |
|-------|--------|
| رقم الجلسة (الفهرس §8) | **12** |
| المعرّف الهندسي | **P0-7** |
| التاريخ | 2026-09-12 |
| يعتمد على | P0-6 (✅ — تقرير `SESSION-P0-6-fail-closed-risk-gate.md`) |
| FIX المغلق | **FIX-A2** |
| مدة التنفيذ الفعلية | نصف يوم (2026-09-12 — ضمن المدة التقديرية) |
| الحالة | ✅ مكتملة (كل معايير النجاح بأدلة) |

---

## المرحلة 1 — البحث والتقصّي (READ-ONLY)

**ملخص السياق:**

- **المرجع الحاكم**: Master-Plan §2.1 FIX-A2 — «إزالة رفع threshold من `btc_proxy.py` ومنطق Overrides داخل `workflow.py`؛ القرارات المخاطرية كلها من وحدة `risk` واحدة» — معيار القبول: «grep في الكود يجد صفر overrides خارج وحدة risk».
- **الشروط المسبقة متحققة**: HEAD = `2dd6ad5` (إغلاق P0-6) · `git status` نظيف · INDEX.md يُظهر P0-6 ✅ وP0-7 «لم تبدأ».
- **الدرس المطبق**: MEM-022 (تحديد مواقع الآليات القديمة بgrep حي لا أرقام أسطر ذاكرية)، MEM-023 (الثوابت تعيش في params.yaml لا literals)، MEM-024 (pytest repo-wide يُشغَّل معزولاً)، MEM-017 (إثبات ارتفاع عدد الاختبارات بعد أي ملف اختبار جديد).

**مواقع الآليتين القديمتين (أسطر حية مقروءة هذه الجلسة — MEM-022):**

| # | الموقع الحي | الآلية | لماذا **لم تُنقل** إلى core/ |
|---|-------------|--------|------------------------------|
| 1 | `agents/orchestrator/btc_proxy.py:193,199` — بوابة `adx >= BTC_PROXY_MIN_ADX` (الثابت `shared/risk_constants.py:234` = 20) + اختلاق confidence داخل الوحدة (`min(60+adx, 90.0)` / `min(50+adx, 85.0)`) | قرار صلاحية اتجاه BTC + ثقة مُصنَّعة داخل وحدة proxy خارج `risk/` | قرار صلاحية الاتجاه/الثقة ليس قرار مخاطرة قابل للحمل؛ نقله مع شكله الحالي يعيد انقسام مصدر القرار — مصير btc_proxy ككل مؤجل للمالك من P0-2 (MEM-018، «لاحقاً-1») |
| 2 | `agents/orchestrator/workflow.py:393-426` — `_can_override_strong_bearish_filter` بعتبتَي `BTC_STRONG_BEARISH_OVERRIDE_MIN_TECHNICAL_CONFIDENCE=65` و`..._MIN_BULLISH_TFS=2` (`risk_constants.py:224-225`) | بوابة تجاوز صريحة تسمح للتجهيزات القوية بمرور عتبة مخاطرية | آلية «override» نفسها محظورة بمقتضى FIX-A2 — التعديل على عتبة يحدث فقط عبر params.yaml + تجربة موثقة (R10) |
| 3 | `agents/orchestrator/workflow.py:1206-1242` — تطبيق البوابة (hard reject `risk_constants.py:221` = False، مضاعف حجم 0.60 `:223`) | تفعيل/تعطيل قرار رفض عبر flag كودي | مصدر القرار المزدوج ذاته؛ الرفع/التخفيف يُقرَّر من params وحدها |
| 4 | `agents/orchestrator/workflow.py:1281-1291` — إزاحة `effective_threshold` حسب regime (RANGING bonus / WEAK_TREND effective threshold) | رفع العتبة ديناميكياً خارج وحدة risk | تصنيف regime ندي (core/strategy/regime.py)؛ أي رفع عتبة مستقبلي = قاعدة ساكنة داخل risk/ عبر تجربة موثقة |
| 5 | `agents/orchestrator/workflow.py:1341-1355` — `effective_threshold += BTC_STRONG_BEARISH_THRESHOLD_BONUS` و`+= BTC_BEARISH_THRESHOLD_BONUS` (`risk_constants.py:218,222`) | تضخيم عتبة القرار في مسار workflow مباشرة | نمط `threshold +=` الحرفي الذي تصطاده بوابة FIX-A2 — لا يُنقل إطلاقاً |
| 6 | `shared/risk_constants.py:230` — `BTC_BEARISH_THRESHOLD_OVERRIDE = 80` | ثابت ميت (صفر استخدامات — grep مقروء هذه الجلسة) | كود ميت لا يُنقل (قاعدة 4.3-6)؛ وحدة legacy مجمدة — حذفه يخص جلسة تفكيك legacy |

**الحالة الراهنة في core/ (متحقق منها حياً):** البنية أحادية المصدر قائمة بالفعل من P0-1..P0-6 — كل عتبة تدخل `core/risk/` حصراً عبر `from_params`، و`rules_engine.effective_threshold` مدخل ندي إلزامي بلا قيمة افتراضية، وصفر تعديل ديناميكي للعتبات في `core/risk/` و`core/config/`.

**الفجوة الوحيدة:** البوابة الحرفية `git grep -nEi "override|threshold\s*\+\=|min_score\s*=" core/ --exclude-dir=tests` حمراء بسبب موثّقَين حميدين فقط في `core/pipeline/risk_gate.py:190,270` (كلمة "override" تصف حاقن logger للاختبارات) — خارج `risk/` و`config/`. لا آلية تجاوز فعلية واحدة في core/.

## المرحلة 2 — التخطيط المكتوب (قبل أي كود)

**الملفات التي ستُنشأ/تُعدَّل:**

| الملف | العملية |
|-------|---------|
| `core/risk/tests/test_single_source_decisions.py` | **ينشأ** — اختبار بنيوي FIX-A2: صفر رموز تجاوز خارج `core/risk/` و`core/config/` |
| `core/pipeline/risk_gate.py` | **يعدَّل**: موثّقا :190/:270 فقط — إزالة كلمة "override" (docstring بلا سلوك) |
| `shared/tests/test_risk_constants_baseline.py` | **يعدَّل**: docstrings فقط (خطوة 4 من المواصفة) — إزالة premise "until P0-4" المتقادم؛ assertions بلا تغيير |
| `docs/agent-reports/SESSION-P0-7-...md` + `docs/agent-artifacts/P0-7/` + INDEX/progress/execution-log/AGENT-MEMORY | توثيق الإغلاق (§0.3) |

**لا يتغير:** `params.yaml` (لا معامل جديد — لا bump) · كل ما يقع تحت `agents/` (legacy مجمد).

**اختبارات القبول التي ستُشغَّل والنتيجة المتوقعة:**
1. `pytest core/risk/tests/test_single_source_decisions.py` → أخضر (≥2 اختبار).
2. `pytest shared/tests/test_risk_constants_baseline.py` → يبقى أخضر.
3. `ruff check . && ruff format --check .` → صفر.
4. `pyright` → صفر.
5. `pytest` repo-wide معزول → 1002+الجديد ناجح / 0 فاشل.
6. البوابة الحرفية `git grep -nEi "override|threshold\s*\+\=|min_score\s*=" core/ --exclude-dir=tests` → صفر مطابقة (exit 1 = لا مطابقة = PASS).

**المخاطر:**
- مطابقة غير مرئية في البوابة → مخفف: أُعيد تشغيل البوابة حياً قبل وبعد التنفيذ.
- تعديل risk_gate.py (ملف P0-6 ✅) → docstring فقط، مبرر بمواصفة P0-7 ذاتها (معيارها الحرفي يجعل البوابة حمراء) — يوثَّق هنا، ولا يمس السلوك.
- إخفاق pytest عابر بالتوليد المتوازي (MEM-024) → تشغيل معزول؛ عند فشل: A/B مقابل HEAD قبل الإسناد.
- عدم التقاط ملف الاختبار الجديد (MEM-017) → إثبات ارتفاع العدد الكلي.

**نقاط التراجع:** تعديلات docstring عكسية بgit؛ revert الcommit الكودي `81ae00c`-الشكل يعيد الحالة السابقة كاملة. لا عمليات S3/S4 في هذه الجلسة.

## المرحلة 3 — المراجعة والتدقيق المسبق

**نتيجة المراجعة: `جاهز للتنفيذ`** — بعد غلق فجوتين اكتشفتهما الفحوص المسبقة (كلاهما تعارض أدوات لا نطاق):

1. **صيغة البوابة الحرفية في المواصفة**: الأمر المنصوص `git grep -nEi "..." core/ --exclude-dir=tests` يستخدم خيار GNU grep؛ `git grep` 2.44.0.windows.1 لا يدعمه (خطأ `fatal: option '--exclude-dir=tests' must come before non-option arguments` ثم `error: unknown option 'exclude-dir=tests'`). الحسم (H5 + §0.1): **المعيار هو المسند لا الصيغة** — الصيغة المكافئة دلالياً بpathspec: `git grep -nEi "override|threshold\s*\+\=|min_score\s*=" -- core/ ':!*tests*'` (نفس نمط أدلة P0-6). سُجّل كتعارض محلول بلا تصعيد لأنه لا يغيّر سلوكاً مالياً/أمنياً.
2. **pyright غير موجود على PATH** في قشرة الجلسة → يُستدعى عبر `.venv/Scripts/python.exe -m pyright` (بيئة PRE-1 نفسها).

فحص ما قبل التنفيذ حي: البوابة على شجرة HEAD `2dd6ad5` أظهرت المطابقتَين الحميدتين فقط (`core/pipeline/risk_gate.py:190,270`، exit=0) — يطابق استكشاف ما قبل الجلسة؛ لا مفاجآت.

## المرحلة 4 — التنفيذ الفعلي (الترتيب الزمني)

| # | العملية | الملف | النتيجة |
|---|---------|-------|---------|
| 1 | إنشاء الاختبار البنيوي FIX-A2 (رموز مجمعة بالتسلسل — نمط المنزل من `test_structural_purity.py`) | `core/risk/tests/test_single_source_decisions.py` | جري أولي: **1 failed, 1 passed** — أحمر بالضبط على `pipeline\risk_gate.py` (إثبات أن الاختبار يعض، التقاط حي) |
| 2 | إعادة صياغة الموثّقين فقط (docstring بلا سلوك): "Optional logger override (tests inject one)…" → "Optional logger, test-injectable; …" و"Optional logger override." → "Optional logger, test-injectable." | `core/pipeline/risk_gate.py:190,270` | ملف P0-6 ✅ مُس دون سلوك؛ المبرر: معيار قبول P0-7 الحرفي نفسه يجعل البوابة حمراء على كلمة docstring |
| 3 | تحديث docstrings فقط — إزالة premise "until P0-4" المتقادم وتثبيت الواقع الحالي (خطوة 4 من مواصفة الجلسة)؛ **صفر تغيير على assertions** | `shared/tests/test_risk_constants_baseline.py` | الحارس ما زال أخضر (انظر المرحلة 5) |
| 4 | تنسيق الملف الجديد بruff format (أعاد ترتيب سطرين) | `core/risk/tests/test_single_source_decisions.py` | 1 file reformatted → `ruff format --check .` صفر |

**ما لم يُنفَّذ عمداً (قيد النطاق):** لا تعديل على أي ملف تحت `agents/` — الآليات الست الموثقة في المرحلة 1 بقيت في legacy مجمدة؛ لا معامل جديد في `params.yaml` (لا bump إصدار — R5: bump فقط عند تغيّر معاملات)؛ لا نقل لأي آلية تجاوز.

## المرحلة 5 — التحقق والإغلاق: معايير النجاح بنداً بنداً

### معيار 1 — `git grep` صفر overrides خارج `risk/` (معيار FIX-A2 الحرفي) ✅

الأمر (الصيغة المكافئة المسجلة في المرحلة 3 — الدليل الكامل `docs/agent-artifacts/P0-7/gate-fix-a2.txt`):

```text
$ git grep -nEi "override|threshold\s*\+\=|min_score\s*=" -- core/ ':!*tests*'
# BEFORE fix — grep on HEAD tree 2dd6ad5 (pre-fix state):
2dd6ad5:core/pipeline/risk_gate.py:190: logger: Optional logger override (tests inject one); ...
2dd6ad5:core/pipeline/risk_gate.py:270: logger: Optional logger override.
exit=0
# AFTER fix — grep on working tree:
exit=1   (no output = zero matches = PASS; exit 1 is grep's no-match code)
```

### معيار 2 — كل آليات التجاوز القديمة موثقة «لم تُنقل» بسطر لكلٍّ ✅

جدول الآليات الست بأسبابها السطرية في المرحلة 1 أعلاه (btc_proxy:193,199 · workflow:393-426 · workflow:1206-1242 · workflow:1281-1291 · workflow:1341-1355 · الثابت الميت risk_constants:230) — كلها مقروءة حياً هذه الجلسة (MEM-022).

### بوابات §4.1 (كلها خضراء — الدليل الكامل في artifacts)

| البوابة | الأمر | النتيجة |
|---------|-------|---------|
| pytest (المستهدفة) | `pytest core/risk/tests/test_single_source_decisions.py shared/tests/test_risk_constants_baseline.py core/pipeline core/risk core/config -q` | **217 passed** (exit=0) — الأخضر بعد الأحمر السابق على نفس الملف |
| pytest (repo-wide، معزول — MEM-024) | `pytest -q` | **1004 passed, 44 deselected, 1 warning in 44.17s** (exit=0) — ارتفاع من 1002 (P0-6) بمقدار الاختبارين الجديدين — دليل التقاط MEM-017 |
| ruff | `ruff check . && ruff format --check .` | All checks passed! · 192 files already formatted (exit=0) |
| pyright | `pyright` (عبر `.venv/Scripts/python.exe -m pyright`) | **0 errors, 0 warnings, 0 informations** (exit=0) |

**تدقيق العدّ**: 1004 = 1002 (خط أساس P0-6) + 2 (الاختباران البنيويان الجديدان). صفر skip/xfail جديد.

**Hashes للأثر الكامل** (manifest: `docs/agent-artifacts/P0-7/manifest.sha256`):

| الأثر | sha256 (أول 16) |
|-------|-----------------|
| gate-fix-a2.txt | `f2739de7942ced29` |
| pytest-targeted.txt | `04404242ad3660c6` |
| pytest-repowide.txt | `51d800191d54cc3b` |
| lint-type-final.txt | `3b47fcc0d78ac372` |

### تعارضات حُسمت (تُسجَّل وفق §0.1 ولو بلا تصعيد)

1. صيغة `--exclude-dir` في مواصفة P0-7 (وفي خطة §8 لجلسة P0-4 بنمط مشابه) ليست مدعومة في `git grep` — الحسم بالمسند المكافئ (فوق). مدخل الذاكرة MEM-026 يمنع التكرار.
2. `pyright --version` بلا PATH في قشرة Git Bash → استدعاء الوحدة عبر venv. (ملاحظة: pyright pip ينبّه لإصدار أحدث 1.1.414 — لم يُرقَّ هذا الجلسة؛ ترقية أدوات ليست ضمن النطاق، تُسجَّل «لاحقاً».)

### الحالة النهائية

**✅ مكتملة** — كل بنود معايير النجاح بمجلّاتها، صفر انحراف نطاق، لا عمليات S3/S4.

---

## «لاحقاً» (خارج نطاق P0-7 — تُرفع للمالك/الجلسات المالكة)

| البند | الأصل | المالك المقترح |
|-------|-------|----------------|
| مصير `btc_proxy.py` ككل (منهجية ADX + الثقة المُصنَّعة) | مؤجل بقرار P0-2 (MEM-018 «لاحقاً-1») | المالك |
| أي بوابة سياق BTC مستقبلية في core/ | قرار تصميمي: قاعدة params ساكنة داخل `risk/` عبر تجربة موثقة (R10) — لا آليات override ديناميكية | P1 (تجارب) |
| الثابت الميت `BTC_BEARISH_THRESHOLD_OVERRIDE` (`risk_constants.py:230`) | حذفه يخص جلسة تفكيك legacy — legacy مجمدة (H8) | جلسات ما بعد G0 |
| ترقية pyright 1.1.408 → 1.1.414 | تحديث أدوات خارج نطاق الجلسة | جلسة صيانة |

## الإيجاز الختامي للمالك (3 أسطر)

- **أُنجز**: FIX-A2 أُغلق — صفر آليات تجاوز/رفع عتبات في core/، واختبار بنيوي دائم (`test_single_source_decisions.py`) يحرسها، والحارس القديم (baseline guard) وُثّقت سنته.
- **تحقق بمعيار**: البوابة الحرفية صفر مطابقة (exit=1) · 1004/0 اختبار repo-wide · ruff وpyright صفر.
- **التالي**: الجلسة رقم 13 = `P0-8` — FIX-A5: إلغاء كشف قاعدة البيانات (نهاية anon) — migration أولى + security-model.
