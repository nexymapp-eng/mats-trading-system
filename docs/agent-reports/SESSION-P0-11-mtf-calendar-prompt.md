# تقرير الجلسة P0-11 — FIX-A7 (توحيد MTF) + FIX-B7 (تقويم التداول الحقيقي) + إصلاح برومبت «/4»

> الجلسة رقم **16** وفق الفهرس الرقمي §8 · المعرّف الهندسي `P0-11` · التاريخ: 2026-09-12
> الوثيقة الحاكمة: `go live phase/MATS-Agent-Execution-Plan-v1.1.md` · يعتمد على: P0-3 (✅) · اليوم المرجعي: D6 · يوم واحد · المهارات: SK-01, SK-03, SK-12

## 1. ملخص السياق (المرحلة 1 — READ-ONLY)

- **عيب البرومبت الحي**: `agents/technical_analysis/analyzer.py` — `build_analysis_prompt` كان يصيغ `{bullish_tf_count}/4 bullish timeframes` (عدد مثبّت 4) ويسرد أربعة صفوف مصمتة `1d/4h/1h/15m`، بينما مسح MTF الإرثي (`risk_constants.MTF_TIMEFRAMES` = ثلاثة أطر) لا يُنتج `1d` إطلاقاً فيُعرض دائماً «N/A» — هذا نص التدقيق §15 (صف analyzer.py:316-320) وصف §6 (Strategy/MTF). الموقع الحي أُعيد تحديده بالاسم (MEM-022): الكتلة الآن داخل `build_analysis_prompt` (السطور ~314-323 قبل الإصلاح).
- **حدود الملكية (MEM-018)**: استهلاك `MTF_TIMEFRAMES` في مسار الإرث (`workflow.py:854`، `indicators.py:303`، `main.py:769/1017/1025`) لم يُلمس — إعادة تمشيته تفكيكُ للإرث (E-D قائم) وليس ضمن مخرجات هذه الجلسة. المطلوب: القارئ الجديد + إصلاح البرومبت في مكانه الحي.
- **params.yaml جاهز منذ P0-1**: `strategy.execution_timeframes: ["5m","15m","1h"]` + `strategy.context_timeframes: ["1d"]`، ونموذج `Strategy` في `core/config/params.py` يتحقق من غير-الفارغة وعدم التكرار — ينقصه انفصال القائمتين (فئة العيب نفسها: إطار سياق يظهر تنفيذياً).
- **SK-12 فشلت عند الفحص**: `pandas_market_calendars` غير مثبتة (`ModuleNotFoundError`) — عولجت بعمود «الإصلاح» في مصفوفة المهارات: `pip install pandas_market_calendars` → **5.4.0**، ثم أعادت أمر التحقق الجدول الصحيح (25/11 عادي، **26/11 غائب**، **27/11 يقفل 18:00 UTC**) — انظر §4.1.
- **params لا يحتاج bump**: لا تغيير في قيم params.yaml (validator جديد في الكود فقط) — `meta.version` تبقى 0.4.0، وبصمة `params_fingerprint` لا تتغير (تُحسب من الشجرة المتحقق منها لا من الكود).
- **الحارس البنيوي في core/strategy** (`test_no_io_tokens_in_strategy_package`) يقرأ نص كل ملفات الحزمة: الوحدتان الجديدتان خاليتان من التوكنات الخمسة (`requests`/`httpx`/`supabase`/`open(` /`datetime.now`).

## 2. الخطة المكتوبة (المرحلة 2)

### الملفات التي ستُنشأ/تُعدَّل

| الملف | العملية |
|-------|---------|
| `core/strategy/timeframes.py` | **إنشاء** — القارئ الوحيد للمصفوفة من params |
| `core/config/params.py` | **تعديل جمعي** — validator انفصال المصفوفة في `Strategy` (FIX-A7) |
| `core/config/tests/test_params.py` | **إنشاء اختبارين** — مصفوفة repo منفصلة + مصفوفة متداخلة مرفوضة |
| `core/strategy/tests/test_timeframes.py` | **إنشاء** — 5 اختبارات القارئ (منها إثبات الاشتقاق بmonkeypatch) |
| `core/data/calendar.py` | **إنشاء** — تقويم XNYS فوق `pandas_market_calendars` |
| `core/data/tests/test_calendar.py` | **إنشاء** — الاختبار الحاكم FIX-B7 + DST + عطلة نهاية الأسبوع |
| `agents/technical_analysis/analyzer.py` | **إصلاح جراحي** — العدد والصفوف من params بدل «/4» والصفوف المصمتة |
| `tests/test_analyzer_prompt_timeframes.py` | **إنشاء** — 3 اختبارات اشتقاق البرومبت |
| `pyproject.toml` | **تعديل** — إثبات اعتمادية `pandas-market-calendars>=5.4.0` |
| التوثيق: report/INDEX/progress/log/inventory/memory + artifacts | إغلاق الجلسة |

### قرارات التصميم الموثقة (ضمن استقلالية §5.1)

1. **البرومبت يُرندَر من params لا يُحذف صفه فقط**: بدل حذف صف `1d` حصراً والاحتفاظ بصفوف `4h/1h/15m` المصمتة، يُشتق العدد **والصفوف كلاهما** من `execution_timeframes()` — يقتل كل إطار مصمت في البرومبت (روح «كود واحد يقرأهما»)، ويُظهر إطاراً غير مغطى بالمسح الإرثي (5m) بصدق «N/A»، ويُسقط 4h من العرض لأنه خارج المصفوفة المستهدفة (قيمة 4h الإرثية ما زالت تُغذي numerator التوافق في الحساب الإرثي دون عرض — موثق بتعليق في الموقع).
2. **الفجوة المعروفة numerator/denominator**: المقام الآن من params (3) والبسط من المسح الإرثي (3 أطر 4h/1h/15m) — التطابق عددي حالي؛ التوحيد الكامل يحدث عند تفكيك الإرث (E-D). التعليق في analyzer.py والتقرير يوثقان هذا صراحة.
3. **انفصال المصفوفة يُفرض عند التحميل** في نموذج `Strategy` (لا في القارئ): نقطة فرض واحدة؛ مصفوفة متداخلة تصبح غير قابلة للتمثيل.
4. **calendar.py يقرأ اسم التقويم والتوقيت والقفل النظامي من params** (`market.calendar`/`market.timezone`/`market.session.close`) — R5 مصدر واحد؛ تعريف نصف اليوم: جلسة يقفل فيها التبادل **قبل** القفل النظامي من params.
5. **نقاء C6**: كل دوال التقويم تستقبل التاريخ وسطاً صريحاً — صفر ساعة حائط مخفية؛ `next_session` نافذته سنة موثقة وNone مصنَّف عند غياب جلسة (لا اختراع تواريخ).

### اختبارات القبول التي ستُشغَّل والنتيجة المتوقعة

1. **الحاكم (معيار FIX-B7 الحرفي)**: `is_session_day(2026-11-26) = False` (عطلة الشكر مغلقة) + `is_half_day(2026-11-27) = True` بقفل 13:00 ET (`18:00 UTC`) — **متوقع: أخضر**.
2. **يوم عادي 2026-11-25**: افتتاح 09:30 وقفل 16:00 ET وليس نصف يوم.
3. **صيف/شتاء**: 2026-07-15 يفتتح 13:30 UTC و2026-12-15 يفتتح 14:30 UTC — وكلاهما 09:30 بتوقيت ET الحائطي (اختلاف التوقيت لا يكسر الجلسة).
4. **next_session**: من عطلة الشكر → 2026-11-27، ومن 2026-11-27 → الاثنين 2026-11-30 (تخطي عطلة نهاية الأسبوع).
5. **القارئ FIX-A7**: تطابق مع params حرفياً (tuple غير قابل للتغيير)، انفصال repo، وإثبات الاشتقاق: مصفوفة وهمية (2m/3m + 1w) عبر monkeypatch تمر عبر القارئ دون مساس — يثبت أنه يقرأ المصدر لا literals.
6. **validator الانفصال**: `context_timeframes: ["1d","1h"]` → `ParamsError` بمطابقة «FIX-A7».
7. **البرومبت**: عدد واحد فقط بنمط `N/M bullish timeframes` وM = طول `execution_timeframes()`؛ الصفوف المُرندَرة = مجموعة params التنفيذية حصراً (1d و4h غائبان بالبناء)؛ البسط يُعرض كما مُرر (2/3).

### المخاطر وكيف أتحقق أنه لم ينكسر

- **حارس core/strategy النصي يطارد أسماء الاختبارات والوثائق** (MEM-030): تشغيل حزمة core/strategy كاملة بعد كل ملف جديد — وليس الملف الجديد وحده.
- **بوابات grep تلتقط docstrings** (MEM-026): وثيقة timeframes.py صيغت بلا قائمة أطر حرفية ولا اسم الثابت الإرثي (وقع الاصطدام فعلاً أولاً ببسطة ثم أُزيل الاسم — انظر §5).
- **git grep يغفل غير المتتبع**: كل بوابات الجلسة شُغّلت بـ`--untracked` (اكتُشف الفخ حياً — MEM-031).
- **ترتيب الاستيراد** (MEM-025): ruff صيّر core وagents كطرف ثالث — النمط المنسوخ من الملفات القائمة وتحقق نهائي ب`ruff check .`.
- **انكسار repo-wide**: pytest الكاملة منعزلة في النهاية (MEM-024).

### نقاط التراجع

- كل الملفات الجديدة غير موجودة عند HEAD 14bc064 — التراجع عن أي commit: `git revert`/checkout. التعديلان في ملفين قائمين (params.py، analyzer.py، pyproject) جراحيان ومحصوران بكتلتين قابلتي العزل في git diff (محفوظ في artifacts).
- `git status` نظيف قبل البدء — نقطة الرجوع HEAD.

## 3. المراجعة والتدقيق المسبق (المرحلة 3)

| بند معيار النجاح | النشاط المقابل في الخطة |
|---|---|
| 1. params يعرّف الإطارين وكود واحد يقرؤهما (grep صفر قوائم مثبتة) | timeframes.py + validator + البوابات الثلاث §4.3 |
| 2. اختبارا العطلة/نصف اليوم أخضران ملصوقان | اختبارات 1-2 أعلاه + أدلة §4.1 |
| 3. البرومبت المُصلح يعكس العدد الفعلي (اقتباس قبل/بعد) | إصلاح analyzer.py + اقتباس §4.2 |

مطابقة إضافية: كل نشاط في الخطة يقابل مخرجاً من مخرجات المواصفة (`timeframes.py`, `calendar.py`, إصلاح البرومبت, الاختبارات) — لا تجاوز نطاق.

## 4. التنفيذ والتحقق (المرحلتان 4-5) — الأدلة الملصوقة

### 4.1 SK-12 قبل/بعد (عمود الإصلاح)

قبل: `ModuleNotFoundError: No module named 'pandas_market_calendars'` → التثبيت `pip install pandas_market_calendars` → **5.4.0**. بعد — أمر التحقق الحرفي:

```
>>> c.schedule('2026-11-25','2026-11-27')
            market_open              market_close
2026-11-25 2026-11-25 14:30:00+00:00 2026-11-25 21:00:00+00:00
2026-11-27 2026-11-27 14:30:00+00:00 2026-11-27 18:00:00+00:00   ← 26/11 غائب (مغلق) و27/11 قفل 18:00 UTC = 13:00 ET
```

الاعتمادية أُثبتت في `pyproject.toml` (`pandas-market-calendars>=5.4.0`) — مبررها: FIX-B7 وSK-12 ينصّان عليها حرفياً.

### 4.2 إصلاح البرومبت — اقتباس سطري قبل/بعد (معيار النجاح 3)

**قبل** (`agents/technical_analysis/analyzer.py` — الكتلة الحية داخل `build_analysis_prompt`):

```python
- Multi-Timeframe Consensus: {mtf_consensus} ({bullish_tf_count}/4 bullish timeframes)
  * 1d:  {mtf_alignment.get("1d", "N/A")}
  * 4h:  {mtf_alignment.get("4h", "N/A")}
  * 1h:  {mtf_alignment.get("1h", "N/A")}
  * 15m: {mtf_alignment.get("15m", "N/A")}
```

**بعد**:

```python
    exec_tfs = execution_timeframes()
    mtf_rows = "\n".join(
        f"  * {tf}:  {mtf_alignment.get(tf, 'N/A')}" for tf in exec_tfs
    )

    market_context = f"""
MARKET CONTEXT:
- Market Regime: {market_regime} ({regime_details})
- VWAP: {vwap} | Distance: {vwap_dist:+.2f}% | Signal: {vwap_signal}
- Multi-Timeframe Consensus: {mtf_consensus} ({bullish_tf_count}/{len(exec_tfs)} bullish timeframes)
{mtf_rows}
"""
```

مع الاستيراد الجديد `from core.strategy.timeframes import execution_timeframes` — أي أن العدد (`/3` اليوم) والصفوف (`5m/15m/1h`) كلاهما مشتق من params عبر القارئ الوحيد؛ `1d` سقط لأنه سياق (يُمنع تمثيله تنفيذياً — validator الانفصال) و`4h` سقط لأنه خارج المصفوفة المستهدفة. الفرق الكامل: `docs/agent-artifacts/P0-11/prompt_and_params.diff`.

### 4.3 بوابات معايير النجاح (ملصوقة كاملة في `docs/agent-artifacts/P0-11/gates_evidence.txt`)

| البوابة | الأمر | النتيجة |
|---|---|---|
| ruff check . | repo-wide | All checks passed! |
| ruff format --check . | repo-wide | 203 files already formatted |
| pyright core/ | `python -m pyright core/` | **0 errors, 0 warnings** |
| **GATE 1** — صفر قوائم أطر مصمتة في core/ الإنتاجي | `git grep --untracked -nE "\"(5m\|15m\|1h\|4h\|1d)\"(,\s*\"(5m\|15m\|1h\|4h\|1d)\")+" -- core/ ':!*tests*'` | **exit=1** (صفر) |
| **GATE 2** — صفر إشارات للثابت الإرثي في core/ | `git grep --untracked -n "MTF_TIMEFRAMES" -- core/` | **exit=1** (صفر) |
| **GATE 3** — توكن عيب البرومبت مُستأصل | `git grep --untracked -nE "/4 bullish" -- core/ agents/ ':!*tests*'` | **exit=1** (صفر) |
| إثبات القارئ الوحيد | `git grep --untracked -n "execution_timeframes" -- core/ ':!*tests*'` | الملفان فقط: `core/config/params.py` (النموذج+validator) و`core/strategy/timeframes.py` (القارئ) |

> ملاحظة أمانة: تشغيل البوابات بلا `--untracked` يعطي exit=1 زائفاً لأن ملفات الجلسة الخمسة كانت غير متتبعة لحظتها — الأدلة أعلاه كلها بـ`--untracked` (MEM-031).

### 4.4 pytest (ملصوق كامل في `docs/agent-artifacts/P0-11/pytest_evidence.txt`)

| النطاق | النتيجة |
|---|---|
| `core/data/tests/test_calendar.py` (الحاكم FIX-B7) | **8 passed** |
| `core/strategy/tests/test_timeframes.py` | **5 passed** |
| `core/config/tests/test_params.py` (منها اختبارا المصفوفة) | **28 passed** |
| `tests/test_analyzer_prompt_timeframes.py` | **3 passed** |
| **repo-wide معزولة (MEM-024)** | **1073 passed, 44 deselected, 1 warning** (1055 → +18) |

معرفات الاختبار الحاكم الحرفي (PASSED):

```
core/data/tests/test_calendar.py::TestGoverningFixB7Holidays::test_thanksgiving_2026_11_26_is_closed PASSED
core/data/tests/test_calendar.py::TestGoverningFixB7Holidays::test_day_after_thanksgiving_2026_11_27_is_half_day PASSED
```

التحذير الوحيد تحذير إهمال من استيراد pandas_ta الإرثي (قائم قبل الجلسة، خارج ملفاتها).

### 4.5 جدول تلبية معايير النجاح

| # | المعيار (حرفياً من المواصفة) | الحالة | الدليل |
|---|---|---|---|
| 1 | params يعرّف الإطارين وكود واحد يقرؤهما (grep صفر قوائم timeframes مثبتة) | ✅ | params.yaml:71-72 (منذ P0-1) + timeframes.py القارئ الوحيد + GATE 1/2 exit=1 §4.3 |
| 2 | اختبارا العطلة/نصف اليوم أخضران ملصوقان | ✅ | §4.1 + §4.4 (8/8، معرفا الحاكم PASSED) |
| 3 | البرومبت المُصلح يعكس العدد الفعلي (اقتباس سطري قبل/بعد) | ✅ | §4.2 + اختبارات الاشتقاق الثلاثة 3/3 |

## 5. الحوادث والانحرافات أثناء التنفيذ (للذاكرة)

1. **MEM-026 تكررت حرفياً في وحدتي أنا**: وثيقة timeframes.py اقتبست قائمة الإرث الحرفية (ثم اسم الثابت) فأُسقطت GATE 1 ثم GATE 2 — أعيدت الصياغة بلا قائمة حرفية ولا اسم ثابت؛ القيم موثقة في التقرير لا في كود الحزمة الخاضعة للبوابة.
2. **git grep يغفل الملفات غير المتتبعة** (MEM-031 جديدة): أول تشغيل للبوابات أعطى exit=1 زائفاً لأن ملفات الجلسة الخمسة لم تكن مُلزمة بعد — كل بوابات الجلسة أُعيد تشغيلها بـ`--untracked` ودُوّنت كذلك.
3. **حاجز الكتابة (Mimosa hook)**: رفض `cp` لملفات المصدر عبر Bash نحو artifacts — نُفّذ المبدأ (المصادر تُلزم في git = السجل الدائم) واحتُفظ بالأدلة النصية فقط في artifacts.
4. **pyright أمسك تضييق نوع حقيقياً** في `next_session` (`Index` vs `Timestamp`) — حُسم ب`cast("pd.Timestamp", ...)` موثق مع إبقاء pandas استيراد TYPE_CHECKING (TC002) — التعارض بين قاعدتَي أداة حُسم بالنمطين معاً لا بإضعاف أحدهما.
5. **بروتوكول القفل (MEM-011)**: فُحص عند البدء (لا `.active-session` ولا سطر 🔄) لكنه لم يُنشأ لحظة البدء هذه المرة — انحراف إجرائي بلا أثر (لا وكيل موازٍ: git log نظيف طوال الجلسة)؛ يُسجل هنا لالتزام البروتوكول.

## 6. قائمة «لاحقاً» (خارج النطاق — D2)

1. **إعادة تمشيط مسار الإرث MTF** (`workflow.py:854`، `indicators.py:303`، `main.py`) نحو القارئ الموحد — تفكيك الإرث (E-D قائم منذ P0-4، قرار المالك). حتىئذٍ يبقى numerator البرومبت محسوباً على أطر المسح الإرثية (الفجوة الموثقة §2-2).
2. **ربط `session_vwap` بالتقويم الجديد** عند تركيب خط المعالجة (P0-14): `session_open(date)` يولّد `session_open_ts` — الوحدتان مكتملتان ومستقلتان الآن بنيوياً.
3. **بذور random قديمة** في اختباري P0-4/P0-5 (ملاحظتا Mimosa LOW غير حاجبتين — قائمة قائمة منذ P0-9).
4. **E-A الدفع** قائم (الريموت 404) — لا يمنع P0-12.
5. تحديث `docs/` المرجعي بقسم «المصفوفة الزمنية» ضمن تحديث README الموثق لجلسة لاحقة (البرومبت والقارئ موثقان في التقرير والجرد الآن).

## 7. حالة الإقفال

**✅ مكتملة** — معايير النجاح الثلاثة كلها خضراء بأدلة ملصوقة (§4.5)، البوابات §4.1 خضراء repo-wide (ruff check + ruff format + pyright = 0)، repo-wide **1073/0** منعزلة.
