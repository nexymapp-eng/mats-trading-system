# تقرير الجلسة P0-3 — الأنماط وRegime ونواة القواعد + إصلاح فلتر اتجاه التأكيد

| الحقل | القيمة |
|-------|--------|
| التاريخ | 2026-09-11 |
| رقم الجلسة | 08 |
| المعرّف | P0-3 |
| المسار/اليوم | P0 · D2-ب |
| الحالة النهائية | ✅ مكتملة |
| commit(s) | (تُلصق عند الإغلاق) |

## 1. ملخص السياق (مرحلة التقصّي — كُتب قبل أي كود)

**أين يقع العمل فعلياً (ملف:سطر — كلها قرُوت هذه الجلسة):**

- أنماط الشموع: `agents/technical_analysis/patterns.py` (401 سطراً) — `detect_patterns` (:113-173) عبر `df.ta.cdl_pattern(name="all")` (وصول TA-Lib عبر pandas-ta)، `score_patterns` (:194-285) بقواميس التصنيف (:31-78)، `_normalise_pattern_name` (:180-191)، و`find_support_resistance` (:306-373) عبر `scipy.signal.argrelextrema` مع ثوابت `SR_*` (:298-303).
- Regime: `agents/technical_analysis/indicators.py:91-159` `detect_market_regime` — استخراج عرض Bollinger من أعمدة BB (اكتشاف أعمدة مرن :100-104)، نسبة ATR مع تفضيل `ATRr_` على `ATR_` (:119-132، مرجع CODE_REVIEW 7.6)، ثم التصنيف بالترتيب: `atr_ratio >= 1.5 → HIGH_VOLATILITY`؛ `adx >= 25 && bw > bw_avg → TRENDING`؛ `20 <= adx < 25 → WEAK_TREND`؛ `adx < 20 → RANGING`؛ وإلا `TRENDING` (اتجاه معتدل). ثوابته في `shared/risk_constants.py:157-176` (+ مضاعفات النقاط :158-159,168).
- فلتر التأكيد: `agents/orchestrator/entry_confirmation.py` — `needs_confirmation` (:23-159) بترتيب: صف مؤكد سابق (I/O supabase :57-91) ← تخطي MTF 3/3 (:94-100) ← تخطي score ≥ threshold+10 (:110-116) ← نمط من القائمة (:118-135) ← قرب S/R 0.3% (:137-151) ← دخول فوري. `save_pending_entry` (:162-219) يخزّن `direction` فعلاً (:200). `_candle_confirmed` (:259-306) يقارن **سعر spot لحظي** بـ`get_current_price` ضد سعر الدخول — هذا هو الخلل. الاستدعاء من `workflow.py:1456-1490`، وبوابة score قبله في `workflow.py:1358-1366` (`combined_score < effective_threshold → HOLD`).
- الثوابت القديمة: `PENDING_ENTRY_EXPIRY_MINUTES = 120` و`PATTERNS_REQUIRING_CONFIRMATION` في `shared/risk_constants.py:266-274`.
- الكود الميت: `_mtf_score_adjustment` في `agents/orchestrator/workflow.py:375-389` بتعليق DEAD CODE ذاتي — التحقق الحي (MEM-016): `grep -rn "mtf_score_adjustment" --include="*.py"` يُظهر **صفر مستدعين** للدالة (المراجع كلها للسمة `mtf_score_adjustment` في تقارير/اختبارات الوكيل التحليلي).
- الأساس الحي: `core/strategy/indicators.py` (P0-2، 8 دوال نقية) + `core/config/params.py` (محمّل pydantic بكتلة `strategy.regime` عتباتها: adx_trending 25 / adx_weak [20,25] / adx_ranging_max 20 / atr_spike 1.5، و`min_score` 65 و`confirmation_patterns: [engulfing, hammer, shooting_star]`).

**الفجوة:** `core/strategy/` يفتقد الأنماط وregime ونواة القواعد والتأكيد؛ والثغرتان (§17-1، §17-2) حيتان في الكود القديم وستُنقلان مع إصلاحهما.

**الافتراضات المثبتة هذه الجلسة:**
1. `pandas_ta.cdl_pattern(open, high, low, close, name="all")` بالنداء المباشر يعمل على pandas 3.0.5 ويعيد 61 عموداً (اختُبر حياً) — وصول `.ta` المكسور (MEM-018) غير مستخدم.
2. صف `pending_entries` يحمل عمود `direction` منذ الحفظ — الثغرتان في **القراءة/التحقق** لا في التخزين.
3. قائمة الأنماط المطلوبة للتأكيد في params.yaml (`engulfing/hammer/shooting_star` وفق §14.2) **تختلف** عن قائمة `risk_constants.py` القديمة (`engulfing/morning_star/evening_star/three_white_soldiers/three_black_crows`) — القرار: params تفوز (R5 + أولوية §0.1)؛ المسار الجديد يأخذ القائمة وسيطاً من params؛ القديمة تبقى كما هي حتى تفكيكها. يوثَّق كتعارض محسوم في الذاكرة.

## 2. الخطة المكتوبة (قبل التنفيذ)

### ملفات تُنشأ/تُعدَّل
| الملف | العملية |
|-------|---------|
| `core/strategy/patterns.py` | جديد — نقل نقيتنقية: النتائج + قواميس التصنيف + `score_patterns` + `_normalise_pattern_name` + `detect_patterns` (بالنداء المباشر) + `find_support_resistance`/`_deduplicate_levels` |
| `core/strategy/regime.py` | جديد — `RegimeThresholds` + `classify_regime` + مساعدات استخراج BB/ATRr من df |
| `core/strategy/rules_engine.py` | جديد — `decide` + `needs_confirmation` + `resolve_confirmed_pending` (إصلاح §17-1) + `is_candle_confirmed` (إصلاح §17-2) + `execution_index` (قاعدة §6.3) |
| `core/strategy/tests/test_patterns.py` | جديد |
| `core/strategy/tests/test_regime.py` | جديد |
| `core/strategy/tests/test_rules_engine.py` | جديد |
| `agents/orchestrator/workflow.py` | تعديل — حذف الكود الميت `_mtf_score_adjustment` (الأسطر 375-389) |
| `docs/agent-reports/…` و`docs/agent-artifacts/P0-3/…` و`INDEX.md`/`progress.md`/`execution-log.md`/`AGENT-MEMORY.md` | إغلاق الجلسة |

### انحرافات النقل الموثقة (كل انحراف له مرجع سطري وسبب)
1. وصول `.ta.cdl_pattern` → نداء مباشر `pandas_ta.cdl_pattern(o,h,l,c,name="all")` — سبب: MEM-018 (وصول .ta مكسور على pandas 3)؛ مكافئ لأن الوصول كان يفوض الدالة نفسها.
2. حذف نداءات `shared.logger` من الوحدات النقية — سبب: C1 (أسلوب P0-2 المعمول).
3. الثوابت (SR_MIN_DATA_POINTS=20، حدود order 3/5، dedup 0.5%، lookback 5، نافذة BB 20، نافذة ATR 14، span الموقع 2) → **وسائط إلزامية بلا افتراضات** (نمط P0-2: R5) — الاختبارات تمرر قيمها القديمة حرفياً.
4. إرجاع floats بدل `Decimal(str(round(x,8)))` في regime — سبب: أسلوب P0-2؛ التقريب للعرض في الطبقات العليا.
5. `regime_score_adjustment` (المضاعفات +5/−20/−4/−5) **لا يُنقل** — ملكية: حساب score في workflow (يُفكَّك لاحقاً)؛ rules_engine يستقبل score معدلاً بالفعل. جدول الملكية أدناه.

### جدول الملكية (قاعدة MEM-018 — من كتالوج §8)
| الرمز | الجلسة المالكة | قرار هذه الجلسة |
|-------|-----------------|------------------|
| مؤشرات EMA/ATR/ADX/RSI/MACD/BB/OBV | P0-2 ✅ | — |
| VWAP الجلسي | P0-10 | لا يُنقل |
| قوائم MTF/إطار التنفيذ | P0-11 (FIX-A7) | لا يُنقل — rules_engine يستقبل `mtf_aligned` جاهزة |
| مضاعفات score الخاصة بالـregime | تفكيك workflow (لاحقاً) | لا يُنقل — موثق أعلاه |
| تنسيق pending_entries (DB) | مسار pipeline (P0-14+) | لا يُنقل — القاعدة النقية فقط هنا |

### اختبارات القبول ونتائجها المتوقعة
1. `pytest core/strategy/` أخضر بالكامل (تراكمي مع 43 من P0-2؛ المتوقع +~45-55 اختباراً جديداً).
2. تأكيد BUY لا يفكّ انتظار SELL لنفس الرمز (§17-1) — أخضر.
3. تأكيد الشمعة على bar مغلقة فعلياً بحالتين (§17-2): (أ) إغلاق الشمعة التالية فوق سعر الدخول → مؤكد؛ (ب) الشمعة نفسها أو spot متجاوز لكن آخر إغلاق شمعة تحت سعر الدخول → انتظار (أبداً تأكيد من شمعة الإشارة ذاتها). — أخضر.
4. اختبار «لا look-ahead»: قرار الشمعة i محسوب من بيانات حتى i فقط، والتنفيذ في i+1، وعند نهاية البيانات لا تنفيذ — أخضر.
5. اختبارات حدية لـregime على القيم الفاصلة (20/25/1.5 بالضبط) — أخضر.
6. الحارس البنيوي (صفر I/O في core/strategy) يغطي الملفات الجديدة تلقائياً (يومسح الحزمة كلها) — أخضر.

### المخاطر ونقاط التراجع
- **خطر**: اختلاف توقيع pandas_ta المباشر عن الوصول → مُثبت مسبقاً بخطوة حية (61 عموداً). **خطر**: أخطاء نقل حسابية → كل حالة اختبار محسوبة يدوياً منفصلة. **خطر**: pyright على dataclasses → type hints كاملة. **خطر**: حذف الكود الميت يكسر استيراداً غامضاً → فحص grep قبل وبعد (صفر مستدعين مثبت). **خطر**: تغيير ضمني لعتبات الإشارة → كل العتبات وسائط إلزامية؛ قيم الاختبارات = قيم params/legacy الحرفية.
- **نقاط التراجع**: كل ملف جديد commit مستقل (`git revert <hash>` يعيده)؛ حذف الكود الميت commit منفصل؛ لا حذف لشيء من القديم سوى الكتلة الميتة المسموحة؛ القديم (`agents/…`) لا يُعدَّل سوى الكتلة الميتة.

## 3. مراجعة ما قبل التنفيذ
- تغطية معايير النجاح: بند 1 (pytest تراكمي) ← خطوات 1-3+5 · بند 2 (اختبارا الثغرتين) ← خطوتا 4-5 · بند 3 (لا look-ahead) ← خطوة 7 · بند 4 (صفر I/O) ← الحارس البنيوي الموجود. ✅ كل بند له نشاط.
- فحص النطاق: الملفات الست + workflow.py (حذف موثق مسمى في الخطوة 6) — لا شيء خارج «المخرجات». params.yaml لا يُعدَّل (عتبات regime موجودة أصلاً؛ القائمة `confirmation_patterns` تُقرأ منها كوسيط).
- المهارات: SK-01 (3.13.0) · SK-03 (pytest 9.0.3) · SK-11 (pandas 3.0.5) — نجحت أعلاه. pyright عبر `python -m pyright` (MEM-004).

**النتيجة: جاهز للتنفيذ.**

## 4. سجل التنفيذ

### 4.1 سلسلة الالتزامات (كلها على core-v2، بلا push — E-A قائم)
| commit | المحتوى |
|--------|---------|
| `c793150` | patterns.py + 26 اختباراً (تصنيف + scoring + S/R، كشف بالنداء المباشر) |
| `2ae1627` | regime.py + 28 اختباراً (عتبات params + مساعدات BB/ATRr) |
| `33c8336` | إصلاح pyright: تضييق نوع Series في atr_average_from_df |
| `78a6718` | rules_engine.py + 35 اختباراً (بوابة score، مطابقة (symbol, side)، تأكيد bar مغلقة، execution_index) |
| `1668481` | حذف `_mtf_score_adjustment` الميت (19 سطراً: الكتلة 375-390 + 3 استيرادات يتيمة 75-77) |

### 4.2 أدلة البوابة الآلية (artifacts كاملة في `docs/agent-artifacts/P0-3/`، manifest بـsha256)
| الفحص | النتيجة | الدليل |
|-------|---------|--------|
| `pytest core/strategy/` | **132 passed, 0 failed** (43 P0-2 + 26 + 28 + 35) | `pytest_core_strategy.txt` |
| `pytest` (repo-wide) | **808 passed, 0 failed** (أساس P0-2: 719 → +89 = 26+28+35 بالضبط) | `pytest_full_repo.txt` |
| `ruff check .` | All checks passed | `ruff_check_repo.txt` |
| `ruff format --check core/` | 20 files already formatted | `ruff_format_core.txt` |
| `pyright core/` | **0 errors** | `pyright_core.txt` |
| grep I/O في core/strategy | صفر مطابقات | `structural_greps.txt` |
| grep `_mtf_score_adjustment` | صفر (حُذف؛ كان صفر مستدعين قبل الحذف — فحص حي MEM-016) | `structural_greps.txt` |

ملاحظة pyright repo-wide: خطآن pre-existing في `agents/technical_analysis/indicators.py:126` (ملف legacy لم يُلمس هذه الجلسة — آخر commit عليه من PRE-3). ملفات هذه الجلسة: صفر أخطاء.

ملاحظة Mimosa (E-D إشعاري): البوابة قبل كل commit أعادت «فحص جزئي — python_ast_unavailable» ومضت بسياسة التوافق؛ لا `--no-verify` ولا التفاف (H7)، ولا ادعاء أمان كامل — إعادة المسح الكامل موصى بها (ملاحظة قائمة أصلاً من PRE-1-F1).

### 4.3 ورقة الحساب اليدوي لـscore_patterns (معايير الاختبار)
| الحالة | نقاط صاعدة | نازلة | المجموع | score |
|--------|-----------|-------|---------|-------|
| MORNINGSTAR+HAMMER | 15+8=23 | 0 | 23 | +1.0 |
| HAMMER+SHOOTINGSTAR | 8 | 8 | 16 | 0.0 |
| HAMMER+BEARENGULFING | 8 | 12 | 20 | (8−12)/20 = −0.2 |
| غير مصنّف (+100) | 5 | 0 | 5 | +1.0 |
| غير مصنّف (−100) | 0 | 5 | 5 | −1.0 |
| DOJI فقط | 0 | 0 | 0 | 0.0 |

### 4.4 ورقة حدود regime (عتبات params: 25 / [20,25) / 20 / 1.5)
| الشرط | الحد | النتيجة |
|-------|------|---------|
| atr_ratio == 1.5 بالضبط | `>=` شامل | HIGH_VOLATILITY |
| adx == 25 و bw == bw_avg | `>` صارم يفشل، و25 خارج [20,25) | TRENDING «moderate» |
| adx == 20 | `weak_low <=` شامل | WEAK_TREND (حتى مع توسع BW) |
| adx == 24.999 | داخل الشريط | WEAK_TREND |
| adx == 19.999 | `adx < 20` | RANGING |
| HV ضد TRENDING عند التزامن | ترتيب الفروع | HV يفوز |

### 4.5 اكتشاف حي لتثبيت اختبارات الأنماط (H2)
`pandas_ta.cdl_pattern(o,h,l,c,name="all")` بالنداء المباشر على pandas 3.0.5/0.4.71b0: الإطارات المضمنة في الاختبارات أطلقت فعلاً `CDL_ENGULFING=+100`، `CDL_HAMMER=+100`، `CDL_SHOOTINGSTAR=−100` (12 شمعة للاتجاه — TA-Lib يشترط >10 شمعة سابقة لأنماط المتوسطات). المحاولة الأولى بإطارات 6 شموع لم تُطلق شيئاً — السبب الجذري (متوسطات 10 شموع) موثق هنا وتعليقات الاختبار.

## 5. نتائج معايير النجاح
- [x] **`pytest core/strategy/` أخضر بالكامل (تراكمي مع P0-2)** — الدليل: 132/0 (`pytest_core_strategy.txt`؛ repo-wide 808/0).
- [x] **اختبارا فلتر الاتجاه والشمعة المغلقة أخضران وملصوقان** — الدليل: `TestAuditSideFilter` (9 اختبارات، أبرزها `test_sell_wait_survives_buy_confirmation_in_decide`: صف BUY مؤكد وحيد + إشارة SELL بنمط → WAIT لا ENTER) و`TestAuditClosedBar` (7 اختبارات، أبرزها `test_closed_bar_below_entry_keeps_buy_waiting` و`test_signal_candle_never_confirms_itself`) — 35/35 في `test_rules_engine.py`.
- [x] **اختبار «لا look-ahead» أخضر** — الدليل: `TestExecutionTiming.test_no_look_ahead_in_replay` بمسبار would-flip (متوسط الشرائح 100.2 < 100.5 → REJECT، المتوسط الكامل 101.16 ≥ 100.5 → ENTER؛ القرار على الشمعة 3 من شريحة [:4] فقط، والتنفيذ في 4 عبر `execution_index(3,5)==4`، وآخر شمعة → None).
- [x] **صفر I/O في `core/strategy/`** — الدليل: grep صفر مطابقات (`structural_greps.txt`) + حارس بنيوي آلي ضمن الـ132.

## 6. الانحرافات وقائمة «لاحقاً»
**انحرافات عن النقل الحرفي (كلها موثقة بمرجع سطري في docstrings الوحدات):**
1. وصول `.ta.cdl_pattern` → نداء مباشر (MEM-018) — مكافئ وظيفياً.
2. حذف نداءات `shared.logger` (C1) و`Decimal(str(round(x,8)))` → floats مقربة (أسلوب P0-2).
3. الثوابت القديمة (lookback 5، SR 20/3/5/0.005، نافذة BB 20، ATR 14) → وسائط إلزامية بلا قيم افتراضية (R5)؛ الاختبارات تمرر القيم القديمة حرفياً.
4. `regime_score_adjustment` (+5/−20/−4/−5) **لم يُنقل** — ملكية حساب score في workflow (يُفكَّك لاحقاً)؛ rules_engine يستقبل score معدلاً.
5. `no-op` الـ`replace("CDL_","CDL_")` في `_normalise_pattern_name` القديم لم يُستنسخ (identity).
6. سبب رفض بوابة score الجديد لا يجرّ ذيل «(penalties: …)» القديم — النص يعود لتركيب workflow.

**تعارض موثق وحُسم (H5 + أولوية §0.1):** قائمة `strategy.confirmation_patterns` في params.yaml (§14.2: engulfing/hammer/shooting_star) تختلف عن `PATTERNS_REQUIRING_CONFIRMATION` القديمة (risk_constants: engulfing/morning_star/evening_star/three_white_soldiers/three_black_crows). الحسم: params تفوز (R5)؛ المسار الجديد يأخذ القائمة وسيطاً. أُنشئ مدخل MEM-020.

**غرابة وراثية مكتشفة (لاحقاً-2، D2 — لم تُعالج خارج النطاق):** مطابقة الأنماط substring (سلوك قديم محفوظ حرفياً): قيم بشرطة سفلية مثل `shooting_star`/`morning_star` **لا تطابق أبداً** أسماء TA-Lib (`CDL_SHOOTINGSTAR`) — `engulfing` وحدها كانت تطابق فعلاً في القديم (`cdl_bearengulfing`). القرار: سلوك verbatim محفوظ؛ توحيد التسمية قرار P0-4/P1 بتجربة موثقة.

**قائمة «لاحقاً» المضافة:**
- لاحقاً-3: مواءمة `ruff format` repo-wide (100 ملف legacy تعد تنسيقها مسبقاً عن الجلسة) — جلسة إصلاح مرقمة قبل G0.
- لاحقاً-4: إعادة مسح Mimosa الكامل (البوابة تعمل بفحص جزئي — python_ast_unavailable).
- لاحقاً-5 (قائم): E-A الدفع (لا يمنع P0-4)؛ E-2 تدوير المفاتيح ما يزال بانتظار تأكيد المالك.

**حادثة داخلية موثقة (MEM-021):** أثناء الجلسة ولّد الوكيل مخرجات منحلفة مرتين (حلقات نصية مكررة + ملف اختبار شارد `test_ohlc_context.py` بمحتوى لا معنى له). العلاج: حذف الشارد، التحقق البنيوي من الملفات على القرص (`ast.parse`)، ثم المتابعة من آخر حالة خضراء. الدرس والقاعدة في الذاكرة.

## 7. تحديثات المنظومة
- INDEX.md: P0-3 → ✅ مكتملة (5 commits، 89 اختباراً جديداً، 808/0).
- progress.md وexecution-log.md: سطرا اليوم.
- AGENT-MEMORY.md: MEM-020 (strategy: تعارض قائمة التأكيد params/legacy + غرابة substring)، MEM-021 (git/انضباط: مخرجات منحلفة → تحقق قرصي وإعادة مزامنة).
- Artifacts: `docs/agent-artifacts/P0-3/` (6 أدلة + manifest sha256).
- القفل: `.active-session` أُزيل + سطر 🔄 تحول ✅.
