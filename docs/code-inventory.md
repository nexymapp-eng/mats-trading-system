# MATS — جرد الكود الموحد (code-inventory)

> **الوظيفة**: خريطة «معرّف FIX ← موقع فعلي ملف:سطر» — تُلغي ساعات البحث في P0/P1/P2 كلها (دليل البدء §3: أثمن يوم).
> **قاعدة الصدق (H1/H3)**: كل سطر هنا **قُرئ وتم التحقق منه في جلسة PRE-5 بتاريخ 2026-09-11** على `clean-main` (قاعدة الجلسة: `488e68c`، قبلها `78e0565`) — لا نسخ من التدقيق بلا تحقق. أي إصلاح لاحق يُحدّث صفّه هنا.
> المصادر الحاكمة للتعريفات: `docs/MATS-Go-Live-Master-Plan.md` §2.1 (جدول FIX-A1..C8) — التعريفات منسوخة نصياً منه (H3)، والمواقع من الكود الحي (H1).
> **قاعدة القراءة**: الوكيل الذي يبدأ جلسة P0/P1/P2 يقرأ صفوف معرفاتها هنا + صفوف «الأرقام السحرية» فقط — لا يحتاج إعادة العمليات الخمس.

---

## 1) عمليات البحث الخمس (دليل البدء §3 — منفذة حرفياً في PRE-5)

### S1 — الثوابت المتضاربة (وقود FIX-A3/A4 — جلسة P0-4)

| الثابت | التعريف (موقع القيمة) | مواقع الاستهلاك (القراءة) | القيمة الحالية |
|---|---|---|---|
| `MAX_CONCURRENT_POSITIONS` | `shared/risk_constants.py:82` | `agents/orchestrator/risk_manager.py:30,231,273,276,281` · guard: `shared/tests/test_risk_constants_baseline.py:52` · baseline: `shared/risk_constants_baseline.json:9` | **20** |
| `MAX_CRYPTO_CONCURRENT` / `MAX_STOCK_CONCURRENT` | — | `git grep` = **صفر نتائج** في الكود الحي (مفاركة التدقيق لم تعد قائمة — التوثيق المعاكس كان تاريخياً؛ يُثبت بصفر grep أعلاه) | غير موجودة أصلاً |
| `MAX_POSITION_SIZE_PCT` | `shared/risk_constants.py:78` | `agents/orchestrator/risk_manager.py:32,65,94,103,116` · `agents/risk_management/dynamic_sizer.py:21,157` | **0.02** |
| `MAX_TRADE_CAPITAL_PCT` | `shared/risk_constants.py:120` | `agents/risk_management/dynamic_sizer.py:23,158,192,212` · اختبار: `agents/risk_management/tests/test_unit.py:24,272` · guard: `shared/tests/test_risk_constants_baseline.py:53` | **0.04** |
| `MAX_TRADE_CAPITAL` (مطلق) | `shared/risk_constants.py:89` | `dynamic_sizer.py:192,212` | 4000.0 |

**حالة FIX-A3/A4 عند الجرد**: تناقض التقاطع قائم فعلاً (حجم حتى 2%/4% بينما السقفين تعارضان مفهومياً 0.02-vs-0.04) + سقف المراكز 20 مقابل هدف §4.3 = 4. الأصل الحاكم: `params.yaml` (P0-1) وحده.

### S2 — Fail-Open: TimeoutException → PROCEED (وقود FIX-A1 — جلسة P0-6)

| الموقع | السطور | السلوك الحالي |
|---|---|---|
| `agents/orchestrator/workflow.py` — فحص cooldown (الخطوة 0.5) | **:536-551** | `except httpx.TimeoutException` (536) → log warning → `return False, None` (549) = **متابعة دون تحقق cooldown** (FAIL-OPEN صريح بتعليق "FAIL-OPEN: cooldown check timed out") · وأيضاً `except (httpx.HTTPError, ValueError, KeyError, TypeError)` (543) → نفس الإجابة (543-551). المقارنة: فرع الوسيط غير المتاح (:528-533) fail-closed صحيح. |
| `agents/orchestrator/workflow.py` — تقييم المخاطر (الخطوة 6.5) | **:618** | `except httpx.TimeoutException` → **fail-closed صحيح** (REJECT بـ `rejection_reason`) — أُصلح بند N5 سابقاً؛ يبقى نموذجاً للإصلاح المطلوب في 0.5. |

**حالة FIX-A1**: **مغلق ✅** في P0-6 — الغلاف fail-closed في `core/pipeline/risk_gate.py` (`run_risk_check` `:171`: أي `TimeoutError`/`OSError`/استثناء غير مفهوم → REJECT مصنف + سجل + استمرار؛ `evaluate_cooldown` `:244`: فشل قراءة `trade_cooldowns` = cooldown قائم — عكس الإرث حرفياً)؛ timeout params (`pipeline.risk_check_timeout_ms: 2000`) · 15 اختباراً (timeout→REJECT أساس G0-6، إسقاط DB أساس G0-5، فشل cooldown→حجب) + حارس بنيوي دائم · الإرث لم يُلمس (الإصلاح في المسار الجديد حصراً).

### S3 — رفع threshold خارج وحدة المخاطر (وقود FIX-A2 — جلسة P0-7)

| الموقع | السطور | الوصف |
|---|---|---|
| `agents/orchestrator/btc_proxy.py` | **:18,232** (`BTC_PROXY_MIN_ADX` import/تعريف=20) · **:119,188-197** (بوابة التحيز: `adx >= BTC_PROXY_MIN_ADX`) | عتبة ADX تُطبَّق داخل وحدة proxy خارج وحدة risk — الاسم `threshold` حرفياً لا يظهر إلا في docstring (:41)؛ العتبة الفعلية بالثابت أعلاه |
| `agents/orchestrator/workflow.py` — منطق Overrides | **:54-55** (import الثابتين) · **:393-417** (`_can_override_strong_btc_bearish_filter`: `BTC_STRONG_BEARISH_OVERRIDE_MIN_TECHNICAL_CONFIDENCE=65` و`_MIN_BULLISH_TFS=2` من `risk_constants.py:222-223`) · **:1159-1163** (التطبيق مع `BTC_STRONG_BEARISH_HARD_REJECT=False` — `risk_constants.py:219`) · docstring :587 (SL/TP overrides من risk agent — مسار مشروعي يبقى) | قرار مخاطري (تجاوز فلتر BTC الهابط) مرفع لطبقة workflow بثوابت من خارج وحدة risk |

**حالة FIX-A2**: **مغلق ✅** في P0-7 — الآليات لم تُنقل إطلاقاً (لا نقل ولا توحيد داخل النواة): بوابة FIX-A2 الحرفية صفر مطابقة خارج `core/risk/` و`core/config/` (exit=1) · حارس بنيوي دائم `core/risk/tests/test_single_source_decisions.py` (2 اختبار) · كل عتبة تدخل المسار الجديد عبر `core.config.params` حصراً؛ الإرث (workflow.py:393-426,:1206-1242,:1281-1291,:1341-1355 حياً بMEM-022 + btc_proxy.py:193,199 + ثوابت risk_constants.py:218-225,230,234) لم يُلمس — مصيره مع تفكيك legacy.

### S4 — استدعاءات yfinance (وقود FIX-B1 — جلسات P1-1/P2)

14 ملفاً (grep كامل بتاريخ الجلسة):

| ملف | الدور | مصير مجاله |
|---|---|---|
| `agents/technical_analysis/data_fetcher.py` + `main.py` + اختباراته | **تغذية القرار** (بيانات الأسعار) | استبدال ببيانات الوسيط (FIX-B1) — الأهم |
| `shared/price_fetcher.py` + `shared/config.py` + `shared/models.py` | تغذية القرار (أسعار حية) | استبدال |
| `agents/news_sentiment/collectors/yahoo_finance.py` + `main.py` + اختباراته | تجميع أخبار فقط | نقل إلى advisor/ (P0-13) |
| `agents/shariah_compliance/classifier.py` + `criteria.py` + `financial_filters.py` + اختباراته | فحوص نسب مالية | يبقى مصدراً للتحليل غير الحاكم على القرار اللحظي (بوابة بشرية P0-12 تقرر) |
| `scripts/seed_db.py` | seed بيانات تاريخية | خارج مسار القرار |

### S5 — الأرقام السحرية المرشحة لـ params.yaml (قائمة جانبية)

| الرقم | الموقع | القيمة الحالية | الهدف في params.yaml (P0-4) |
|---|---|---|---|
| سقف المراكز | `risk_constants.py:82` | 20 | `position.max_concurrent: 4` |
| سقف الحجم النسبي | `risk_constants.py:78` + `:120` | 0.02 / 0.04 | `position.max_notional_pct_of_equity: 0.40` يقلّص فقط (FIX-A4) |
| حد الثقة | `risk_constants.py:52` | 48 | `strategy.min_score: 65` |
| MTF | `risk_constants.py:197` | ["4h","1h","15m"] | `strategy.execution_timeframes: [5m,15m,1h]` + context [1d] — **أُغلق P0-11**: القارئ الوحيد `core/strategy/timeframes.py` + validator انفصال المصفوفة + grep صفر إشارات للثابت في core/ (exit=1) |
| عتبة ADX لـ BTC | `risk_constants.py:232` | 20 | كتلة btc_proxy في params |
| عتبات override | `risk_constants.py:219-223` | False / 65 / 2 | داخل وحدة risk عبر params (FIX-A2) |
| MAX_TRADE_CAPITAL المطلق | `risk_constants.py:89` | 4000 | يُستبدل باشتقاق من reference_equity=1000 |
| `/4` في البرومبت | `agents/technical_analysis/analyzer.py:316-317` | عدد ثابت 4 + ذكر `1d` | **أُغلق P0-11**: العدد والصفوف يُشتقان من `execution_timeframes()` عبر القارئ الوحيد — 3 اختبارات اشتقاق + grep صفر «/4 bullish» (exit=1) |

---

## 2) خريطة كل معرفات FIX-A1..C8 (25 معرفاً)

> «الحالة» = عند تاريخ الجرد (قبل P0). الأعمدة: الموقع الحي (ملف:سطر) + خطة الإصلاح بسطر واحد + جلسة المالك.

| المعرف | التعريف (من الخطة §2.1) | الموقع الحي الموثق | الحالة عند الجرد | خطة الإصلاح بسطر | الجلسة |
|---|---|---|---|---|---|
| **FIX-A1** | إلغاء Fail-Open في فحوص المخاطر | `core/pipeline/risk_gate.py:171,244` (المسار الجديد) · الإرث `workflow.py:517-532` بالتصحيح الحي (MEM-022) لم يُلمس | **مغلق ✅** في P0-6 — غلاف fail-closed + اختبارات السيناريوهات الثلاثة | أي فشل فحص = REJECT مصنف + سجل + استمرار؛ cooldown فشل = حجب | P0-6 |
| **FIX-A2** | توحيد مصدر الحقيقة للمخاطر | الإرث `workflow.py:393-426,1206-1242` + `btc_proxy.py:193,199` + `risk_constants.py:218-225,230,234` (سطور حية 2026-09-12) · المسار الجديد: لا آلية تجاوز أصلاً | **مغلق ✅** في P0-7 — الآليات لم تُنقل؛ بوابة grep صفر خارج risk//config/ + حارس بنيوي دائم | القرار المخاطري من وحدة risk واحدة؛ أي تعديل عتبة = params.yaml + تجربة موثقة (R10) | P0-7 |
| **FIX-A3** | إصلاح تناقض حدود المراكز | `risk_constants.py:82` (=20) + مستهلكاته (S1) | **مغلق ✅** في P0-4 — بوابة واحدة `max_concurrent` من params حصراً: `core/risk/limits.py:107` (البناء من params) و`:146` (بوابة العدد)؛ الإرث لم يُلمس | ثابت واحد `max_concurrent: 4` من params | P0-4 |
| **FIX-A4** | إصلاح تناقض سقف المركز | `risk_constants.py:78,120,89` + `dynamic_sizer.py:157-212` | **مغلق ✅** في P0-4 — سقف يُقلّص فقط: `core/risk/limits.py:157` (`apply_notional_cap`: `min(notional, equity×cap)` — لا تكبير أبداً، مثبت باختبار property 600 حالة في P0-5) | سقف اسمي واحد يقلّص فقط | P0-4 |
| **FIX-A5** | إلغاء كشف DB (لا anon) | قبل: `supabase/migrations/20260629000002_add_anon_select_rls_policies.sql` (+ ذكر anon في :20260427000000, :20260501000001) · بعد (سطور حية 2026-09-12): `db/migrations/20260912120000_core_init.sql` (صفر توكنات — grep exit=1 + حارس بنيوي `core/data/tests/test_core_init_migration.py` 11 اختباراً) + `docker-compose.core.yml` (postgres بلا ports) + `docs/security-model.md` + قسم core-v2 في `.env.example` | **مغلق ✅** في P0-8 — المكدس الجديد بلا سطح anon بنيوياً: DB شبكة داخلية فقط (connect_ex=10061 والحاوية healthy) والداشبورد عبر API مصادق `API_KEY_INTERNAL` (P0-14) | لا anon إطلاقاً؛ Dashboard عبر API مصادق | P0-8 |
| **FIX-A6** | استعادة القفل التفاؤلي | قبل: `supabase/migrations/20260421000001_add_version_and_close_reason_columns.sql:5,8` (أعمدة version بلا بوابة WHERE version) · بعد (سطور حية 2026-09-12): `db/migrations/20260912130000_optimistic_lock_version.sql` (version INTEGER NOT NULL DEFAULT 0 على الجدولين المتغيرين — idempotent مُطبق حياً مرتين) + `core/data/optimistic_lock.py` (بوابة وحيدة `optimistic_update`: `WHERE pk AND version` + `RETURNING` + `OptimisticLockConflict` مصنَّف؛ إعادة محاولة معاد الحساب فقط — منع LWW بالبناء) + `core/data/tests/test_optimistic_lock.py` (25 اختباراً منها سيناريو الكاتبين + بوابات بنيوية) | **مغلق ✅** في P0-9 — تعارض حي على Postgres: كاتب يفوز (UPDATE 1, v0→v1) وكاتب عتيق يخسر بأمان (UPDATE 0 — لا تحديث مفقود) ثم إعادة محاولة مقصودة بإصدار طازج (UPDATE 1, v1→v2) · grep صفر تحديثات على الجداول المشمولة خارج core/data/ (exit=1) | اختبار تعارض تحديثين متزامنين | P0-9 |
| **FIX-A7** | توحيد المصفوفة الزمنية | قبل: `risk_constants.py:197` (ثابت إرثي لم يُلمس) + `analyzer.py:318-322` (برومبت «/4» + صفوف مصمتة) · بعد (2026-09-12): `core/strategy/timeframes.py` (القارئ الوحيد `execution_timeframes()`/`context_timeframes()` من params) + validator انفصال المصفوفة في `core/config/params.py::Strategy` (المصفوفة المتداخلة غير قابلة للتمثيل عند التحميل) + برومبت analyzer مشتق بالكامل من params (1d سقط سياقاً و4h سقط خارج المصفوفة) | **مغلق ✅** في P0-11 — grep صفر قوائم أطر مصمتة في core/ الإنتاجي (exit=1) + grep صفر إشارات الثابت الإرثي في core/ + 3 اختبارات اشتقاق برومبت + 5 قارئ + 2 مصفوفة · الفجوة الموثقة: numerator البرومبت ما زال من مسح الإرث حتى تفكيكه (E-D) | params يعرّف الإطارين وكود واحد يقرؤهما | P0-11 |
| **FIX-A8** | VWAP جلسي مرسى | قبل: `agents/technical_analysis/indicators.py:212-215` (`cumsum` على نافذة الجلب — لم يُلمس، إزالته مع تفكيك الوكلاء) · بعد (2026-09-12): `core/strategy/vwap.py::session_vwap(bars, session_open_ts)` — تراكم من أول شمعة ≥ افتتاح الجلسة حصراً؛ رفض قبل الافتتاح/حجم صفري = **None مصنَّف**؛ تشوه المدخلات = ValueError (fail-closed) | **مغلق ✅** في P0-10 — الاختبار الحاكم الحرفي: VWAP عند 10:30 ET على جلسة synthetic دقيقة-بدقيقة = 114.75 بتّاً مطابق الحساب اليدوي + إعادة ترسيخ يوم ثانٍ مستقلة + grep صفر legacy في core/ (exit=1) + حارس بنيوي دائم | اختبار 10:30 ET | P0-10 |
| **FIX-A9** | حذف كاش AI من مسار القرار | **مغلق (تحديث الصف في P0-16-F2 — بند debt-ledger 156: الصف كان عتيقاً عن واقع P0-13)**: النقل تم — `core/advisor/` طبقة تقارير (sentiment_report + advisory بسجل §14.3-6) + حارس AST لـR7 في `core/pipeline/tests/test_ai_isolation.py` (19 اختباراً على كل ملفات core/strategy + core/pipeline) + حاكم سلوكي «نفس DecisionInputs → نفس EngineDecision بدورة تقارير كاملة أو بلاها» — وصفر AI في مسار القرار بنيوياً؛ كاش الإشارات الانتقائي **لم يُنقل عمداً** (انحياز «لا يُخزَّن إذا confidence ≤ 50» هو جوهر FIX-A9) ويظل legacy-only في `agents/` حتى تفكيك الوكلاء الإرثيين | **مغلق** | — (تفريغ الكاش الإرثي من agents/ يعود لتفكيك الوكلاء — لاحقاً) | P0-13 · تحديث الصف P0-16-F2 |
| **FIX-A10** | مصدر واحد للوثائق | تم أرشفة الخطط الأربع في PRE-4 (`docs/archive/old-plans/` + الجذر نظيف) | **مغلق جزئياً** ✅ (يبقى تفعيل params.yaml كمرجع في P0-1) | — | P0-1 (إغلاق كامل) |
| **FIX-B1** | استبدال yfinance | S4 أعلاه — 14 ملفاً | **مفتوح** | بيانات Alpaca Data API في مسار القرار | P1-1/P2 |
| **FIX-B2** | محاكاة رسوم وانزلاق | `git grep slippage` في execution/orchestrator = **صفر**؛ تعبئة عند سعر الإشارة | **مفتوح** | costs.py + fills.py بـ estimated_slippage_bps وfees | P1-2 |
| **FIX-B3** | أوامر Limit لا Market | `agents/broker_execution/order_store.py` — `git grep -c market` = 1 فقط (docstring)؛ مسار IBKR القديم يُهجر (ADR-001) | **مفتوح** (بنيوياً على Alpaca الجديد) | Marketable Limit للدخول + stop-market للخروج | P2-2/P2-3 |
| **FIX-B4** | هوية أمر حتمية | `agents/broker_execution/execution_adapter.py:56-64` — **uuid4 عشوائي** (لا sha(symbol,signal_id,attempt)) | **مفتوح** | اشتقاق حتمي + اختبار استدعاء مزدوج=أمر واحد | P2-2 |
| **FIX-B5** | مُطابِق الحالة Reconciler | لا reconciler (الفكرة في workflow؛ حلقة الوسيط قديمة) · lifecycle table: `supabase/migrations/20260831000001_r1_broker_order_lifecycle.sql` | **مفتوح** | حلقة 1m: مقارنة وسيط↔DB + تجميد عند انحراف | P2-7 |
| **FIX-B6** | WebSocket للتعبئات | استطلاع لا streaming (`git grep sleep(60)|poll` في broker_execution = صفر — الاستطلاع في طبقة gateway القديمة) | **مفتوح** | trade_updates + استطلاع احتياطي 30s | P2-5 |
| **FIX-B7** | تقويم تداول حقيقي | قبل: لا pandas_market_calendars إطلاقاً · بعد (2026-09-12): `core/data/calendar.py` فوق `pandas_market_calendars` 5.4.0 (XNYS من `market.calendar` في params): `is_session_day`/`session_open`/`session_close`/`is_half_day` (قفل قبل `market.session.close`)/`next_session` — صفر حساب عطل يدوي، C6 (التاريخ وسطاً صريحاً) | **مغلق ✅** في P0-11 — الاختبار الحاكم الحرفي: Thanksgiving 2026-11-26 مغلقة + 2026-11-27 نصف يوم 13:00 ET + زوج صيف/شتاء (13:30 مقابل 14:30 UTC وكلاهما 09:30 ET) — 8/8 أخضر · الاعتمادية مثبتة في pyproject | اختبار: Thanksgiving نصف اليوم يعامل صحيحاً | P0-11 |
| **FIX-C1** | بوابة G1-v2 الآلية | لا مولّد تقرير (يُبنى) | **مفتوح** | تقرير آلي بكامل شروط §6.5 الـ14 | P1-10 |
| **FIX-C2** | محرك الحجم من ميزانية المخاطرة | ~~Sizing من السقوف (`dynamic_sizer.py:157-212`)~~ — لم يُنقل | **مغلق** ✅ (P0-5: `core/risk/sizing.py` سلسلة §4.4 حرفياً — إعادة ارتكاز أسوأ حالة + سقف يُقلّص فقط + floor لشبكة Alpaca + خاصية 600 مبذورة وأقصى تجاوز للميزانية سالب؛ params v0.3.0؛ صفر استيرادات المُقاس القديم — تقرير P0-5 §5) | — | P0-5 |
| **FIX-C3** | EOD Flatten + trading_halt | **مغلق في P0-15 (2026-09-13):** آلة الحالات `core/monitors/eod_flatten.py` (السلسلة الحرفية §7.6 + تصعيد 16:05 ET + ثلاثية المطابقة) · الكاتب الوحيد `core/monitors/system_state.py` (فوق بوابة P0-9؛ تجميد v0-first) · قارئ حي `core/monitors/state_readers.py` · بوابة الإقلاع `core/main_test_support.py::verify_boot_halt` + التركيب `core/main.py` · رفض الدخول أثناء الهالت في `core/pipeline/stages.py` · مهمة المجدول `core/scheduler/jobs.py::_eod_flatten_job` · ثوابت params v0.7.0 `monitors.eod_flatten` · المحاكاة `core/execution/sim_gateway.py` — الاختبار الحاكم: تمرين G0-7 الآلي `core/monitors/tests/test_eod_flatten.py` (هالت يصمد عبر restart كامل للآلة) | **مغلق** | آلة حالات + `system_state.trading_halt` يصمد عبر restart | P0-15 ✅ |
| **FIX-C4** | mats-watchdog الخارجي | لا watchdog (يُبنى على VPS) | **مفتوح** | systemd خارج compose + mats-halt/freeze | P3-5 |
| **FIX-C5** | حماية قاعدة البيانات | لا نسخ احتياطي/PITR في المستودع | **مفتوح** | WAL-G + نسخ ليلي مشفر + drill شهري | P3-3 |
| **FIX-C6** | Decision Parity Log | `git grep decision_parity` (py+migrations) = **صفر نتائج** | **مفتوح** | جدول 12 حقلاً + deterministic replay | P4-1/P4-2 |
| **FIX-C7** | GO_LIVE_CHECKLIST الآلي | `ls supabase/migrations \| grep go_live` = صفر؛ بطاقة §13 بلا جدول | **مفتوح** | جدول `go_live_checklist` + فحص إقلاع | ADP-1 |
| **FIX-C8** | انضباط التجارب | `ls supabase/migrations \| grep experiment` = صفر — لا جدول تجارب | **مفتوح** | `experiments_log` بفرضية مسبقة إلزامية | P1-5 |

---

## 3) جرد حالة الجلسة نفسها (بصمة ما فعلته PRE-5)

| البند | النتيجة |
|---|---|
| حذف §13 (منتجات/مؤقتات/exe/node_modules/جذر package*) | 15 عنصراً غير متتبع — حذف قرصي (بلا أثر git أصلاً) |
| حذف scripts/qa_* | 8 ملفات (4 متتبعة تصريحاً بالـgitignore لا بالفهرسة + 4 مخرجات) |
| حذف كود الفرونت الميت §5-ب | 14 ملفاً متتبعة (`4d05185`, −842 سطراً) — صفر مستوردين بإثبات grep |
| صادرات helpers.ts الميتة | 7 محذوفة (`ec6b47d`, −55) — **heatRingSVG استُثنيت (حيّة)** — انحراف عن التدقيق موثق |
| «New folder/» | لم تكن فارغة: 6 ملفات مؤرشفة sha256 6/6 إلى `docs/archive/old-plans/` (`488e68c`) ثم حذف المجلد |
| ملفا الأسرار E-2 | غير موجودين أصلاً على القرص (حذف المالك بعد S0) — **تدوير المفاتيح لم يُؤكد بعد** |

> **قاعدة تحديث**: بعد كل جلسة تُصلح معرفاً، حدّث صفّه هنا (الحالة + موقع الإصلاح الجديد) في نفس التقرير — هذا الملف هو الخريطة الحية الوحيدة.
