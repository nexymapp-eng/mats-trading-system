# تقرير الجلسة P0-2 — استخلاص المؤشرات النقية إلى strategy/indicators.py

| الحقل | القيمة |
|-------|--------|
| التاريخ | 2026-09-11 |
| رقم الجلسة | 07 |
| المعرّف | P0-2 |
| المسار/اليوم | P0 / D2-أ |
| الحالة النهائية | ✅ مكتملة (كل معايير النجاح بأدلة ملصوقة) |
| commit(s) | a4a9640 (الوحدة) · 60f7965 (الاختبارات) · fb2a97b (الإغلاق) · 7e11a80 (إزالة pycache استُدست بالخطأ عبر add -f — MEM-019) · (التزام التوثيق الختامي) |

## 1. ملخص السياق (مرحلة التقصّي — كُتب قبل أي كود)

**أين يقع العمل فعلياً (مقروء هذه الجلسة — قاعدة H1):**

مصدرا الرياضيات المؤشرية في الكود القديم اثنان، وسبرتُهما كاملين:

1. `agents/technical_analysis/indicators.py` (548 سطراً): المؤشرات الأساسية (RSI/MACD/BBANDS/EMA/ATR/ADX/STOCHRSI/OBV) **مفوَّضة لمكتبة pandas-ta** عبر نداء `df.ta.*` (السطر 431، استيراد متأخر) — لا يوجد جسم رياضي مكتوب يدوياً لها هنا. الخالص الصرف فيها: `_as_series` (:177-189)، جسم `_session_vwap` الداخلي (:211-216)، `_to_decimal` (:339-347)، `_classify_volume_trend` (:350-359)، `BOLLINGER_WIDTH_AVG_WINDOW` (:363)، `_INDICATOR_COLUMN_PREFIXES` (:369-379)، `_find_column` (:382-395)، `_get_bollinger_value` (:398-406). أما `detect_market_regime` (:91-174) و`calculate_vwap` (:192-265) و`calculate_mtf_alignment` (:268-336) و`calculate_indicators` (:409-548) فمختلطة (استدعاءات `log(...)` عند :113/:165/:263/:328/:474-479/:538-546) وملكُها جلسات لاحقة (P0-3/P0-10/P0-11).
2. `agents/orchestrator/btc_proxy.py`: يحوي **النسخ المكتوبة يدوياً الوحيدة**: `_ema` (:26-34 — SMA-seed ثم تكراري بـ k=2/(p+1)) و`_adx` (:37-99 — DM/TR بتعريفات حرفية + `wilder_smooth` :64-70) — كلتاهما نقيتان فعلاً.

**الفجوة**: `core/strategy/` لا يحوي سوى `__init__.py` (سطر توثيقي واحد) — لا توجد أي دوال مؤشرات نقية للنواة الجديدة والمحرك (القاعدة الذهبية C2).

**افتراضات ثبتت بالفحص:**
- البيئة: pandas 3.0.5 + numpy 2.5.3؛ **pandas_ta 0.4.71b0 مستوردة وتعمل بالنداء المباشر** (`pandas_ta.rsi(series, length=14)` → 70.4641 ✓، `pandas_ta.atr(h,l,c,length=3)` → [nan,nan,nan,1.2,1.2667] ✓) لكن **accessor `.ta` مكسور** على pandas 3.0.5 (`AttributeError: 'Series' object has no attribute 'ta'`) — أي أن الكود القديم نفسه لا يعمل في هذه البيئة كما هو؛ المؤشرات الجديدة ستحاكي **تعريفات pandas-ta الافتراضية** بالنداء المباشر للتحقق المتقاطع.
- عدّاد الاختبارات المرجعي (MEM-003): `pytest --collect-only` = **676/720 (44 مستبعدة integration)** — مطابق لآخر قيمة موثقة، صفر انحدار.
- حالة الجلسة (MEM-008/011): `core-v2` @ `0fef37f`، لا commits غريبة، لا قفل 🔄 سابق؛ P0-1 ✅ موثقة.

**اكتشاف جوهري أثناء التقصي (خلل في المصدر لا يُنقل كما هو):**
`btc_proxy._adx` (:96-97) يُسوّى DX النهائي عبر `wilder_smooth` الذي **يزرع أول قيمة بمجموع خام** (`sum(data[:p])`، :67) بدل المتوسط — والعودة التكرارية `prev − prev/p + v` خطية، لذا كل قيم الناتج **مضروبة بـ period** (14×) عن ADX الكلاسيكي. تعليق الدالة نفسها (:38-44) يعلن نيّة إرجاع "True ADX" — أي أن التنفيذ يناقض توثيقه الذاتي. عتبة `BTC_PROXY_MIN_ADX=20` قُوّمت على هذا المقياس المتضخم محلياً. هذا **عيب مؤكد** يُطبق عليه ممنوعات الجلسة: لا يُصلح في الوكيل القديم (خارج النطاق) ولا يُنقل إلى النواة الجديدة (سيلوّث عتبات params القادمة في P0-3: `adx_trending: 25` المُقوّمة على مقياس pandas-ta الكلاسيكي الذي تستهلكه `detect_market_regime` عبر `calculate_indicators`). القرار (H5، الأكثر أماناً): `adx` الجديدة تتبع تعريف Wilder الكلاسيكي (بذرة متوسط) المطابق لـ pandas-ta — **نفس تعريفات DM/TR حرفياً من btc_proxy** — والانحراف موثق هنا + مدخل ذاكرة + قائمة «لاحقاً» لقرار مصير `btc_proxy`.

## 2. الخطة المكتوبة (قبل التنفيذ)

**ملفات تُنشأ/تُعدَّل:**
| الملف | العملية |
|---|---|
| `core/strategy/indicators.py` | **إنشاء** — الوحدة النقية الجديدة (الوحيدة من الكود) |
| `core/strategy/tests/test_indicators.py` | **إنشاء** — الاختبارات (نمط core/config/tests: بدون `__init__.py`) |
| `docs/agent-reports/SESSION-P0-2-indicators-extraction.md` | إنشاء (هذا التقرير) |
| `docs/agent-reports/INDEX.md` | تعديل — قفل 🔄 ثم ✅ |
| `docs/progress.md`، `docs/execution-log.md` | تعديل — سطرا إغلاق |
| `docs/agent-memory/AGENT-MEMORY.md` | تعديل — مدخل MEM-018 |
| `docs/agent-artifacts/P0-2/` | إنشاء — أدلة كاملة + manifest sha256 |
| الوكلاء القديمة (`agents/**`) | **لا تعديل إطلاقاً** — نسخ-تنقية فقط |

**واجهة `core/strategy/indicators.py`** (كل الفترات وسائط إلزامية — صفر أرقام سحرية، R5):
`ema(prices, period) -> pd.Series` · `rsi(closes, period) -> pd.Series` · `atr(high, low, close, period) -> pd.Series` · `adx(high, low, close, period) -> float` · `macd(closes, fast_period, slow_period, signal_period) -> tuple[3×Series]` · `bollinger_bands(closes, window, num_std) -> tuple[3×Series]` · `obv(close, volume) -> pd.Series` · `classify_volume_trend(obv_current, obv_ma, band_pct) -> str`

**نطاق النقل (حرفي للرياضيات):**
| الدالة الجديدة | المصدر | الحالة |
|---|---|---|
| `ema` | btc_proxy.py:26-34 | حرفية (تغليف Series فقط) |
| `adx` (تعريفات DM/TR + quirk تجاوز TR=0) | btc_proxy.py:48-90 | حرفية؛ البذرة كلاسيكية (انحراف موثق §3) |
| `classify_volume_trend` | indicators.py:350-359 | حرفية؛ حد ±5% صار وسيطاً إلزامياً `band_pct` (R5) |
| `atr`, `rsi` | تعريف Wilder القياسي (القديم كان نداء pandas-ta بلا جسم مكتوب) | صيغة موثقة + تكافؤ pandas-ta |
| `macd`, `bollinger_bands`, `obv` | التعريفات القياسية المطابقة لنداءات pandas-ta الافتراضية | صيغة موثقة + تكافؤ pandas-ta |

**مستبعد بحدود ملكية الجلسات (قائمة «لاحقاً» §6):** VWAP (P0-10) · regime (P0-3) · MTF alignment (P0-3/P0-11) · patterns/fibonacci (P0-3) · طبقة تغليف pandas-ta القديمة `_as_series/_find_column/_INDICATOR_COLUMN_PREFIXES/_get_bollinger_value/_to_decimal` (لا مستهلك لها في المسار الجديد — نقلها كود ميت يخالف 4.3-6) · `calculate_indicators`/`IndicatorResult` (تُستبدل بتركيب الدوال الجديدة في P0-3+).

**اختبارات القبول والنتائج المتوقعة:**
1. `pytest core/strategy/ -v` → أخضر كامل (~35 اختباراً): لكل مؤشر ≥ 2 (طبيعي بقيم محسوبة يدوياً + حدّي)، حتمية (C6)، بنيوي صفر I/O، تكافؤ pandas-ta بالنداء المباشر.
2. `grep -rEn "requests|httpx|supabase|open\(|datetime.now" core/strategy/` → صفر نتائج (والتوكنات في الاختبار تُبنى بالدمج كي لا يصطاد ملف الاختبار نفسه).
3. `ruff check . && ruff format --check .` → صفر أخطاء.
4. `python -m pyright core/` → صفر أخطاء (MEM-004).
5. `pytest` repo-wide → 676+N أخضر، صفر skip/xfail جديد.
6. `git status` → الملفات الجديدة فقط؛ `git diff` فارغ للمتتبع (إثبات عدم لمس القديم).

**المخاطر ونقاط التراجع:**
- خطأ حساب يدوي في القيم المتوقعة → التحقق المزدوج (ورقة حساب يدوية ملصوقة + فحص آلي مستقل) قبل كتابة التأكيدات؛ أي تعارض يُحسم بالحساب اليدوي.
- فروق float بين تنفيذين مكافئين رياضياً → اختبارات التكافؤ بـ `pytest.approx` (rel=1e-9)؛ الحالات اليدوية قيم دقيقة القسمة.
- التراجع: 3 commits مستقلة قابلة لـ `git revert`؛ لا ملفات متتبعة تُعدل في commits الكود؛ pyproject لا يُلمس.

## 3. مراجعة ما قبل التنفيذ

| معيار النجاح (من مواصفة الجلسة) | النشاط المقابل في الخطة |
|---|---|
| `pytest core/strategy/` أخضر؛ كل مؤشر ≥ 2 اختبار (طبيعي + حدّي) | بند اختبارات 1 أعلاه — أصناف Normal/Edge لكل دالة |
| اختبار البنية (صفر I/O) أخضر وملصوق | اختبار بنيوي داخل test_indicators.py + grep خام ملصوق |
| لا تعديل على الوكيل القديم | نسخ-تنقية فقط + إثبات git status/diff عند الإغلاق |

- فحص النطاق: كل ملف في §2 أعلاه من مخرجات الجلسة أو ملفات منظومة الإغلاق الإلزامية (§0.3) — لا تجاوز.
- المهارات: SK-01 (Python 3.13 ✓)، SK-03 (pytest ✓ 676 مجمعة)، SK-11 (pandas 3.0.5 ✓ — pyarrow غير مطلوب) — مثبتة أعلاه بأوامر فعلية.
- **النتيجة: جاهز للتنفيذ.**

---

## 4. سجل التنفيذ (يُملأ أولاً بأول مع الأدلة)

### 4.0 التحققات الافتتاحية
- `git log --oneline -5` / `git status --porcelain` / `git branch --show-current` → exit 0 — `core-v2` @ `0fef37f`، لا وكيل موازٍ (MEM-008 ✓).
- `pytest --collect-only -q` → `676/720 tests collected (44 deselected)` — مطابق المرجع (MEM-003 ✓).
- probe pandas_ta: استيراد OK (1.5-7s)؛ `pandas_ta.rsi(..., length=14)` → 70.4641 ✓؛ `pandas_ta.atr(..., length=3)` → [nan,nan,nan,1.2,1.2667] ✓؛ accessor `.ta` مكسور على pandas 3.0.5 (AttributeError) — موثق أعلاه.
- قفل الجلسة: INDEX.md صطر P0-2 → `🔄 جارية (قفل جلسة)`.

### 4.1 commit 1 — الوحدة النقية
- **a4a9640** `[P0-2] Add pure indicators module (EMA/ATR/ADX/RSI/MACD/Bollinger/OBV) with verbatim legacy math` — 368 سطراً، `core/strategy/indicators.py` فقط.
- بوابة الالتزام: `ruff check core/strategy/` ✓ · `ruff format --check` ✓ · `python -m pyright core/strategy/` → **0 errors, 0 warnings** (كلاهما exit 0 — الأدلة في artifacts §2).
- إصلاحات فحص قبل الالتزام (موصوفة لا صامتة): `Sequence` من `collections.abc` (UP035)؛ `zip(..., strict=True)` (B905 — فشل صاخب عند أي عدم تطابق)؛ استبدال `×` بـ `x` (RUF002)؛ إعادة تسمية المتغير الغامض `l` (E741)؛ تغليف `pd.Series(...)` لأن pandas-stubs تعبّر عن نواتج العمليات الثنائية كاتحاد (pyright).

### 4.2 أوراق الحساب اليدوي (التحقق المزدوج قبل كتابة التأكيدات)
- الورقة الكاملة بالكسور الدقيقة: **`docs/agent-artifacts/P0-2/hand-computation-worksheets.md`** (sha256 في manifest).
- **مراجعة صدق**: أول تمريرة للأوراق احتوت 3 أخطاء حسابية مني (TR استخدمت `c[i−2]` بدل `c[i−1]`؛ أضفت lows[2]/lows[3]؛ حسبت signal بتنعيم Wilder بدل EMA). كشفتها مقارنة الحساب اليدوي بتشغيل الوحدة، وحُسمت كلها بالكسور الدقيقة — **بعد التصحيح تطابقت مخرجات الوحدة مع الحساب اليدوي بتّاً في كل المؤشرات** (EMA/RSI/ATR/ADX/MACD/BB/OBV/classify). ADX اليدوي النهائي: dx=[60, 300/13, 1500/79, 300/185] → **23.221488**.
- خلاصة التحقق المتقاطع مع pandas_ta (n=300، seed=42): rsi فرق 1.4e-14 · atr 0.0 · adx 6.6e-9 · bbands-mid 1e-13 · **إشارات histogram متطابقة 300/300** (الفرق الرقمي يتبلد إلى 0.0 عند idx≥150 — اصطلاح بذرة EMA) · obv إزاحة ثابتة = −volume[0] (TA-Lib vs pandas_ta). التفاصيل: artifacts §6.

### 4.3 commit 2 — الاختبارات
- **60f7965** `[P0-2] Add indicator tests: hand-computed cases, edge cases, zero-I/O structural guard (43 tests)` — `core/strategy/tests/test_indicators.py` فقط (349 سطراً).
- `pytest core/strategy/ -v` → **43 passed, 1 warning** (تحذير Pandas4Warning من داخل مكتبة pandas_ta — ليس skip).
- دورة إصلاح داخلية موثقة (3 محاولات/دقة): 3 اختبارات فشلت في أول تشغيل وكانت **أخطاء الاختبار نفسه لا الوحدة** (قائمة متوقعة بطول خاطئ؛ حدسي خاطئ عن «الحركة الاتجاهية الصفرية» — القناة الصاعدة المنتظمة اتجاه كامل ADX=100 والصفر يحتاج نطاقاً ثابتاً؛ الفحص البنيوي مسح `core/` بدل `core/strategy/`) — أصلحت الاختبارات وأعدت التشغيل: أخضر. الوحدة لم تتغير.
- `pytest` repo-wide → **719 passed, 44 deselected** (58.26s) — 676+43، صفر انحدار، صفر skip/xfail جديد (MEM-017: العدّاد صعد بعدد الاختبارات ✓).
- معيار البنية: `grep -rEn "requests|httpx|supabase|open\(|datetime.now" core/strategy/ --include="*.py"` → صفر (exit 1) + `git grep` على المتتبع → صفر (الأدلة: artifacts §4؛ `--include="*.py"` لاستبعاد `__pycache__` الثنائي — استبعاد موثق).

### 4.4 الإغلاق
- الإلزام: التزامات محلية كما في الجلسات السابقة (E-A الدفع معلق من PRE؛ 28+ commit محلياً) — لا push في هذه الجلسة (S3 غير مسمى هنا).
- الملفات الملموسة: `core/strategy/indicators.py` (جديد) · `core/strategy/tests/test_indicators.py` (جديد) · `docs/agent-reports/SESSION-P0-2-*` · `docs/agent-artifacts/P0-2/{evidence-summary.md, hand-computation-worksheets.md, manifest.sha256}` · INDEX/progress/execution-log/AGENT-MEMORY.
- الوكلاء القديمة: **صفر تعديلات** — `git diff --stat` أظهر INDEX.md فقط (قفل الجلسة).
- **حادثة داخلية موثقة (MEM-019)**: `git add -f` بمسار مجلد (لازم لقاعدة `docs/*`) استدستج معه `__pycache__/*.pyc` الثنائية إلى commit الإغلاق؛ عولجت بـ`git rm -r --cached` + commit إزالة مستقل (7e11a80) وتحقق `git ls-files | grep -c ".pyc$"` = **0**. الشجرة النهائية نظيفة (صفر تعديلات متتبعة).

## 5. نتائج معايير النجاح

- [x] **`pytest core/strategy/` أخضر؛ كل مؤشر منقول ≥ 2 اختبار (طبيعي + حدّي)** — الدليل: `43 passed, 1 warning in 15.12s`؛ التغطية: ema 4 (طبيعي يدوي + insufficient + period-0 + list≈Series) · rsi 5 (يدوي + monotonic=100 + flat=50 + insufficient + period سالب) · atr 3 (يدوي + insufficient + length) · adx 6 (يدوي 23.221488 + نطاق ثابت=0 + قناة صاعدة=100 + n<2p+1 + degenerate-flat + length) · macd 4 (يدوي + fast≥slow + period-0 + هوية hist) · bb 4 (يدوي + collapse ثابت + window-0 + num_std≤0) · obv 3 (يدوي + مسطح + length) · classify 6 (حدود ±5% بالضبط + band مخصص). الملف: `core/strategy/tests/test_indicators.py`.
- [x] **اختبار البنية (صفر I/O) أخضر وملصوق** — الدليل: `TestStructuralPurity.test_no_io_tokens_in_strategy_package` أخضر ضمن الـ43 + grep الخام صفر نتائج (artifacts §4).
- [x] **لا تعديل على الوكيل القديم** — الدليل: `git status` → INDEX.md فقط (قفل متعمد)؛ `git diff --stat` → سطر واحد INDEX؛ commits 1-2 تضيفان ملفين جديدين فقط.
- معايير إضافية (بوابة §4.1): ruff check/format ✓ · pyright core/strategy = 0/0/0 ✓ · repo-wide 719/0 ✓ · الحتمية (C6) اختبار مخصص أخضر ✓ · الحساب اليدوي ملصوق ✓.

## 6. الانحرافات وقائمة «لاحقاً»

**انحرافات موثقة (قرارات ضمن الجلسة):**
1. **ADX: بذرة كلاسيكية بدل نسخة btc_proxy المتضخمة** — اكتُشف أن `btc_proxy._adx` (:64-70، :96-97) يزرع التنعيم النهائي بمجموع خام فتضخم مخرجاته بمعامل period (14×) عن ADX الكلاسيكي، وناقضاً توثيق الدالة الذاتي («True ADX»). لا يُنقل العيب للنواة (سيلوّث عتبات params القادمة) — التعريفات DM/TR حرفية، البذرة كلاسيكية مطابقة pandas-ta، الانحراف موثق في §1 + اختبار تكافؤ. **معالجة btc_proxy نفسه = قرار مالك (لاحقاً-1).**
2. **رفض الإدخال غير الكافي بدل القيم الصامتة**: `adx` يرفع ValueError بدل 0.0 (btc_proxy :45-46) وبدل إرجاع DX خام (:92-93)، و`adx` degenerate (TR≡0) يرفع بدل 0.0 (:76-77, :98-99) — R2/4.3-4 (إسقاط try/except العريض المانع للخطأ). سلوك المخرجات للمدخلات الصالحة مطابق حرفياً.
3. **تغليف Series بمحاذاة 1:1** مع NaN قبل أول قيمة صالحة (بدل قوائم جزئية) — تغليفية، القيم نفسها.
4. **`classify_volume_trend`**: حد ±5% صار وسيطاً إلزامياً `band_pct` (R5 — لا عتبة في الكود)؛ السلوك الحرفي عند 5.0.
5. **MACD/OBV اختلافات اصطلاحية مع pandas_ta موثقة ومُختبرة** (بذرة EMA؛ إزاحة obv الثابتة) — لا تتغير الإشارات (300/300 histogram).

**قائمة «لاحقاً» (خارج نطاق هذه الجلسة):**
1. قرار مصير `btc_proxy._adx` المتضخمة + عتبة `BTC_PROXY_MIN_ADX=20` (قرار مالك؛ FIX-A2 المجال).
2. VWAP (`calculate_vwap`/`_session_vwap` indicators.py:192-265) → **P0-10** يبني `session_vwap` المرساة (FIX-A8) — عمداً لم يُنقل لتفادي تنفيذ مزدوج.
3. `detect_market_regime` (:91-174) → **P0-3** (regime.py بعتبات params؛ ملاحظة لـP0-3: الـ`atr_ratio >= 1.5` مضمن صراحة في القديم :133 — يقرأ من params).
4. `calculate_mtf_alignment` (:268-336) → **P0-3/P0-11** (يتطلب timeframes من params — FIX-A7).
5. طبقة تغليف pandas-ta القديمة (`_as_series` :177, `_INDICATOR_COLUMN_PREFIXES` :369, `_find_column` :382, `_get_bollinger_value` :398, `_to_decimal` :339) و`calculate_indicators`/:409 و`IndicatorResult`/:42 — لا مستهلك لها في المسار الجديد؛ يعاد النظر عند بناء طبقة استخراج DataFrame في P0-3/P1.
6. patterns/fibonacci/`rule_based_fallback`/`build_enhanced_technical_response`/`_calculate_mtf_alignment_score` → نطاق P0-3 (ملاحظة: `main.py:275-280,362` يضمّن ADX 25/15 حرفياً — يُعالج في جلستها).
7. STOCHRSI (كانت نداء pandas-ta) غير منقولة — لا مستهلك مسجل في المسار الجديد؛ تُضاف عند أول حاجة موثقة.

**تحذيرات بيئة (إشعار E-D):** pandas_ta 0.4.71b0 + pandas 3.0.5: accessor `.ta` مكسور (الكود القديم لا يعمل كما هو في هذه البيئة) + Pandas4Warning عند الاستيراد — يعمل النداء المباشر فقط. مثبِّت hook Mimosa أبلغ أن فحصه الكامل لم يكتمل (python_ast_unavailable) — ملاحظة أداة لا أدلة.

## 7. تحديثات المنظومة
- INDEX.md: P0-2 → ✅ مكتملة (بالأدلة أعلاه) · الذاكرة: **MEM-018** (وسم strategy + security: حدود ملكية الاستخلاص + تحذير pandas_ta/pandas-3) · execution-log: سطرا اليوم · progress.md: P0-2 مكتملة.
- artifacts: `docs/agent-artifacts/P0-2/` (evidence-summary + hand worksheets + manifest.sha256) — بلا أسرار.
