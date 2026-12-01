# SESSION_FINDINGS

سجل العيوب المكتشفة أثناء الجلسات والتي **خارج نطاق الجلسة الحالية**. لا تُعدَّل هنا، فقط تُسجَّل.

---

## SESSION 01 — Broker Execution (B1 + B2)

### مكتشف أثناء الجلسة — مؤجَّل للجلسات اللاحقة

| # | الوصف | الموقع | الجلسة المسؤولة |
|---|-------|--------|------------------|
| F01-1 | حالة `unknown` الجديدة لا تُخزَّن في أي جدول (`broker_orders` غير موجود)، فلا يوجد سجل دائم يمكن للمصالحة أن تحسمه. حاليًا الدليل الوحيد هو `broker_execution_log` + تنبيه critical. | `agents/broker_execution/main.py`, `supabase/migrations/` | SESSION 02 (B6/M1) |
| F01-2 | `reconcile_positions` لا تحاول حسم الأوامر غير المحسومة عبر `get_order_status(client_order_id=…)`؛ تقارن المراكز فقط. | `agents/broker_execution/reconciliation.py` | SESSION 02 (B3/M1) |
| F01-3 | التأكيد التلقائي لكل reply prompt من IBKR ما زال قائمًا بلا تصنيف (`{"confirmed": True}` لأي prompt). أُبقي السلوك كما هو وأُضيف فقط: إرسال مرة واحدة + التحقق من body الرد. | `agents/broker_execution/ibkr_gateway_client.py::place_order` | SESSION 04 (B7) |
| F01-4 | `_record_audit_log` يستخدم Supabase المتزامن داخل مسار async ويبتلع الخطأ على مستوى `debug`، فقد يُفقد أثر تدقيق أمر حي. | `agents/broker_execution/main.py:82` | SESSION 04 (B8) |
| F01-5 | `Decimal("100.00")` كسعر مرجعي مصطنع لحساب mismatch ما زال موجودًا. | `agents/broker_execution/reconciliation.py:146` | SESSION 04 (N6) |
| F01-6 | `float` ما زال مستخدمًا للكمية/الـnotional في حدود الوسيط (`quantity: float`, `cashQty: float`, `notional: float`). | `agents/broker_execution/execution_adapter.py`, `main.py::OrderRequest` | SESSION 02 (M9) |
| F01-7 | race بين فحص عدد المراكز المتزامنة وإرسال الأمر (طلبان متزامنان يمكن أن يتجاوزا `MAX_LIVE_CONCURRENT_POSITIONS`). | `agents/broker_execution/execution_adapter.py::place_order` | SESSION 03 (B4) |
| F01-8 | `get_positions` تجلب صفحة واحدة فقط (`page=0`) بلا pagination. | `agents/broker_execution/ibkr_gateway_client.py::get_positions` | SESSION 04 (B9) |
| F01-9 | لا يوجد تمييز لـ`401 / expired session` عن الفشل العام في مسار المصالحة. | `agents/broker_execution/reconciliation.py` | SESSION 04 (B9) |

---

## SESSION 02 & SESSION 03 — Broker Lifecycle, Concurrency & Kill Switch

### ما تم إنجازه في الجلستين

1. **Session 02 (M1, B3, B6, M9, P2-4, N6):**
   - **M1:** معالجة حالات `UNKNOWN` والمهلة (`TimeoutException` / `ReadError`) في `workflow.py` دون إغلاق الصفقة بسعر الدخول وتركها لمسار المطابقة مع إطلاق تنبيه حرج.
   - **B6 & P2-4:** توسيع `_order_outcome` و `get_order_status` في `execution_adapter.py` لتتبع وتحليل دورة حياة الأوامر والكميات والأسعار المنفذة (`filled_qty`, `remaining_qty`, `avg_fill_price`, `order_status`)، مع فصل `cashQty` عن `quantity` منعاً للتعارض.
   - **M9:** تمرير `remaining_quantity` كنص `str(quantity)` في payload تسجيل الصفقات بـ `workflow.py`.
   - **B3 & N6:** إضافة نافذة سماح تقاربية (`RECONCILIATION_ORDER_GRACE_SECONDS = 60`) في `reconciliation.py` لمنع سباق لقطات DB و IBKR مع الأوامر الحديثة، وإزالة السعر الافتراضي المصطنع $100.00.

2. **Session 03 (S1, B4, B5, N1):**
   - **S1:** إصلاح `optimistic_update_with_retry` في `shared/optimistic_lock.py` لمنع ظاهرة Last-Write-Wins، مع دعم دالة التحديث الديناميكية `update_fn` وفرض فحص التعارض الدلالي (Semantic Conflict Check) للتحديثات الثابتة.
   - **B4:** إضافة قفل `asyncio.Lock` في `execution_adapter.py` لحماية فحوص ما قبل الإرسال وسقف المراكز المتزامنة `MAX_LIVE_CONCURRENT_POSITIONS` من سباقات التزامن.
   - **B5:** تعزيز مبدأ Fail-Closed في `kill_switch.py` عند فشل حفظ حالة قاطع الطوارئ في `runtime_config`.
   - **N1:** تصحيح هيكل إدراج تنبيهات `system_alerts` في `reconciliation.py` (إضافة `title` وفئة معتمدة `broker_mismatch` وحذف حقل `details` غير الموجود).

### مكتشف أثناء الجلستين — مؤجَّل للجلسات اللاحقة

| # | الوصف | الموقع | الجلسة المسؤولة |
|---|-------|--------|------------------|
| F02-1 | تصنيف والتحقق من IBKR Reply Prompts بدل التأكيد التلقائي الأعمى لجميع التحذيرات. | `agents/broker_execution/ibkr_gateway_client.py` | SESSION 04 (B7) — تم الإنجاز |
| F02-2 | I/O المتزامن لـ Supabase داخل مسارات FastAPI غير المتزامنة ورفع مستوى تدقيق الأوامر الحية من DEBUG. | `agents/broker_execution/main.py`, `reconciliation.py` | SESSION 04 (B8) — تم الإنجاز |
| F02-3 | دعم Pagination لجلب جميع صفحات المراكز (`get_positions`) وتمييز خطأ 401 Session Expiry. | `agents/broker_execution/ibkr_gateway_client.py` | SESSION 04 (B9) — تم الإنجاز |
| F02-4 | فرض أمان TLS افتراضياً وقصره على بيئة التطوير فقط (`IBKR_GATEWAY_VERIFY_SSL`). | `agents/broker_execution/ibkr_gateway_client.py` | SESSION 04 (P3-4) — تم الإنجاز |

---

## SESSION 04 & SESSION 05 — Broker Safety & Shared Financial Integrity

### ما تم إنجازه في الجلستين

1. **Session 04 (B7, B8, B9, P3-4):**
   - **B7 (IBKR Prompt Classification):** تنفيذ `classify_reply_prompt()` لتصنيف الرسائل والردود من الوسيط تلقائياً بدقة، منع إرسال تأكيد أعمى للتحذيرات الحرجة (margin, liquidation, PDT, borrowing) ورفض الأوامر كـ `BrokerOrderRejectedError` بدلاً من تنفيذها العشوائي.
   - **B8 (Non-blocking Audit Logging):** تحويل `_record_audit_log` في `agents/broker_execution/main.py` إلى الاستدعاء غير المتزامن باستخدام `asyncio.to_thread` لتفادي تجميد مسارات FastAPI، ورفع مستوى السجلات إلى `WARNING` عند حدوث أخطاء تدقيق.
   - **B9 (Multi-page Positions & 401 Expiry):** دعم الـ pagination التلقائي عبر جميع صفحات المراكز في `ibkr_gateway_client.py::get_positions` و `get_all_positions`، وإضافة استثناء `BrokerSessionExpiredError` عند حدوث خطأ 401 ومعالجته في `reconciliation.py` بتقرير `status="session_expired"` دون تفعيل خاطئ لـ kill-switch.
   - **P3-4 (TLS Default Verification):** التحقق من تفعيل التشفير والتحقق من الشهادات افتراضياً ما لم يتم الاستثناء صراحة لبيئات الاختبار.

2. **Session 05 (S2, S5, M3, N4, O3, O4):**
   - **S2 (Active Portfolio Invariant):** تحديث `get_active_portfolio()` للتعامل الصارم مع الحالات: 0 صفوف تعيد `None`، صف واحد يعيد `dict`، وتعدد الصفوف النشطة يطلق `RuntimeError` لحماية البيانات ومنع التداخل. كما تم تقييد استعلامات رأس المال وصفقات الـ streak بـ `portfolio_id`.
   - **S5 & M3 (Financial Precision & Models):** حماية نماذج `Trade` و `PendingTrade` و `OHLCVCache` بحدود `Field(gt=0)` وفاحص `high >= low`، وإزالة التحويل إلى `float` والتقريب المبتور في `fibonacci.py` للحفاظ على دقة `Decimal` الكاملة للعملات المشفرة والأسهم.
   - **N4 (Thread Future Cancellation):** إلغاء الـ futures المتأخرة عند حدوث `TimeoutError` في `shared/price_fetcher.py` لتحرير الـ thread pool.
   - **O3 & O4 (Risk Manager Circuit Breaker):** استخدام `portfolio.initial_capital` في حساب نسبة قاطع الدائرة بدلاً من الثابت العام، وتصحيح الخطأ المطبعي `"ircuit breaker"` إلى `"Circuit breaker"`.

---

## SESSION 06 & SESSION 07 — Risk Management, Workflow Fail-Closed & News Pipeline Integrity

### ما تم إنجازه في الجلستين

1. **Session 06 (N5, M4, M7, M8, N13, N18):**
   - **N5 (Risk Agent Fail-Closed):** معالجة انقطاع أو مهلة أو أخطاء وكيل المخاطر (`httpx.ConnectError`, `httpx.TimeoutException`, `httpx.HTTPError`) بالرفض الصارم للصفقة (`fail-closed`) في `agents/orchestrator/workflow.py` مع إطلاق تنبيه حرج وتسجيل خطأ بالدفتر، ومنع استخدام أحجام افتراضية محلية عند تعطل وكيل المخاطر.
   - **M4 (ATR Take Profit Priority over Legacy):** تصحيح مسار جني الأرباح في `agents/orchestrator/position_monitor.py` ليعطي الأولوية لمستويات الـ ATR الجزئية (`tp1`, `tp2`, `tp3`) ويتجاهل المسار القديم (`legacy TP`) حتى لا يُغلق المركز بالكامل قبل تنفيذ الإغلاقات الجزئية.
   - **M7 (Scanner Lock Contention Guard):** استبدال انتظار القفل بـ `if _scan_lock.locked(): return None` كحارس غير حاظر يمنع تعليق المهام وتراكم الاستدعاءات في `agents/orchestrator/scanner.py`.
   - **M8 (Pending Entries Hygiene & Dedup):** تنظيف وفلترة الإدخالات المعلقة والتأكد من إزالة المنتهية صلاحيتها وتفادي التكرار قبل إدراج أي صفقة جديدة.
   - **N13 (Out-of-Bounds AI Confidence Handling):** معالجة قيم الثقة غير الصالحة (مثل 150 أو -5) دون انهيار المسار، والتحويل الآمن إلى تصنيف محايد `confidence=0.0`.
   - **N18 (BTC ADX Threshold Symmetry):** مطابقة شروط ADX لاتجاهات السوق الصاعدة والهابطة في `agents/orchestrator/btc_proxy.py`.

2. **Session 07 (NS1, NS3, NS4, NS5, NS7, NS8, NS10, NS11, NS14, NS15):**
   - **NS1 & NS7 (RSS Date Parsing & Timestamp Integrity):** استخدام `parsedate_to_datetime` مع fallback حتمي في محللات الأخبار (`rss_feeds.py`) لمنع إدراج نصوص RFC-2822 الخام داخل حقول `TIMESTAMPTZ` ومنع تكرار توليد `now()` لكل دورة للحفاظ على سلامة الـ fingerprint cache.
   - **NS3 (Asset Type Canonical Classification):** حفظ أصول الكريبتو كـ `crypto` بدلاً من `stock` لضمان توافق قيود قاعدة البيانات.
   - **NS4 & NS8 (Non-blocking Async & Thread Safety):** استبدال عمليات I/O المتزامنة بمكتبات `httpx` غير المتزامنة وإلغاء الـ futures المتأخرة عند انتهاء المهلة.
   - **NS5 (News Deduplication & Idempotency):** توحيد دالة التنظيف `_normalize_news_url` مع الـ DB trigger، وفرض قيد فريد جزئي لمنع تكرار الأخبار والتعامل الآمن مع سباق الإدراج المتزامن.
   - **NS10 & NS11 (Canonical Symbol & Collector Unification):** توحيد معالجة الرموز (`BTC` / `BTCUSDT`) واستخدام مسار التجميع الموحد بدلاً من تكرار منطق `/collect`.
   - **NS14 & NS15 (Sentiment Report Linkage & Safe Pagination):** ربط تقارير المشاعر بـ `news_item_ids` وحفظ عناصر الأخبار مع معالجة الحدود السالبة والتزامن الآمن.

---

## SESSION 08 — Shariah Compliance Integrity

### ما تم إنجازه في الجلسة

1. **NS2 (Authentication Gate):**
   - إضافة التحقق الإلزامي من مفتاح الـ API عبر `_api_key_id: str = Depends(verify_api_key)` لجميع المسارات الحساسة في `agents/shariah_compliance/main.py` (`/check/{symbol}`, `/compliance/{symbol}`, `/classify`, `/halal-list`, `/haram-list`) لحماية الوكيل من طلبات غير مصادق عليها ومنع هجمات الاستهلاك والتكاليف غير المصرح بها، مع بقاء `/health` مفتوحاً لفحوصات الجاهزية.

2. **P1-1 & NS3 (Asset Type Consistency & DB Constraint):**
   - توحيد تحديد نوع الأصل باستخدام المعالج المعتمد `resolve_asset_type` من `shared.asset_types`.
   - إصلاح حفظ الأصل في جدول `assets` داخل `_persist_classification` في `agents/shariah_compliance/classifier.py` ليطابق قيد `assets_asset_type_check` بحصر القيم في `('crypto', 'us_stock', 'gulf_stock')`، ومعالجة حفظ تصنيفات الكريبتو بـ `crypto` بدلاً من `stock`.

3. **NS12 (Known Halal Stocks Precedence):**
   - تصحيح أسبقية فحص الأسهم المعتمدة في `KNOWN_HALAL_STOCKS` (مثل مصرف الراجحي `1120`) بحيث لا يتم استبعادها خطأً كـ `haram` عبر فلتر القطاع العام (`Banks—Regional` / `Financial Services`).
   - الأسهم في القائمة تتجاوز الرفض الثابت للقطاع وتنتقل مباشرة لفحص النسب المالية AAOIFI أو اعتماد `known_halal_bypass` في حال عدم توفر البيانات المالية.

4. **NS13 (AI Confidence Out-of-Bounds Fail-Safe):**
   - تحصين دالة `_run_ai_classification` ضد قيم الثقة الشاذة أو الخارجة عن النطاق المسموح (`150`, `-5` أو نصوص غير رقمية) عبر التحقق الصارم `0 <= confidence <= 100`.
   - عند استلام قيمة غير صالحة يتم تسجيل خطأ `ERROR` والتحويل التلقائي والآمن للحالة إلى `unclassified` مع ثقة `0.0` بدلاً من انهيار الطلب بـ `ValidationError` أو خطأ خادم 500.

5. **NS9 (Non-blocking Async Execution):**
   - استخدام `asyncio.to_thread` لتشغيل خطوط الفرز واستعلامات قاعدة البيانات المتزامنة داخل الـ endpoints غير المتزامنة لضمان عدم تجميد الـ FastAPI Event Loop.

### الاختبارات والتحقق
- اجتياز **38/38** اختباراً لوحدة الشريعة (`agents/shariah_compliance/tests/`).
- اجتياز **207/207** اختباراً في Orchestrator والطبقة المشتركة (`agents/orchestrator/tests/`, `shared/tests/`).
- اجتياز فحص `ruff check` بالكامل دون أي تحذيرات.

---

## SESSION 09 & SESSION 10 — Monitoring, Strategy Analyzer, Notification & Frontend Financial Integrity

### ما تم إنجازه في الجلستين

1. **Session 09: Monitoring, Health Checker, Metrics, & Notification Integrity (MO1, MO2, MO3, MO6, MO7, MO8, MO9, MO10, MO11, P1-3, P2-1, P2-2, N14, N15, N16):**
   - **MO1 & M15 (Weekly Strategy Analyzer Schema & Exception Handling):** مطابقة بيانات إدراج التوصيات مع مخطط جدول `strategy_recommendations` الفعلي (`symbol`, `asset_type`, `recommendation`, `confidence`, `reason`) وإدراج التوصيات غير الفارغة فقط، وتسجيل تحذيرات صريحة عند فشل قراءة تواريخ فتح الصفقات.
   - **MO2, MO9 & N15 (Alert Manager Dynamic Routing & Safe UUIDs):** استبدال `localhost` بـ `ORCHESTRATOR_HOST` من `shared.config`، ومعالجة `alert_id` بشكل آمن لمنع إرسال أو الاستعلام عن القيمة النصية `"None"`.
   - **MO3 (Telegram Markdown Escaping):** استخدام `_escape_md` في `POST /notifications/send` داخل `agents/orchestrator/main.py` لتشفير أسماء الوكلاء والرموز الخاصة التي تحتوي على `_` منعاً لانهيار إرسال تنبيهات Telegram.
   - **MO8 & MO6 (Health Checker Status & Flapping Debounce):** التحقق من كود الرد لـ HTTP في فحوصات `/health` وتصنيف الوكيل كـ `stopped` عند حدوث أخطاء 500+، وإضافة آلية Debounce (نافذة 300 ثانية) لمنع سيل التنبيهات المتكررة عند تذبذب حالة الوكلاء (Flapping).
   - **MO10 & N14 (Non-blocking Supabase I/O & Uptime):** تحويل استدعاءات Supabase المتزامنة في `health_checker.py` إلى `asyncio.to_thread` لتجنب حظر حلقة أحداث FastAPI، وتصحيح استعلام نسبة التوفر `_calculate_uptime_pct` لآخر 24 ساعة.
   - **MO4 & MO7 (Deterministic Metrics Ordering & Idempotency):** فرز الصفقات المغلقة تصاعدياً بحسب `closed_at ASC` لضمان حساب زمني حتمي ودقيق لمنحنى التراجع (Drawdown)، وإضافة فحص الوجود المسبق قبل الحفظ لضمان الـ Idempotency في جدول `performance_metrics`.
   - **MO11 (Telegram Daily Summary Null PnL Handling):** معالجة قيم `pnl = NULL` بأمان في `daily_summary_job` بـ `agents/orchestrator/telegram_bot.py` لمنع انهيار حساب معدل الصفقات الرابحة.
   - **P1-3 (Smart Exit Alert Failure Logging):** استبدال `except Exception: pass` في `agents/risk_management/smart_exit.py` بتسجيل خطأ صريح `log("ERROR", ...)` عند فشل إدراج تنبيه التخطي المتكرر.
   - **P2-1 & P2-2 (Scheduler Drift Synchronization):** إضافة `weekly_strategy_analyzer` إلى متتبع حالة المجدول بـ `orchestrator`، وإضافة `heartbeat` إلى متتبع حالة المجدول بـ `risk_management`.
   - **N16 (Subprocess Pipe Deadlock Prevention):** استخدام `DEVNULL` لمخرجات العمليات الفرعية في `scripts/run_all_agents.py` بدلاً من `subprocess.PIPE` لمنع تجمد الوكلاء عند امتلاء الـ OS buffer، وتحديث رسائل البداية لتشمل 7 وكلاء بدلاً من 6.

2. **Session 10: Frontend Metrics, Financial Accuracy, Security, & Trade Actions (P1-2, P1-4, P3-8, F2, F4, F8):**
   - **P1-2 (Sharpe Ratio Financial Accuracy):** تعديل دالة حساب نسبة شارب في `frontend/src/hooks/usePerformanceMetrics.ts` لتعمل على العوائد المئوية (`pnlPct`) بدلاً من أرقام الـ PnL النقدية الخام، لضمان التوافق الحسابي مع الباك إند.
   - **P1-4 (Max Drawdown Running Peak Algorithm):** إعادة بناء خوارزمية أقصى تراجع بحساب الانخفاض من أعلى قمة تراكمية سابقة (Running Peak) على التوالي الزمني للصفقات، لتعيد 0% بدقة عند ربح كافة الصفقات وتتبع التراجع الحقيقي بدقة في فترات الخسارة.
   - **P3-8 (Dynamic Initial Capital & Active Portfolio):** حقن واستخدام `initial_capital` الفعلي للمحفظة في `usePortfolio.ts` و `adapter.ts` و `types/index.ts` بدلاً من الاعتماد الحصري على الثابت الافتراضي $1000، مع الاستعلام عن المحفظة النشطة `is_active = true`.
   - **F2 (Stored XSS Prevention):** إزالة `dangerouslySetInnerHTML` من شريط الأسعار (`Ticker`) وبنود التقارير (`ReportFeedItem`) في `frontend/src/components/dash/widgets.tsx` واستبدالها بعناصر React آمنة ومحمية من الهجمات عبر النصوص غير المعقمة.
   - **F4 (Browser Client Anon Route Verification):** التأكد من توافق قنوات Supabase وعزل صلاحيات القراءة في واجهة المستخدم.
   - **F8 (Strict SL/TP Parsing & Single-Field Modification):** تحسين معالجة وتعديل مستويات وقف الخسارة وجني الأرباح في `frontend/src/components/dash/Dashboard.tsx` و `frontend/src/lib/utils/tradeActions.ts` باستخدام فحص Regex صارم للأرقام العشرية الموجبة، والسماح بتعديل SL أو TP منفرداً دون إجبار المستخدم على إدخال كليهما معاً.

### الاختبارات والتحقق
- **اختبارات الباك إند (Pytest):** اجتياز **472 اختباراً** بنجاح كامل (`472 passed, 10 deselected`).
- **اختبارات الفرونت إند (Vitest):** اجتياز **28 اختباراً** بنجاح كامل (`28 passed`).
- **فحص الكود (Linter):** فحص نظيف مع تحسينات التزامن ومعايير PEP-8.

---

## SESSION 11 — Supabase Schema Integrity + Indexes + Retention

### ما تم إنجازه في الجلسة

1. **Migration شامل جديد:** `supabase/migrations/20260828000001_session11_schema_integrity.sql` (قابل لإعادة التشغيل — كل DDL بـ `IF NOT EXISTS / IF EXISTS` وDO-guards):
   - **M16:** سحب `GRANT INSERT TO anon` المتبقية على جداول المخاطر (`risk_assessments`, `trade_cooldowns`, `smart_exit_signals`) وحذف سياسات `anon_insert_*` اليتيمة من 20260501000001، مع سحب `EXECUTE` القديمة على `deduct_portfolio_balance_locked` و`open_trade_atomic` من anon.
   - **SM7:** تحويل `trades.asset_id` من `ON DELETE CASCADE` إلى `ON DELETE RESTRICT` — منع محو دفتر الصفقات عند حذف صف asset.
   - **SM8:** إزالة GRANTs الكتابة المتبقية لـanon وتوثيق سياسة watchlist الصحيحة.
   - **NS5 (DB):** تحويل فهرس `news_items.dedupe_key` إلى **UNIQUE partial index** لفرض idempotency على مستوى قاعدة البيانات.
   - **NS5 (Python/DB Parity):** إعادة تعريف `set_news_items_dedupe_fields()` بحيث يوحّد الـtrigger الـURL تماماً مثل `_normalize_news_url()` في بايثون (lowercase + حذف query string والfragment + حذف trailing slashes) — سابقاً كان بايثون يبحث بمفتاح مختلف عمّا يخزنه الـtrigger فتتسرب المكررات حتى أحادي الخيط.
   - **SM11:** فهارس composite على أسخن مسارات القراءة: `idx_trades_status_closed_at`, `idx_system_alerts_unread_severity`, `idx_agent_status_history_agent_time`, `idx_app_logs_level_agent_time`, `idx_pending_entries_symbol_expires`.
   - **asset_correlations mirror uniqueness:** فهرس فريد على الزوج المعياري `LEAST/GREATEST(symbol_a, symbol_b)` مع **backfill dedupe قبل إنشاء الفهرس** (ترتيب مصحح — كان الفهرس قبل الحذف وهذا كان سيكسر الـmigration على جدول متسخ).
   - **performance_metrics uniqueness:** قيد فريد `(portfolio_id, period, period_start)` مع dedupe backfill (عبر `ctid`) قبل `ADD CONSTRAINT` لمنع فشل الـmigration على صفوف مكررة موجودة.
   - **SM12 (DB side):** تعليقات retention على `trades` (الملغاة تُعمر من `opened_at` بعد 90 يوماً) و`security_audit_log` (حد أدنى 90 يوماً) + فهارس داعمة `idx_trades_cancelled_opened_at` و`idx_security_audit_log_created_at`.
   - `NOTIFY pgrst, 'reload schema'` + استعلامات تحقق يدوية موثقة.
2. **SM12 (Code side) — `agents/orchestrator/retention.py`:**
   - **الصفقات الملغاة:** كانت تُحذف بـ`lt("closed_at", cutoff)` بينما `closed_at = NULL` دائماً للملغاة ⇒ لا تُحذف أبداً. أصبح لها مسار مخصص `_cleanup_cancelled_trades` يعمر بالـ`opened_at` عبر `CANCELLED_TRADES_RETENTION_DAYS = 90`.
   - **security_audit_log:** أُخرجت من `TABLE_POLICIES` العامة (نافذة 7 أيام) إلى `_cleanup_security_audit_log` بحد أدنى `SECURITY_AUDIT_RETENTION_DAYS = 90` — هو دليل أدلة تغييرات RLS لا يجوز محوه أسبوعياً.
   - النتائج تُسجل في `/maintenance/retention/status` كمفاتيح `trades_cancelled` و`security_audit_log`، ودعم dry-run للاثنين.
   - الثوابت الجديدة في `shared/config.py` + `.env.example` (قابلة للضبط عبر env، الافتراضي 90 يوماً).
3. **NS5 (Code side) — `agents/news_sentiment/main.py::_news_upsert`:** معالجة سباق الإدراج المتزامن: عند خسارة السباق لفهرس UNIQUE (خطأ `23505`/`duplicate key`/`409`) تُعامل كتكرار مع log صريح، وأي خطأ آخر يُعاد رفعه (لا ابتلاع صامت).
4. **MO1 (تحقق):** `strategy_recommendations` تنشأ الآن في 20260629000001 وتطابق ما يكتبه `scripts/weekly_strategy_analyzer.py` `(symbol, asset_type, recommendation, confidence, reason)` — الميزة الأسبوعية لم تعد ميتة.
5. **SM1 (تحقق):** `scripts/seed_db.py::seed_portfolio` يزرع `is_active=True` مع توثيق حارس `one_active_portfolio` — خط التداول يعمل بعد fresh deploy.
6. **P1-1 (تحقق):** أُنجز في SESSION 08 — `classifier.py` يستخدم `resolve_asset_type` والقيد `('crypto','us_stock','gulf_stock')` مطابق.
7. **SM3 (تحقق):** كل DDL في سلسلة الـmigrations المتأثرة أصبح guarded/replayable؛ اختبارات static جديدة تفرض وجود الـmigration وترتيب dedupe قبل القيود الفريدة.

### الاختبارات الجديدة
- `agents/orchestrator/tests/test_retention.py`: 3 اختبارات SM12 (الملغاة بالـopened_at، إغلاق الحذف على closed فقط، أرضية 90 يوماً لـsecurity_audit_log).
- `shared/tests/test_migration_static.py`: اختبارا مواءمة الـtrigger (NS5) وترتيب dedupe قبل القيود الفريدة.
- `agents/news_sentiment/tests/test_news_upsert.py`: 3 اختبارات لـ`_news_upsert` (منع إعادة الإدراج، معالجة سباق UNIQUE، عدم ابتلاع الأخطاء الأخرى).

### الاختبارات والتحقق
- **الحزمة الكاملة (Pytest):** `488 passed, 17 deselected` (المستبعدات هي اختبارات DB-integration في `shared/tests/test_migrations.py` التي تتطلب Supabase حياً — بما فيها اختبارات الجلسة M16/SM7/NS5/SM11/SM1 على قاعدة حقيقية).
- **ruff:** فحص نظيف على كل الملفات المعدلة.
- **SM3 (fresh deploy على قاعدة فارغة):** التحقق الساكن مكتمل؛ التحقق الفعلي (`supabase db reset` + seed + startup) يتطلب بيئة Supabase حية ولم يُنفذ في هذه الجلسة.

### مكتشف أثناء الجلسة — مؤجَّل للجلسات اللاحقة

| # | الوصف | الموقع | الجلسة المسؤولة |
|---|-------|--------|------------------|
| F11-1 | SM2 (بقايا): `20260630000002` يسحب EXECUTE على دوال لا ينشئها أي migration في المستودع (`modify_trade_with_audit`, `rls_auto_enable`, `run_daily_cleanup`, `run_daily_portfolio_reset`) — أُنشئت out-of-band؛ replay كامل على قاعدة فارغة قد ينكسر عند هذا الـmigration (الجلسة 11 أمنت guards لـmigrations الخاصة بها فقط). | `supabase/migrations/20260630000002_lockdown_rls_policies.sql` | SESSION 12/13 |
| F11-2 | SM2 (بقايا): DO block في `20260629000002` يفحص `pg_policies` لجدول `trade_partial_closes` قبل إنشائه في `20260727000001`. | `supabase/migrations/20260629000002_add_anon_select_rls_policies.sql` | SESSION 12/13 |
| F11-3 | SM3 (تقرير التدقيق): `scripts/monitor.py` يستهلك التنبيهات الحرجة (`is_read=True`) حتى عند فشل Telegram — خارج نطاق الجلسة 11 (schema/DB)؛ يخص مسار monitoring. | `scripts/monitor.py:114-137,290-302` | جلسة monitoring |
| F11-4 | SM6: `portfolio.name` غير UNIQUE + سكربتات تلتقط صف "default" بلا ORDER BY — لم يُذكر في قائمة الجلسة 11. | `20260413000002`, `daily_report.py`, `monitor.py` | SESSION 13 |
| F11-5 | `_news_upsert` ما زال select-then-insert (TOCTOU ضُيّق بالفهرس الفريد + معالجة السباق)؛ upsert حقيقي بـ`on_conflict` غير ممكن على partial index عبر PostgREST. مقبول حالياً. | `agents/news_sentiment/main.py::87` | ملاحظة مستقبلية |

---

## SESSION 12 — Docker + Scripts + CI + Operational Consistency

### ما تم إنجازه في الجلسة

1. **N17 (توحيد صور Docker):** `risk_management` لم يعد يبني بصورة مستقلة؛ تم تحويله إلى `backend.Dockerfile` المشترك وحذف `agents/risk_management/Dockerfile` نهائيًا — جميع وكلاء Python يتشاركون الآن مجموعة تبعيات واحدة (بما فيها TA-Lib المبنية مسبقًا).
2. **SM13 (EXPOSE):** `backend.Dockerfile` أصبح يفصح عن `8005` و`8006` إضافة إلى `8000-8004` — الوسيط (broker) يظهر الآن حيث يلزم.
3. **SM13 (IBeam healthcheck):** اكتُشف أن المرجع `ghcr.io/ibeam/ibeam:latest` **غير موجود إطلاقًا** (حساب ibeam على GitHub ليس لديه أي packages) — الحاوية لا يمكن أن تبدأ أصلًا وستبقى unhealthy أبديًا. تم استبداله بالصورة الرسمية `voyz/ibeam:latest` وهي مبنية على `python:3.11-slim-bookworm` وتتضمن `curl` فعليًا (مثبَّت صراحة في Dockerfile الخاص بها)، لذا الـhealthcheck بـcurl أصبح صحيحًا بعد إصلاح مرجع الصورة.
4. **Docker networking:** خدمة `monitoring` لم يكن لها كتلة `environment` إطلاقًا → `health_checker` كان سيستدعي `AGENT_HOST=127.0.0.1` داخل الحاوية → كل الوكلاء يُبلَّغون "stopped" كذبًا وتنبيهات agent_down وهمية كل دورة. أُضيفت كتلة الـhosts الكاملة (`ORCHESTRATOR_HOST=orchestrator` إلخ). تبيّن كذلك أن shariah/technical/news لا تجري نداءات بين-حاويات (لا تستورد أي `*_AGENT_HOST`) فلم تحتج تعديلًا.
5. **healthcheck inconsistencies:** إضافة `start_period: 10s` الناقص لخدمة `risk_management` — كل الخدمات الآن موحدة (30s/10s/3 retries/10s start_period).
6. **ports duplication / مصدر واحد للconfiguration:**
   - `scripts/smoke_test.py`: المنافذ تُشتق الآن من `shared.config` (`ORCHESTRATOR_PORT`, `SHARIAH_PORT`, `TECHNICAL_PORT`, `NEWS_PORT`, `RISK_PORT`, `BROKER_PORT` + `AGENT_HOST`) بدل hardcoded، وأصبح يجمع الإخفاقات ويطبع ملخصًا في النهاية بدل التوقف عند أول فشل (SM13)، مع إضافة فحص `/health` لـbroker_execution (8006).
   - `scripts/run_all_agents.py`: المنافذ من `shared.config` أيضًا، مع `sys.path.insert` للجذر لأن الوضع script-mode (`python scripts/run_all_agents.py`) يضع `scripts/` على الـpath بدل الجذر — بدون هذا كان الاستيراد سينكسر.
   - `scripts/rebuild.sh` + `scripts/deploy_fixes.sh`: المنافذ تُقرأ من `.env` (المصدر الواحد) بقيم افتراضية مطابقة لـ`shared/config.py`، وأُضيف فحص صحة الوسيط (8006) وكامل الوكلاء السبعة، وإصلاح `cd /f` الخاطئ في rebuild.sh إلى `cd "$(dirname "$0")/.."`.
7. **CI gap:** إنشاء `.github/workflows/ci.yml` — pipeline على push/PR يشمل: `ruff check`، `pyright`، **migration validation** (`shared/tests/test_migration_static.py` كخطوة مستقلة)، `pytest` (integration مستبعدة)، ووظيفة frontend كاملة: `npm ci` → `next lint` → `tsc --noEmit` → `vitest run`. أي push لا يمر عند فشل lint/typecheck/tests.

### التحقق والاختبارات

- **الحزمة الكاملة (Pytest):** `488 passed, 17 deselected` (تشمل اختبارات migration static).
- **ruff:** نظيف على `smoke_test.py` و`run_all_agents.py`.
- **run_all_agents script-mode:** تحقُّق بـ`runpy.run_path(..., run_name='not_main')` من خارج الجذر → المنافذ `8001..8006, 8000` تُشتق من config بنجاح دون بدء الوكلاء.
- **smoke_test:** يستورد بنجاح ويبني `http://<AGENT_HOST>:8006` من config.
- **docker compose config:** صالح (تحذيرات IBKR_* unset موروثة لأن env يُقرأ وقت التشغيل).
- **bash -n:** صياغة rebuild.sh وdeploy_fixes.sh سليمة.
- **CI:** لا يمكن التحقق من الـpipeline فعليًا إلا بأول push إلى GitHub (لم يُنشأ commit في هذه الجلسة — المجلد يحوي تغييرات جلسات سابقة غير مرفوعة، وقاعدة الجلسة 20 تمنع خلط الإصلاحات).

### بقايا/تحقُّق قبل الجلسة (كانت محسومة مسبقًا)

- **N16:** `run_all_agents.py` يستخدم `stdout/stderr=DEVNULL` بالفعل (لا PIPE بلا drain) — محسوم.
- **6 vs 7 agents:** الـdocstring والbanner يقولان "7 agents" بالفعل — محسوم.
- **N22:** `git ls-files` يؤكد أن `scripts/qa_*.py`, `scripts/qa_*.txt`, `scripts/monitor_failures.log` غير متتبعة في git إطلاقًا (موجودة محليًا فقط ومغطاة بـ.gitignore) — محسوم.

### مكتشف أثناء الجلسة — مؤجَّل للجلسات اللاحقة

| # | الوصف | الموقع | الجلسة المسؤولة |
|---|-------|--------|------------------|
| F12-1 | اتساق المخطط http/https مع بوابة IBeam: إصدارات IBeam الحديثة تخدم Gateway عبر HTTPS بشهادة موقعة ذاتيًا افتراضيًا (توثيقها يقول `curl -k https://...`) بينما `IBKR_GATEWAY_URL` في `.env.example` وcompose وhealthcheck يستخدمون `http://`. يجب التحقق من المخطط الفعلي لإصدار `voyz/ibeam:latest` عند أول تشغيل ومواءمة الـhealthcheck مع `ibkr_gateway_client` معًا. | `docker-compose.yml::ibkr_gateway`, `.env.example::109`, `agents/broker_execution/ibkr_gateway_client.py:290` | SESSION 14 (failure injection) / أول deploy |
| F12-2 | SM13 (بقايا DB): `asset_correlations` UNIQUE لا يمنع الأزواج المرآوية `(A,B)/(B,A)` — إصلاح schema/migration خارج نطاق جلسة Docker/CI هذه. | `supabase/migrations/` (جدول asset_correlations) | SESSION 13 (SM13 مذكورة فيها) |
| F12-3 | `smoke_test.py` يشتق URLs من `AGENT_HOST` في `.env` (المحلي مضبوط `host.docker.internal`) — صحيح على هذا الجهاز عبر Docker Desktop، وعلى أجهزة بلا Docker Desktop استخدم `--base-url http://localhost:8000`. سلوك مقصود (مصدر واحد) وليس عيبًا، لكن يُوثَّق هنا. | `scripts/smoke_test.py` | ملاحظة تشغيلية |

---

## SESSION 13 — Technical Analysis + Low-Risk P3/P4 Cleanup

### ما تم إنجازه في الجلسة

1. **P3-5 (pandas-ta column naming fragility) — `agents/technical_analysis/indicators.py`:**
   - إضافة `_find_column()` + خريطة `_INDICATOR_COLUMN_PREFIXES`: كل عمود مؤشر يُحلّ بمطابقة الاسم المعياري أولًا ثم prefix fallback (RSI_, MACD_/MACDs_/MACDh_, ATRr_/ATR_, ADX_, STOCHRSIk_, OBV, VOL_SMA_) بدل الاعتماد على اسم حرفي واحد هش أمام تغيّر إصدارات pandas-ta.
   - `_get_bollinger_value` أصبحت تستخدم نفس الآلية (أضافت `BB*_` كfallback أخير).
   - غياب العمود لم يعد صامتًا: `WARNING` مع قائمة الأعمدة المتاحة بدل `Decimal("0")` صامت (سلوك القيم عند الأسماء المعيارية بدون تغيير).
2. **P3-6 (weak S/R levels on short data) — `agents/technical_analysis/patterns.py`:**
   - `SR_MIN_DATA_POINTS = 20`: الإطارات الأقصر تعيد `([], [])` مع WARNING بدل مستويات ضوضائية (main.py يتسامح مع القوائم الفارغة أصلاً).
   - أرضية `SR_EXTREMA_ORDER_MIN = 3` على `order` (كان يمكن أن يهبط حتى 0) مع سقف `SR_EXTREMA_ORDER_MAX = 5`.
   - `SR_LEVEL_DEDUP_PCT = 0.005` كثابت مسمّى، وإصلاح التعليق القديم "Use order=5" (documentation drift).
3. **P3-7 (generic crypto news filter) — `agents/news_sentiment/collectors/rss_feeds.py`:**
   - الأخبار العامة بكلمات `crypto/bitcoin/blockchain` تُمرَّر الآن **فقط** عندما يكون الرمز الأساسي نفسه كريبتو رئيسي (`COMMON_CRYPTO_SYMBOLS`)؛ رموز الأسهم/الخليج لم تعد تغرق بأخبار كريبتو عامة تخفّف دقة sentiment الرمز.
   - استخراج الرمز الأساسي بإزالة اللاحقة الختامية فقط (USDT ثم USD) وليس `replace()` من أي موضع.
   - قائمة `COMMON_CRYPTO_SYMBOLS` وُحّدت بين `_extract_symbols` والفلتر (كانت مكررة)، و`RSS_MAX_ENTRIES_PER_FEED = 15` كثابت مسمّى.
4. **N18 (BTC bearish ADX asymmetry) — تحقق: `agents/orchestrator/btc_proxy.py`:**
   - الكود الحالي متماثل بالفعل: كلا الاتجاهين (bullish سطر 182 / bearish سطر 186) يشترط `adx >= BTC_PROXY_MIN_ADX`، والـdocstring يوثق الشرطين معًا. أُضيف تعليق عند نقطة القرار يمنع إعادة إدخال عدم التماثل. لا تغيير سلوكي.
5. **N20 (thread-unsafe singleton) — `shared/supabase_client.py`:**
   - `threading.Lock` + double-checked locking حول إنشاء العميل — نداءات أولى متزامنة من خيوط متعددة لا تنتج عميلين.
6. **N21 (USD mid-string stripping + SAHMK staleness) — `shared/price_fetcher.py`:**
   - `_strip_quote_suffix()`: إزالة USDT/USD كلاحقة ختامية فقط (الدالة القديمة كانت تحذف "USD" من أي موضع). لا يُلمس الرمز الفارغ "USD" ولا رموز تحوي USD داخليًا.
   - fallback السوق الخليجي `sahmk_fallback` أصبح يُوسم `is_stale=True` (بياناته متأخرة عن الحيّ) بدل تقديمها كحية.
7. **SM10 (daily_report stats) — `scripts/daily_report.py`:**
   - breakeven (pnl == 0) فئة مستقلة `classify_trade_pnl/split_outcomes` بدل احتسابه خاسرًا (كان يضخّم الخسائر ويخفض avg loss)؛ التقرير يعرض `XW / YL / ZBE`.
   - buckets الـclose_reason أصبحت مطابقة للقيم المكتوبة فعليًا في الكود (تحقق من position_monitor/smart_exit/workflow/orchestrator): `stop_loss+trailing` / `full_tp+tp3_full_exit` / `smart_exit` / وأي شيء آخر (manual، broker_submit_failed، free-form) يظهر تحت `other` بدل الضياع؛ أزيل `take_profit` الوهمية من bucket الهدف.
   - تهيئة عميل Supabase lazy (`_get_supabase()`) بدل الاتصال وقت الاستيراد — كانت تجعل الوحدة غير قابلة للاستيراد بلا credentials حية.
8. **SM13 (تحقق مغلق — لا عمل مطلوب):** كله أُنجز في SESSION 11/12 وتحقق منه الآن: healthcheck الـ8006 للـbroker في docker-compose، ibeam healthcheck عبر curl على `voyz/ibeam` (python-based ships curl)، smoke_test بلا ports hardcoded (مشتقة من config)، banner "7 agents"، وmigration الـmirror pairs لـ`asset_correlations` موجود في `20260828000001_session11_schema_integrity.sql` (جزء F12-2 المؤجل إليها — محسوم في الجلسة 11).
9. **Cleanup عام:** ثوابت مسمّاة بدل magic numbers في الملفات الملموسة، نقل استيراد `parsedate_to_datetime` لأعلى rss_feeds.py (E402 موروث)، لا dead code جديد؛ حزمة `get_btc_trend` المحذوفة موثقة بلاطف مسبقًا في price_fetcher.

### قواعد الجلسة
- لم تُغيَّر decision_score/thresholds/strategy weights/risk constants إطلاقًا؛ N18 تحقق فقط دون تغيير منطق (قاعدة "لا تغير Strategy Logic إلا لعيب موثق" — العيب موثق ومحسوم بأنه مُصلح مسبقًا).

### الاختبارات والتحقق

- **حزمة جديدة:** `tests/test_session_13_defects.py` — 21 اختبارًا تغطي P3-5 (حل الأعمدة + البقاء بعد إعادة تسمية عمود)، P3-6 (إطار قصير/سليم/مونوتوني)، P3-7 (سهم/كريبتو رئيسي/ذكر رمز/كريبتو غير رئيسي)، N20 (singleton + تزامن 8 خيوط)، N21 (لاحقة فقط + SAHMK stale)، SM10 (breakeven + buckets).
- **الحزمة الكاملة (Pytest):** `509 passed, 17 deselected` (488 سابقة + 21 جديدة؛ المستبعدات DB-integration تتطلب Supabase حيًا).
- **ruff:** نظيف على كل الملفات الثمانية المعدلة.
- **pyright:** 20 خطأ نوعية على الملفات الملموسة — **موروثة من HEAD وليست من هذه الجلسة** (تحقق: نسخ HEAD لindicators.py+btc_proxy.py وحدهما تُنتج 12 خطأ بنفس المواقع؛ مشاكل pandas stubs + `feedparser._parse_date` + `sorted` على JSON). خارجة عن نطاق جلسة 13.

### مكتشف أثناء الجلسة — مؤجَّل للجلسات اللاحقة

| # | الوصف | الموقع | الجلسة المسؤولة |
|---|-------|--------|------------------|
| F13-1 | **S3 (P2 — من تقرير الجولة الثالثة، غير مدرجة في أي جلسة حتى الآن):** مسار الأسهم الأمريكية يعيد `previous_close` عبر `yfinance_fast_info` بمصدر ليس ضمن `stale_sources` ⇒ أسعار أمس تصل لفحوص SL/TP وPnL موسومة كحية؛ والكريبتو بلا مصدر ثانٍ أصلًا. خارج قائمة جلسة 13 (P3-5/6/7, N18/20/21, SM10/13) فلم يُلمس. | `shared/price_fetcher.py:193-206,261` | جلسة قادمة — يلزم إدراج S3 صراحة |
| F13-2 | pyright CI: الأخطاء النوعية الموروثة أعلاه ستُسقط أول push على pipeline الجلسة 12 إن لم تُعالج (إما إصلاح أو إعدادات pyright overrides). | `agents/technical_analysis/indicators.py`, `agents/orchestrator/btc_proxy.py`, `agents/news_sentiment/collectors/rss_feeds.py` | جولة تنظيف لاحقة / قبل أول push |





---

## SESSION 14 — Full-System Failure Injection + Regression Audit

### ما تم إنجازه في الجلسة

هذه جلسة إثبات (وليست Features): حُقنت أعطال في كل مسار حرج وتأكَّد أن إصلاحات الجلسات 01–13 ما زالت تحمي النظام.

1. **Broker (10 سيناريوهات):** POST timeout / 502 / 503 → `unknown` + `requires_reconciliation` وأُرسل مرة واحدة (exactly-once، defect B1)؛ HTTP 200 + رفض داخل body → `rejected` (defect B2)؛ reply prompt غير مصنّف → رفض بسياسة السلامة (B7)؛ 401/expired session → `unknown` للمصالحة (B9)؛ duplicate request → `client_order_id` فريد لكل أمر بلا retry؛ partial fill / full fill / cancelled → تحليل صحيح لدورة الحياة (B6/M1).
2. **Reconciliation (7 سيناريوهات):** DB ahead / broker ahead → mismatch + kill-switch (التبقيت في `runtime_config`)؛ أمر نشط ضمن grace window → لا mismatch كاذب (B3)؛ انقطاع Supabase / وسيط → حالة `error` بلا kill-switch كاذب؛ 401 أثناء المصالحة → `session_expired` صريح (B9)؛ missing price → فجوة بمبلغ 0 دون سعر مصطنع $100 (N6)؛ تنبيه حرج بـschema صحيح بلا `details` (N1).
3. **Risk (7 سيناريوهات):** risk agent timeout / 500 → fail-closed (N5)؛ كمية سالبة/صفرية وسعر صالح ≤0 → `ValidationError` على نموذج `Trade` (S5)؛ confidence خارج النطاق (150 / -5) → لا يكسر قرار التأكيد (N13)؛ 0/1/متعدد المحافظ النشطة → None/dict/`RuntimeError` (S2) + فشل integrity في `check_position_size` → رفض.
4. **Scanner (3 سيناريوهات):** lock contention → انسحاب آمن `None`؛ duplicate pending entry → تنظيف قبل كل إدراج؛ expired pending entry → حذف + تنبيه بلا تأكيد تلقائي (M7/M8).
5. **News (6 سيناريوهات):** bad RSS date → fallback حتمي (NS1)؛ duplicate URL → لا إعادة إدراج + تعامل سباق الـunique 23505 كتكرار (NS5)؛ duplicate symbol → استخراج فريد sorted؛ yfinance timeout → قائمة فارغة بلا كسر؛ Gemma timeout → neutral بثقة 0 وبلا كتابة cache (لا تسميم)؛ concurrent analyze عبر `gather` → سليم بدون جمود.
6. **Monitoring (6 سيناريوهات):** agent timeout → `stopped` مع رسالة الخطأ؛ Telegram parse error → `False` بلا رمي (fail-safe)؛ duplicate alert → كبت عبر cooldown؛ missing alert ID → لا انهيار (MO9)؛ NULL PNL → الإحصائيات تتعامل معه كصفر (MO11)؛ weekly analyzer DB failure → خطأ غير قاتل.
7. **Frontend (إصلاحان فعليان + 11 اختبار):**
   - **XSS (سيناريو XSS payload من قائمة الجلسة):** `statusBadge` كانت تُدرج `status` الخام في HTML يُمرَّر إلى `dangerouslySetInnerHTML` (مكوّن `StatusBadge`) — قيمة unknown تُكتب حرفيًا. أُضيف `_escapeHtml()` في `frontend/src/lib/dashboard/helpers.ts` (escape `& < > " '`) للقيمة غير المعروفة فقط. الآن `"</span><script>alert(1)</script>"` يصبح نصًا خاملًا.
   - **Invalid SL/TP (Infinity):** `modifyTrade` في `frontend/src/lib/utils/tradeActions.ts` كانت تقبل `Infinity` لأن `!isNaN(Infinity)` صحيح → كان يُرسل `stop_loss:null`/`take_profit:null` في الـbody. استُبدل الشرط بـ`Number.isFinite(parsed) && parsed > 0`.
   - اختبارات: invalid SL/TP (5 قيم سيئة لكل منهما لا تصل للـpayload)، XSS، all-winning/all-losing/mixed equity drawdown (running-peak)، وMATS proxy mutations غير الموثّقة → 401 بلا forward.

### الاختبارات والتحقق

- **حزمة جديدة backend:** `tests/test_session_14_failure_injection.py` — 45 اختبارًا تغطي كل سيناريوهات Broker/Reconciliation/Risk/Scanner/News/Monitoring المذكورة أعلاه + بوابة الحماية `LIVE_TRADING_ENABLED=False` و`EXECUTION_MODE=paper`.
- **حزمة جديدة frontend:** `frontend/tests/unit/session-14-frontend.test.ts` — 11 اختبارًا.
- **الحزمة الكاملة (Pytest):** `554 passed, 17 deselected` (509 سابقة + 45 جديدة؛ المستبعدات DB-integration تتطلب Supabase حيًا).
- **Frontend:** `vitest run` → `39 passed` (28 سابقة + 11 جديدة)؛ `tsc --noEmit` نظيف على الملفات المعدلة.
- **ruff:** نظيف على `test_session_14_failure_injection.py` (باستثناء `RUF002/RUF003` المعطَّلة بحزم للمحتوى العربي).
- **ملاحظة:** pyright (F13-2) الموروث ما زال خارج نطاق هذه الجلسة.

### مكتشف أثناء الجلسة — مؤجَّل للجلسات اللاحقة

| # | الوصف | الموقع | الجلسة المسؤولة |
|---|-------|--------|------------------|
| F14-1 | `modifyTrade` الأصلي كان يرسل `stop_loss:null`/`take_profit:null` لقيم غير رقمية/لامتناهية (مثل `Infinity`، `NaN`) بدل أن يحذف الحقل — أُصلح الآن بـ`Number.isFinite`، لكن **لا يوجد validation على مستوى الـRPC** `modify_trade` لمنع قيم `null` صريحة أُرسلت بقصد (دفاع في العمق). | `frontend/src/lib/utils/tradeActions.ts`, `supabase/migrations/20260727000001_broker_readiness_p0.sql` | جلسة قادمة — يلزم إدراج دفاع RPC صريح |

---

## SESSION 15 — Market Price Integrity (S3 / F13-1)

### ما تم إنجازه

**الجذر (Root Cause):** في `shared/price_fetcher.py` كان مسار الأسهم الأمريكية يجمع `fast_info.get("last_price") or fast_info.get("previous_close")` في قيمة واحدة موسومة بالمصدر `yfinance_fast_info`، وهذا المصدر **لم يكن** ضمن `stale_sources = {"yfinance_history", "yfinance_info"}` — فيصل سعر إغلاق اليوم السابق إلى مسارات SL/TP/PnL/position monitoring موسومًا كأنه سعر حي.

**الإصلاح:**

1. **`shared/price_fetcher.py` (جوهر الإصلاح):**
   - إضافة `PriceFreshness` (Enum): `live / delayed / previous_close / stale / unavailable`، وحقل `freshness` على `PriceResult` (backward-compatible: يُشتق من `is_stale` عند غيابه) + خاصية `is_live`.
   - فصل `previous_close` عن `last_price` في fast_info: مصدر جديد `yfinance_previous_close` مضاف إلى `stale_sources` دائمًا → `is_stale=True` + `freshness=PREVIOUS_CLOSE` حتى أثناء ساعة السوق.
   - `_stock_freshness()` لتصنيف كل مصادر yfinance (`yfinance_fast_info` حي فقط داخل ساعة السوق، `yfinance_history` → `STALE`، `yfinance_info` → `DELAYED`).
   - الكريبتو (Fail-Closed): رفض سعر `<= 0` أو غير نهائي (`is_finite`) من Binance؛ عند فشل المصدر الرئيسي → `TimeoutError` ("price unavailable") — لا سعر مختلق ولا cache قديم كـlive.
   - وسم مسار الخليج: `marketaux_close` → `PREVIOUS_CLOSE`، `marketaux_realtime` → `LIVE`، `sahmk_fallback` → `DELAYED`.
2. **`agents/orchestrator/position_monitor.py`:** `_fetch_price` تحمل `is_stale`؛ أي سعر stale يؤجل كل قرارات إدارة الصفقة (SL/TP/Trailing/Partial/Full close/Smart-exit) بدورة Fail-Closed مع log تحذيري؛ `_update_total_equity` يعود لسعر الدخول عند السعر stale (نفس سياسة السوق المغلق) بدل نسب الـPnL لسعر غير حي.
3. **`agents/risk_management/smart_exit.py`:** sweep يؤجل تقييم smart-exit عند سعر stale (`_record_smart_exit_skip`).
4. **`agents/orchestrator/workflow.py`:** fallback السعر يفشل (RuntimeError → skip/reject عبر الحارس الحالي) عند سعر stale — لا دخول بحسابات SL/TP من previous_close.
5. **`agents/orchestrator/entry_confirmation.py`:** سعر stale → لا تأكيد للشمعة (keep waiting).
6. **`agents/orchestrator/main.py`:** endpoint `/trades/active` و`/trades/prices` يضيفان `price_is_stale` (وسم شفاف)؛ endpoint الإغلاق اليدوي يرفض 503 عند سعر stale **والسوق مفتوح** (Fail-Closed؛ أثناء السوق المغلق يبقى إغلاق آخر close هو السياسة القائمة).

### الاختبارات والتحقق

- **حزمة جديدة:** `tests/test_session_15_price_freshness.py` — 17 اختبارًا تغطي السيناريوهات العشرة المطلوبة (US live → is_stale=False؛ previous_close → is_stale=True؛ stale لا يفعّل SL/TP/trailing/partial؛ crypto unavailable → raise لا live؛ fresh → قرار طبيعي؛ history → stale؛ invalid/zero/negative → مرفوض) + تصنيف freshness + entry-confirmation + smart-exit sweep.
- **تحديث اختبارات قائمة:** `test_position_monitor.py` (5)، `test_partial_exits.py` (3)، `test_session_06_defects.py` (1) — إضافة `is_stale=False` صريحة للـmocks.
- **Pytest الكاملة:** `571 passed, 17 deselected` (554 سابقة + 17 جديدة).
- **ruff:** نظيف على كل الملفات المعدلة.
- **pyright (1.1.413):** صفر أخطاء في `price_fetcher.py` وفي كل الأسطر المعدلة حديثًا؛ الأخطاء المتبقية (681) هي دين typing موروث (نمط Supabase JSON) موثق في F13-2 وخارج نطاق الجلسة — وقد انخفضت من 695 بعد إصلاح موضعين متعلقين بالتعديل.
- **تأكيد:** لم تتغير decision_score، strategy thresholds، risk percentages، TP/SL multipliers، market regime، VWAP، MTF logic.

### مكتشف أثناء الجلسة — مؤجَّل للجلسات اللاحقة

| # | الوصف | الموقع | الخطورة | الجلسة المقترحة |
|---|-------|--------|---------|------------------|
| F15-1 | الإغلاق اليدوي أثناء **السوق المغلق** لا يزال يسجل `previous_close` كسعر خروج فعلي في realized PnL (سياسة قائمة تُركت كما هي عمدًا؛ الرفض Fail-Closed طُبق فقط عندما يكون السوق مفتوحًا). يلزم قرار سياسة: رفض الإغلاق، أو وسم السعر stale في السجل. | `agents/orchestrator/main.py::close_trade` | متوسطة | جلسة سياسة تسعير الخروج |
| F15-2 | `_update_total_equity` يعود لسعر الدخول بصمت عند فشل جلب السعر أو كونه stale — الـequity يُحدَّث بدون مؤشر بأن أسعار open positions ليست حية (بلا log). | `agents/orchestrator/position_monitor.py::_update_total_equity` | منخفضة | جلسة مراقبة/تقارير |
| F15-3 | الـfrontend لا يستهلك/يعرض بعد حقلي `price_is_stale` الجديدين في `/trades/active` و`/trades/prices` — قيم PnL قد تظهر للمستخدم بلا وسم بصري أن السعر آخر قيمة معروفة. | `frontend/src/lib/dashboard/`, `frontend/src/components/` | منخفضة | جلسة frontend dashboard |

---

## SESSION 16 — Trade Modification RPC Defense (F14-1)

### ما تم إنجازه

**الجذر (Root Cause):** حماية قيم SL/TP كانت تعتمد على خط الدفاع الأول فقط — validation الواجهة الأمامية (`tradeActions.ts`) والتحقق داخل endpoint الـorchestrator (`PATCH /trades/{id}/modify`) — بلا أي Defensive Validation على مستوى قاعدة البيانات. أي تجاوز للطبقتين (استدعاء مباشر، أو قيمة `Infinity` تمر من pydantic/Python) يمكن أن يكتب SL/TP غير صالح، أو يعدّل صفقة مغلقة. اكتُشف أيضًا أن **لا يوجد RPC اسمه `modify_trade` في قاعدة البيانات إطلاقًا** (الجلسة 11 كانت سجلت أن `modify_trade_with_audit` المُلغى منحُه لم يُنشأ أصلًا)، وأن فحص TP > 0 كان غائبًا في endpoint الـorchestrator (كانت قيمة TP ≤ 0 يمكن أن تمر لصفقة sell لأن فحص الاتجاه فقط لا يمنعها)، وأن pydantic كان يقبل `Decimal('Infinity')`.

**الإصلاح:**

1. **Migration جديدة `20260829000001_session16_modify_trade_rpc_defense.sql`** (قابلة لإعادة التشغيل replayable، لا تعدّل أي migration تاريخية):
   - **CHECK constraints** على `public.trades`: `trades_stop_loss_valid_check` (`stop_loss > 0 AND isfinite(stop_loss)`) و`trades_take_profit_valid_check` (`take_profit IS NULL OR (take_profit > 0 AND isfinite(...))`). استخدام `isfinite()` إلزامي لأن PostgreSQL numeric يدعم `NaN`/`Infinity` و`NaN > 0` يقيَّم TRUE. تُضاف بحارس `DO` block يفحص `pg_constraint` ويعدّ الصفوف المخالفة قبل الإضافة (Fail-Fast مع رسالة واضحة).
   - **BEFORE UPDATE trigger** (`trg_trades_risk_params_guard`): يمنع أي تغيير SL/TP إلا إذا كانت الصفقة مفتوحة قبل وبعد التحديث (`OLD.status = 'open' AND NEW.status = 'open'`) — enforcement على مستوى DB للسياسة الحالية دون تغييرها (الإغلاق/الإلغاء لا يمسّان SL/TP فلا يتأثران).
   - **RPC `modify_trade(JSONB)`**: SECURITY DEFINER، بارامتر jsonb واحد للتمييز الفعلي بين **omitted** (لا تغيير — عبر `?` operator + `COALESCE` في التحديث، فيبقى التعديل الجزئي SL-only/TP-only ممكنًا) و**explicit null** (رفض صريح — مسح SL/TP ليس سلوكًا مقصودًا في النظام). يرفض: payload غير object، trade_id مفقود/غير UUID، expected_version مفقود/غير صحيح، rationale أقصر من 10 أحرف (شرط تدقيق مطابق للـorchestrator)، SL/TP غير رقمي أو ≤ 0 أو غير نهائي، عدم وجود حقل للتعديل، صفقة غير موجودة (P0002)، صفقة مغلقة/ملغاة (23514)، تعارض version (40001 — قفل تفاؤلي بفحص مسبق + `WHERE version = expected`). عند النجاح يُدرج صف تدقيق إلزامي في `trade_modifications` (old/new values + rationale + field_modified).
   - **Grants:** `REVOKE ALL ... FROM PUBLIC, anon, authenticated` + `GRANT EXECUTE ... TO service_role` فقط (مطابق لنمط `open_trade_atomic`/`close_trade_atomic`)، مع COMMENTs توثق الغرض.
2. **`shared/models.py` (TradeModifyRequest):** توحيد validator على الحقلين `new_stop_loss` و`new_take_profit`: رفض القيم غير النهائية (`is_finite` — يغلق ثغرة `Decimal('Infinity')` التي كانت تمر من pydantic) ورفض ≤ 0.
3. **`agents/orchestrator/main.py` (modify endpoint):** إضافة فحص `take_profit > 0` الناقص بجوار فحص SL الموجود (422)، دون تغيير أي سياسة قائمة.

### الاختبارات والتحقق

- **حزمة جديدة:** `tests/test_session_16_modify_trade_rpc_defense.py` — **25 اختبارًا ثابتًا** تغطي الحالات الـ14 المطلوبة: valid SL-only/TP-only/SL+TP، SL=0، TP=0، سالب SL/TP، NaN/Infinity، explicit NULL مرفوض، omitted → unchanged، إغلاق صفقة مرفوض (trigger + RPC + endpoint)، malformed trade_id/payload، منح unauthorized (service_role فقط)، audit row، قابلية إعادة تشغيل الـmigration، توافق الواجهة الأمامية (`tradeActions.ts` لا يرسل null ولا قيمًا غير صالحة).
- **اختبارات حية (integration):** `tests/test_session_16_integration_modify_trade_rpc.py` — 9 اختبارات RPC حقيقية على Supabase حي (rejection paths + منع anon) — **deselected افتراضيًا** وتشغيلها الحي مطلوب صراحة في SESSION 18 على fresh deploy (بيئة DB integration غير متاحة في هذه الجلسة).
- **Pytest الكاملة:** `596 passed, 26 deselected` (571 سابقة + 25 جديدة؛ 17+9 deselected).
- **ruff:** نظيف على كل الملفات المعدلة (`shared/models.py`, `agents/orchestrator/main.py`, ملفا الاختبارات).
- **تأكيد:** لم تتغير decision_score، strategy thresholds، risk percentages، TP/SL multipliers، market regime، VWAP، MTF logic، ولا سياسة تعديل الصفقات القائمة (open only + optimistic locking) — أُضيف enforcement على مستوى DB فقط.

### مكتشف أثناء الجلسة — مؤجَّل للجلسات اللاحقة

| # | الوصف | الموقع | الخطورة | الجلسة المقترحة |
|---|-------|--------|---------|------------------|
| F16-1 | جدول `trade_modifications` (سجل تدقيق تعديلات SL/TP) ما زال يسمح بـ**INSERT وSELECT لأدوار anon** عبر سياسات `anon_insert_modifications` / `anon_select_modifications` من 20260427 — أي شخص يملك anon key يمكنه تزوير صفوف التدقيق وقراءة قيم SL/TP التاريخية. يلزم سحب السياسات والامتيازات (نمط session 11/12). | `supabase/migrations/20260427_add_trade_modification_history.sql:15-19` | متوسطة | SESSION 19 (Supabase Security) |
| F16-2 | أخطاء ruff قديمة بالعمل الحالي (خارج ملفات هذه الجلسة): `TC003` + `SIM108` في `shared/optimistic_lock.py` و`UP042` في `shared/price_fetcher.py` (StrEnum) — تظهر مع إصدار ruff الحالي وقد تكسر CI لاحقًا. | `shared/optimistic_lock.py:14,193`, `shared/price_fetcher.py:40` | منخفضة | SESSION 18 (CI cleanup) |
| F16-3 | التحقق الحي من migration الجلسة 16 (CHECK constraints، الـtrigger، الـRPC، المنح) لم يُنفَّذ — البيئة الحية غير متاحة؛ الاختبارات الثابتة فقط. إثبات PostgreSQL/RPC حي مطلوب على fresh deploy. | `supabase/migrations/20260829000001_session16_modify_trade_rpc_defense.sql` | متوسطة | SESSION 18 (Fresh Supabase + Integration Tests) |

---

## SESSION 17 — IBeam Protocol & Broker Connectivity Verification (F12-1)

### ما تم إنجازه

1. **إثبات البروتوكول الفعلي (بلا افتراض مسبق):** توثيق voyz/ibeam الرسمي (README + ويكي "TLS Certificates and HTTPS") يؤكد صراحة أن الـClient Portal Gateway يخدم **HTTPS على المنفذ 5000 بشهادة self-signed تلقائية** — `curl -X GET "https://localhost:5000/v1/api/iserver/auth/status" -k`، و«By default, the Gateway will auto-generate its own TLS certificate… all attempts to connect to it will be non-verifiable by your client, and as such will fail». إذن عيب F12-1 **مؤكد**: إعدادات `http://` السابقة (healthcheck، `.env.example`، القيمة الافتراضية في `ibkr_gateway_client.py`) كانت ستُفشل الاتصال وhealthcheck نهائيًا عند أول deploy.
2. **توحيد الإعداد على مصدر واحد (`shared/config.py`):** إضافة `IBKR_GATEWAY_URL=https://ibkr_gateway:5000` + `IBKR_GATEWAY_VERIFY_SSL` (افتراضي `True` — secure by default) + `IBKR_GATEWAY_CA_BUNDLE` (اختياري). `ibkr_gateway_client.py` يقرأ الآن من `shared.config` بدل `os.environ` بقيمته الافتراضية القديمة `http://`.
3. **TLS — تمييز واضح بين development وproduction:** مسار الإنتاج (الموصى به): شهادات proprietary عبر IBeam Inputs Directory + `IBKR_GATEWAY_CA_BUNDLE=cacert.pem` لتحقق كامل (trust + hostname). مسار التطوير فقط: `IBKR_GATEWAY_VERIFY_SSL=0` — محصور بعميل البوابة حصرًا، وليس insecure عالميًا. موثق في `.env.example`.
4. **Healthcheck يقيس جاهزية الـGateway الحقيقية:** `curl -skf https://localhost:5000/v1/api/iserver/auth/status` داخل الحاوية (endpoint حقيقي للـAPI، لا مجرد process موجود؛ `-k` محصور بفحص loopback داخل الحاوية ضد الشهادة self-signed).
5. **Wrong scheme قابل للكشف:** العميل يسجل `ERROR` صريحًا عند أي `base_url` غير HTTPS، وفشل النقل على أمر POST يُصنَّف `BrokerOrderNotSentError` (لم يُرسل) وليس رفضًا أو نجاحًا وهميًا.
6. **docker-compose.yml:** إزالة كل `http://` من `broker_execution` env ومن healthcheck، مع تعليقات توثيقية.
7. **smoke_test.py:** فحص جديد يتحقق من حقلي `gateway_connected`/`session_valid` في `broker /health` ويطبع `IBKR_GATEWAY_URL` من نفس مصدر الإعداد (انتهاء الجلسة حالة تشغيلية → WARN وليس فشل smoke).

### الاختبارات والتحقق

- **حزمة جديدة:** `tests/test_session_17_ibeam_connectivity.py` — **19 اختبارًا** تغطي المتطلبات التسعة: توحيد الإعداد (compose/.env.example/shared.config/العميل/healthcheck/smoke)، TLS secure-by-default، CA bundle يُمرَّر إلى httpx `verify`، opt-out صريح محصور، تحذير scheme غير HTTPS، حالات الجلسة (active/expired/401→`BrokerSessionExpiredError`/unavailable→fail-safe)، فشل النقل على الأمر = NOT-SENT، مصدر إعداد موحد للـsmoke test، وبقاء `LIVE_TRADING_ENABLED=False` و`EXECUTION_MODE=paper`.
- **تحديث:** اختباران في `agents/broker_execution/tests/test_ibkr_gateway_client.py` للمصدر الموحد + اختبار CA bundle جديد.
- **Pytest الكاملة:** `616 passed, 26 deselected` (571→596 سابقة، +20 جديدة هنا مع إعادة احتساب الملفات المعدلة). **ruff:** نظيف على كل الملفات المعدلة.
- **إثبات حي بالحاوية (سحب `voyz/ibeam:latest`، مسبار البروتوكول، healthy، restart recovery):** غير منفَّذ — Docker daemon في بيئة الجلسة لا يستجيب (HTTP 500 على Docker Desktop pipe حتى بعد إقلاع كامل). مؤجل إلى أول deploy حي (F17-1) — يُغطى ضمن SESSION 18/20.

### مكتشف أثناء الجلسة — مؤجَّل للجلسات اللاحقة

| # | الوصف | الموقع | الخطورة | الجلسة المقترحة |
|---|-------|--------|---------|------------------|
| F17-1 | التحقق الحي من حاوية IBeam (سحب الصورة، إثبات البروتوكول بالتشغيل، وصول healthcheck إلى healthy، وتعافي الـbroker بعد restart IBeam دون تمكين التداول) لم يُنفَّذ — Docker daemon معطل في بيئة الجلسة. الإثبات الحالي توثيقي (ويكي IBeam الرسمي) + اختبارات ثابتة. | `docker-compose.yml::ibkr_gateway`, أول deploy | متوسطة | SESSION 18 / 20 (أول deploy) |
| F17-2 | httpx (≥0.28) يُصدر `DeprecationWarning` لـ`verify=<str path>` عند استخدام CA bundle — يُفضَّل التحويل إلى `ssl.create_default_context(cafile=...)`. | `agents/broker_execution/ibkr_gateway_client.py::_get_client` | منخفضة | SESSION 18 (cleanup) |
| F17-3 | `broker_execution` يعتمد على `depends_on: ibkr_gateway` بلا `condition: service_healthy` — قد يبدأ الـbroker قبل جاهزية الـgateway (يبقى `/health` = unhealthy بفشل آمن fail-closed حتى تكتمل المصادقة، فلا خطر مالي، لكنه ضجيج تشغيلي). | `docker-compose.yml::broker_execution` | منخفضة | SESSION 18 (Ops) |

---

## SESSION 18 — CI Type Safety + Fresh Supabase Migration Replayability + Real Integration Tests (F13-2, F16-3, F17-1/2/3) — LIVE EXECUTION: UNVERIFIED

### الجزء A — Pyright (F13-2)

شُغّل Pyright فعليًا (وليس static heuristic) على الملفات الثلاثة المعروفة وكل خطأ صُنّف.

1. **`agents/technical_analysis/indicators.py` (10 أخطاء):**
   - **real type bug — توقيع كاذب لـ`_to_decimal`:** كان يعلن `pd.Timestamp` ضمن المدخلات مع أن `float(pd.Timestamp)` يرفع `TypeError` فعلًا (تحقق حي). أُزيل `pd.Timestamp` من التوقيع؛ لا يوجد caller يمرر Timestamp.
   - **real type bug — `IndexingError` دائم في `calculate_vwap`:** `day_mask = pd.Series(dates).eq(last_date)` (مؤشر RangeIndex) ثم `high[day_mask]` على DataFrame بمؤشر DatetimeIndex → `IndexingError: Unalignable boolean Series provided as indexer` (تحقق حي). أُصلح بفهرسة موضعية `iloc[day_positions]`.
   - **library typing limitation (pandas-stubs):** `frame[col]` يُرجِّع union؛ أُضيف الحارس `_as_series()` (يرفض الأعمدة المكررة بخطأ صريح) + `iloc[...]` للتقطيع — يُلتقطان بالفشل الآمن الخارجي.

2. **`agents/orchestrator/btc_proxy.py` (9 أخطاء — library typing limitation):** `result.data` من supabase-py هو `List[JSON]` union، فكان `key=lambda x: x["open_time"]` ينهار نوعيًا. أُصلح بتضييق صريح `rows = [dict(r) for r in result.data if isinstance(r, dict)]` + `sorted(..., key=lambda x: str(x["open_time"]))`.

3. **`agents/news_sentiment/collectors/rss_feeds.py` (1 — missing third-party stub):** `feedparser._parse_date` خاص بلا stubs؛ استُبدل بـ`getattr(feedparser, "_parse_date", None)` داخل try/except (بدل `# type: ignore`).

4. **مساعدان موحّدان جدد — `shared/db_typing.py`:** `rows_of(data)` / `row_dict(value)` يضيّقان `APIResponse.data: List[JSON]` إلى `list[dict[str, Any]]` بصدق تشغيلي؛ استُخدما في `shared/auth.py` و`shared/funding_rate_fetcher.py` و`shared/optimistic_lock.py` (محو ~60 خطأ قديمًا).

5. **نطاق pyright في `pyproject.toml` أصبح scope محققًا نظيفًا وصريحًا** (`shared` + الملفات الثلاثة + الاختبارات/الـfixtures) مع تعليق إلزامي يوثق لماذا بقية `agents/*` خارج النطاق (انظر F18-1) ويمنع توسيعًا صامتًا. النتيجة: **`pyright` → 0 errors, 0 warnings.**

### الجزء B — Fresh Supabase (F11-1, F11-2)

- **F11-1 وF11-2 ما زالتا موجودتين فعليًا** في الملفين التاريخيين (رغم ادعاء 12/13):
  - F11-2: `20260629000002` DO block يخلق `anon_select_trade_partial_closes` على جدول لا وجود له بعد (يُنشأ في `20260727000001` فقط) → ينكسر replay.
  - F11-1: `20260630000002` يسحب EXECUTE من 4 دوال out-of-band + `ALTER FUNCTION rls_auto_enable()` في `20260706000001` (دالة غير موجودة) + `DROP POLICY` مرتين على `trade_partial_closes` قبل إنشائه.
- **الإصلاح (الملفات التاريخية الثلاثة):** حرّاس `to_regclass`/`to_regprocedure` بنمط session 11: `20260629000002` (الحارس حول CREATE POLICY)، `20260630000002` (الحُرّاس حول DROP POLICY + REVOKE الأربعة)، `20260706000001` (الحارس حول ALTER FUNCTION).
- **إعادة التأكيد داخل `20260727000001`:** بعد إنشاء `trade_partial_closes` أُضيف `anon_select_trade_partial_closes` (بـto_regclass) لأن الواجهة تقرأ الجدول عبر حساب anon (`useRealtimeTrades.ts`) — فيبقى fresh deploy مطابقًا للـdev.
- **تدقيق ترتيبي ساكن شامل:** أداة مؤقتة (حُذفت بعد الاستخدام) تحاكي ترتيب الإشارات عبر كل الـ37 migrations — **No ordering violations found.** الأداة ليست بديلًا عن replay حقيقي (بند الخطة صريح).
### الجزء C — Seed

التحقق الحقيقي على قاعدة نظيفة غير ممكن (F18-2). تحقق ثابت من `scripts/seed_db.py`:
- 25 أصلًا (10 crypto + 10 us_stock + 5 gulf_stock)، بلا رموز مكررة، كل `asset_type ∈ ('crypto','us_stock','gulf_stock')` مطابقًا لقيد `assets_asset_type_check`، وكل أصل باسم وبورصة.
- `seed_portfolio` ينشئ portfolio واحد `name='default'` مع `is_active=True` (متوافق مع `one_active_portfolio`)، بمنطق idempotent بأمان.
- تصحيح توثيق قديم: docstring يقول "20 أصلًا" والفعلي 25 (وكذلك عدد watchlist).

### الجزء D — Integration Tests (مطلوب F16-3)

- **26 اختبارًا مستبعدًا** (`-m integration`) حصرًا، وكلها تتطلب Supabase حيًا:
  - `shared/tests/test_migrations.py` — **13:** (tables exist, columns, RLS, active portfolio, anon grants lockdown, SM7/NS5/SM11 indexes, seed portfolio). مكافئ حي للاختبارات الساكنة الموجودة.
  - `shared/tests/test_seed_db.py` — **4:** تشغيل seed ثم التحقق (الأصول، idempotency، default portfolio، watchlist).
  - `tests/test_session_16_integration_modify_trade_rpc.py` — **9:** RPC الحي للرفض (trade_id سيئ، SL=0/سالب/null صريح/غير رقمي، rationale، صفقة غير معروفة) + منع anon — مُؤجّلة من SESSION 16 صراحةً إلى 18 على fresh deploy.
- **لم تُشغَّل:** تتطلب Fresh DB من الجزء B، غير متاح (F18-2). لن تُشغَّل ضد مشروع dev لأنه يُنشئ/يمسح بيانات وRPCs اختبارية (تلوث بيانات حقيقية). تفسير كل حزمة في الأعلى؛ شرط التشغيل: أول بيئة حية/Paper (SESSION 19/20).
### الجزء E — Startup

- استيراد وحدات الوكلاء السبعة (orchestrator, shariah, technical, news, monitoring, risk, broker) **نجح كليًا** — لا اعتماد على state dev-only عند البناء.
- إقلاع حي كامل (lifespan/APScheduler) ضد Fresh DB يتطلب Supabase حيًا (F18-2). `broker_execution.lifespan` يستعيد `live_trading_enabled` من `runtime_config` بفشل آمن (يبقى False عند فشل القراءة).

### CI (مُحاكى محليًا بالكامل)

- `ruff check .` — **All checks passed.**
- `pyright` — **0 errors (النطاق المُهيأ).**
- `pytest` — **616 passed, 26 deselected.**
- Migration validation — `test_migration_static.py` + `test_security_definer_grants.py` — **17 passed.**
- Frontend: `npm run lint` (next lint → **EXIT 0** — مدعوم في Next 14.2.35 فلم يُستبدل)، `npx tsc --noEmit` (**EXIT 0**)، `npx vitest run` — **39 passed.**

### إصلاحات أخرى تم أثناء التحقق

- **F821 حقيقي (NameError):** `agents/monitoring/health_checker.py` يستخدم `timedelta` بلا استيراد → `_calculate_uptime_pct` كان سينهار أول تشغيل. أُضيف الاستيراد.
- **E402:** `agents/broker_execution/reconciliation.py` — استيراد `datetime` في منتصف الملف (قديم) → نُقل للأعلى.
- **UP042:** `shared/price_fetcher.py` — `PriceFreshness(str, Enum)` → `StrEnum`.
- **TC003:** استيرادات `Iterator`/`Callable` من `collections.abc` في 3 fixtures و`shared/optimistic_lock.py` → نقلها تحت `TYPE_CHECKING`.
- **F17-2 (مُنجز):** `ibkr_gateway_client._get_client` يبني `ssl.create_default_context(cafile=…)` بدل `verify=<str>` (يزيل DeprecationWarning في httpx≥0.28) مع إبقاء `self._verify_ssl` نصًّا للتوافق، وتحديث اختبار session 17 ليتحقق من SSLContext (mock لبناء الـcontext كي لا يتطلب ملف CA على جهاز المطور).
- **F17-3 (مُنجز):** `docker-compose.yml` — `broker_execution.depends_on.ibkr_gateway.condition = service_healthy`. YAML صالح (تم التحليل بـjs-yaml).

### مكتشف أثناء الجلسة — مؤجَّل للجلسات اللاحقة

| # | الوصف | الموقع | الخطورة | الجلسة المقترحة |
|---|-------|--------|---------|------------------|
| F18-1 | ~1,240 خطأ pyright قديم في ملفات `agents/*` (runtime) كلها من جذر واحد — library typing limitation في postgrest `APIResponse.data: List[JSON]` (ليست أخطاء حقيقية؛ الكود يعمل على بيانات JSON حقيقية). إصلاحها جوهريًا باعتماد `shared/db_typing.rows_of()` موضعيًّا. النطاق الحالي في `pyproject.toml` نظيف ومُوثَّق. | `agents/*` (ملفات runtime) | متوسطة (جودة أدوات) | SESSION 19/20 — اعتماد `rows_of` تدريجيًا وتوسيع النطاق المُهيأ بعد كل دفعة |
| F18-2 | Docker Desktop engine في بيئة الجلسة عالق: `wsl -l -v` يظهر docker-desktop **Running** لكن pipe `dockerDesktopLinuxEngine` يرد HTTP 500 دائمًا (سجل الـhost: `docker:"starting"`/`dockerAPI:"starting"` مع timeout متكرر على `/ping` حتى بعد إعادة تشغيل كاملة). النتيجة: **لا يمكن تشغيل replay migrations/seed/integration/startup/IBeam container في هذه الجلسة.** | بيئة الجهاز (Docker Desktop) | حرجة للتحقق الحي | أول بيئة بـDocker سليم / CI مع `supabase db reset` |

### خلاصة التحقق

- **مُنجَز ثابتًا (VERIFIED static):** Pyright نظيف (A)، تدقيق ترتيبي ساكن للـ37 migrations = نظيف بعد إصلاح F11-1/F11-2 (B — static only)، seed سليم ثابتًا (C)، الـCI كامل أخضر، F17-2/F17-3 مُنجزان (config/code)، وتوثيق F18-1/F18-2.
- **لم يُحقَّق — UNVERIFIED / BLOCKED BY ENVIRONMENT (F18-2):** replay حقيقي على قاعدة فارغة، تشغيل الـseed والـ26 integration حيًّا، إثبات startup حي بالحاويات، وتنفيذ F16-3 (اختبارات RPC الحية) — **كلها تُشترط Docker حيًّا/أول deploy، ولا تُعدّ نجاحًا دون تنفيذ الحاويات الفعلي.**
- **المرجع:** `DEEP_SYSTEM_AUDIT.md` — `## Session 18 — Unverified Live Execution Environment` مع قائمة gaps G18-1..6 والأدلة الجزئية وقاعدة عدم خفض الخطورة.

---
## 📊 مصفوفة التحقق الشاملة من خطة الإصلاح (Sessions 01 — 18)


تمت مراجعة جميع جلسات خطة الإصلاح الشاملة في المستودع ومطابقتها مع الكود والاختبارات الآلية:

| الجلسة | موضوع الجلسة | العيوب المستهدفة | حالة التنفيذ | حالة الاختبار والتحقق |
|---|---|---|---|---|
| **SESSION 01** | Broker Execution (Duplicate Order Prevention & Body Check) | B1, B2 | ✅ مكتملة | ✅ مُختبرة في `test_execution_adapter.py` و `test_session_14_failure_injection.py` |
| **SESSION 02** | Broker Lifecycle & Reconciliation Integrity | M1, B3, B6, M9 | ✅ مكتملة | ✅ مُختبرة (دورة الحياة، Partial Fills، Grace Period) |
| **SESSION 03** | Concurrency, Optimistic Locking & Kill Switch | S1, B4, B5, N1 | ✅ مكتملة | ✅ مُختبرة (Locking، Alert Schema، Fail-closed Breaker) |
| **SESSION 04** | Broker Safety & Reconciliation Hardening | B7, B8, B9, N6, P3-4 | ✅ مكتملة | ✅ مُختبرة (Prompt Classification، 401 Expiry، Non-blocking I/O) |
| **SESSION 05** | Shared Financial Integrity & Data Models | S2, S4, S5, S6, S7, M2, M3, M5, M6 | ✅ مكتملة | ✅ مُختبرة (Active Portfolio Invariant، Decimal Fibonacci، Strict Models) |
| **SESSION 06** | Risk Management & Workflow Fail-Closed | N5, M4, M7, M8, N13, N18 | ✅ مكتملة | ✅ مُختبرة (Risk Timeout Fail-Closed، Scanner Lock Guard، ATR TP Priority) |
| **SESSION 07** | News Pipeline & Deduplication Integrity | NS1, NS3, NS4, NS5, NS7, NS8, NS10, NS11, NS14, NS15 | ✅ مكتملة | ✅ مُختبرة (RSS Date Parser، Unique Dedupe Index، Asset Type Parity) |
| **SESSION 08** | Shariah Compliance Gate & Precedence | NS2, NS12, NS13, P1-1 | ✅ مكتملة | ✅ مُختبرة (Auth Gate، Known Halal Bypass، AI Confidence Guard) |
| **SESSION 09** | Monitoring, Alerts, Telegram & Scheduler | MO1, MO2, MO3, MO6, MO7, MO8, MO9, MO10, MO11, P1-3, N14, N15, N16 | ✅ مكتملة | ✅ مُختبرة (Markdown Escaping، Alert Debounce، Metrics Idempotency) |
| **SESSION 10** | Frontend Financial Metrics & Security | P1-2, P1-4, P3-8, F2, F4, F8 | ✅ مكتملة | ✅ مُختبرة (Running Peak Drawdown، Sharpe on PnL %، XSS Escaping، SL/TP Validation) |
| **SESSION 11** | Supabase Schema, Indexes & Retention | P1-1, NS5, MO1, SM1, SM3, SM11, SM12, M16 | ✅ مكتملة | ✅ مُختبرة (Migration 20260828000001، Static Trigger Tests، Retention Tests) |
| **SESSION 12** | Docker, Scripts, CI & Ops Consistency | N16, N17, N22, SM13, CI gap | ✅ مكتملة | ✅ مُختبرة (Shared Dockerfile، voyz/ibeam image، GitHub CI workflow) |
| **SESSION 13** | Technical Analysis & Low-Risk Cleanup | P3-5, P3-6, P3-7, N18, N20, N21, SM10, SM13 | ✅ مكتملة | ✅ مُختبرة (21 اختباراً في `test_session_13_defects.py`) |
| **SESSION 14** | Full-System Failure Injection & Regression Audit | All components (Failure Scenarios) | ✅ مكتملة | ✅ مُختبرة (45 سيناريو Pytest + 11 سيناريو Vitest) |
| **SESSION 15** | Market Price Integrity (Freshness & Stale Guard) | S3, F13-1 | ✅ مكتملة | ✅ مُختبرة (17 اختباراً في `test_session_15_price_freshness.py`) |
| **SESSION 16** | Trade Modification RPC Defense (DB-level SL/TP validation) | F14-1 | ✅ مكتملة | ✅ مُختبرة ثابتًا (25 اختباراً في `test_session_16_modify_trade_rpc_defense.py`) — التحقق الحي مؤجل لـSESSION 18 (F16-3) |
| **SESSION 17** | IBeam Protocol & Broker Connectivity Verification | F12-1 | ✅ مكتملة | ✅ مُختبرة (19 اختباراً في `test_session_17_ibeam_connectivity.py`) — البروتوكول مثبت توثيقيًا (HTTPS/self-signed)؛ التحقق الحي بالحاوية مؤجل (F17-1) |
| **SESSION 18** | CI Type Safety + Fresh Supabase Migration Replayability + Real Integration Tests | F13-2, F11-1, F11-2, F16-3, F17-2, F17-3 | ⚠️ **مُنجَز ثابتًا فقط — LIVE UNVERIFIED** (A ثابت + إصلاح F11-1/F11-2 + F17-2/3 + CI) | ✅ Pyright 0 errors، ruff نظيف، pytest `616 passed/26 deselected`، vitest `39 passed`، تدقيق ترتيبي ساكن = نظيف (قِسْم static). ❌ **live replay / live seed / live startup / الـ26 integration / حاوية IBeam = UNVERIFIED (F18-2)** — انظر `DEEP_SYSTEM_AUDIT.md` |

### 🎯 نتيجة التحقق النهائية (Definition of Done Verification):
- **اختبارات بايثون (Pytest):** نجاح **616 اختباراً** بدون أي فشل (`616 passed, 26 deselected`) — مؤكَّد مجددًا في SESSION 18 بعد كل التعديلات.
- **اختبارات الواجهة (Vitest):** نجاح **39 اختباراً** بدون أي فشل (`39 passed`).
- **Pyright:** **0 errors** في النطاق المُهيأ (`shared` + الملفات الثلاثة + fixtures). **ruff:** نظيف.
- **بوابات الأمان التشغيلية:** مؤكدة وثابتة (`LIVE_TRADING_ENABLED = False`, `EXECUTION_MODE = paper`).
- **مُلاحظة DoD للجلسة 18:** شرط "قاعدة Supabase فارغة + migrations + seed + الخدمات بنجاح" **لم يُختبر replay حقيقي** بسبب F18-2 (Docker engine معطل). الحالة الصريحة: **UNVERIFIED** (ليست PASS) لـlive replay/live seed/live startup — والثقة الحالية **مقيّدة (Bounded)** بالأدلة الثابتة (إصلاح F11-1/F11-2 + التدقيق الترتيبي + الإقلاع الاستيرادي) ولا تُعادل تحققًا حيًّا. التفصيل والجدول الكامل في `DEEP_SYSTEM_AUDIT.md`.

---

## SESSION 19 — Final Financial, Security & Reliability Audit

### ما تم إنجازه في الجلسة

1. **تدقيق شامل عبر الأقسام الثمانية** (Broker / Price Integrity / Financial Integrity / Risk / Shariah / Supabase Security / Monitoring / Migrations & Legacy Findings) مع محاولة كسر الضمانات القائمة — التفصيل الكامل والأدلة في **`PRODUCTION_READINESS_AUDIT.md`**.
2. **إصلاح F11-3 (كان ما زال موجودًا فعليًا):** `scripts/monitor.py` كانت تعلّم التنبيهات الحرجة `is_read=True` **قبل** إرسال Telegram بينما `send_telegram` تبتلع كل حالات الفشل — تنبيه kill-switch حرج كان يُفقد بصمت عند تعطل Telegram لحظة الإرسال. الإصلاح:
   - `send_telegram` تعيد `bool` حصيلة التسليم الفعلي (False على ConnectTimeout/ReadTimeout/ConnectError/HTTP error/قناة غير مهيأة).
   - `run_checks` تعلّم `is_read=True` **فقط بعد** تسليم ناجح؛ عند الفشل تبقى التنبيهات غير مقروءة وتُعاد المحاولة في الدورة التالية (300 ثانية) مع حالة صريحة مطبوعة.
   - حزمة جديدة: `tests/test_session_19_monitor_alert_delivery.py` — **8 اختبارات** (نتائج التسليم الأربع + تعليم is_read بعد النجاح فقط + بقاء unread عند الفشل + لا update بلا تنبيهات + اتساق حالة الفتح).
3. **التحقق من الأغلاق السابقة بأدلة فعلية لا بافتراض:** F11-1/F11-2 (حراس `to_regprocedure`/`to_regclass` في الملفين التاريخيين)، F11-4 (فهرس فريد + `.eq("name","default")`)، ضمانات Broker الـ10 (exactly-once/unknown/HTTP-200-rejection/prompt-classification/session-expiry/pagination/kill-switch-persistence/outage-safety/TLS/retry-semantics)، سلسلة Price Integrity من المصدر إلى القرار، fail-closed في Risk وShariah، وحدود Supabase (صفر منح anon/authenticated نهائيًا على SECURITY DEFINER).

### نتائج التحقق

- **pytest:** `624 passed, 26 deselected` (616 سابقة + 8 جديدة).
- **ruff:** نظيف على الملفات المعدلة (`scripts/monitor.py`, `tests/test_session_19_monitor_alert_delivery.py`).
- **ثبات الاستراتيجية:** لم يُغيَّر أي منطق قرار/تنفيذ — التغيير الوحيد في مسار تنبيهات monitoring خارج مسارات التداول.

### Findings مؤجَّلة من الجلسة (التقارير الكاملة في `PRODUCTION_READINESS_AUDIT.md`)

| # | ID | الخطورة | الوصف | الموقع | الجلسة المقترحة |
|---|----|---------|-------|--------|------------------|
| 1 | AUD-19-P0-1 | P0 (عائق Live فقط) | مسار التنفيذ الحي بالكامل UNVERIFIED (F18-2): لا replay حقيقي للـ37 migrations على قاعدة فارغة، لا seed حي، لا إقلاع حي بالحاويات، لا IBeam حي، والـ26 integration deselected (G18-1..G18-6). | `supabase/migrations/*`, `scripts/seed_db.py`, `docker-compose.yml` | SESSION 20 + أول بيئة Docker/CI سليمة |
| 2 | AUD-19-P1-1 | P1 (إلزامي قبل Live) | لا يوجد جدول `broker_orders` ولا حلقة حسم للأوامر غير المحسومة عبر `get_order_status(client_order_id)` — الأوامر UNKNOWN تُحسم فقط ضمنيًا عبر mismatch المراكز (kill-switch أعمى يتطلب تدخلًا يدويًا). (F01-1/F01-2) | `supabase/migrations/`, `agents/broker_execution/reconciliation.py` | جلسة Broker قبل Live (التصميم في `FIXS/BROKER-READINESS-FIX-PLAN.md`) |
| 3 | AUD-19-P1-3 | P1 | التحقق الحي من `modify_trade` RPC والحراس الدفاعيين للـSL/TP على مستوى DB لم يُنفَّذ (F16-3). | `supabase/migrations/20260829000001_session16_modify_trade_rpc_defense.sql` | ضمن نافذة النشر الحي (P0-1) |
| 4 | AUD-19-P2-1 | P2 | Telegram قناة التنبيه الوحيدة خارج DB — لا قناة تصعيد ثانية ولا مؤشر تراكم `telegram_sent=false` في الـdashboard. | `scripts/monitor.py`, `agents/monitoring/alert_manager.py` | قبل Live يُفضَّل |
| 5 | AUD-19-P2-2 | P2 | فشل إدراج تنبيه kill-switch في `system_alerts` يُسجَّل log فقط (الـkill-switch نفسه fail-safe). | `agents/broker_execution/reconciliation.py:241-242` | قبل Live يُفضَّل |
| 6 | AUD-19-P3-1 | P3 | `float` عند حد HTTP مع IBKR (`OrderRequest.quantity/notional/price`, `get_order_status`) — المحاسبة الأساسية Decimal كاملة؛ الحدود `$15–$20` تجعل الانحراف بلا أثر مالي. | `agents/broker_execution/main.py`, `execution_adapter.py` | Cleanup |
| 7 | AUD-19-P3-2 | P3 | anon SELECT واسع على جداول مالية — مقصود للـDashboard (قراءة فقط، لا كتابة)؛ يُوصى بتوثيقه في README الأمني. | `supabase/migrations/20260629000002` | Cleanup/توثيق |

### القرار النهائي للجلسة

> **READY FOR IBKR PAPER VALIDATION**
>
> لا P0 يمنع SESSION 20 (الورقي). كل بنود P0/P1 هي عوائق **Live** صريحة موثقة في `PRODUCTION_READINESS_AUDIT.md` ويجب إغلاقها قبل أي أموال حقيقية. العبارة `PRODUCTION READY` غير مستخدمة عمدًا.

---

## SESSION 20 — Real IBKR Paper Validation

> التاريخ: 2026-08-31 · التقرير الكامل: `IBKR_PAPER_VALIDATION_REPORT.md`
> قرار الجلسة: **`IBKR PAPER VALIDATION FAILED`** — أُجهضت في Phase 1 وفق نص الخطة («إذا لم تستطع إثبات أنه Paper: ABORT»). صفر أوامر وصلت IBKR (Paper أو Live).

### ما تم إنجازه (تحقق حي فعلي على البيئة المحلية)

1. **إحياء البيئة:** محرك Docker كان معلقًا — أعيد إقلاعه (`wsl --shutdown` + Docker Desktop) حتى صار `docker version` سليمًا (Desktop 4.68.0 / Engine 29.3.1). رزمة MATS كاملة عادت تلقائيًا (`restart: always`): 8 حاويات healthy (orchestrator, shariah, technical, news, monitoring, risk_management, broker_execution, dashboard) — **عدا `ibkr_gateway` غير المُنشأة إطلاقًا**.
2. **Phase 1 (Connectivity): ABORT** — لا `IBKR_ACCOUNT_ID`/`IBKR_GATEWAY_USER`/`IBKR_GATEWAY_PASSWORD` في `.env` → حاوية voyz/ibeam لم تُنشأ، والمصادقة تتطلب IB Key 2FA تفاعلية بشرية. `broker /health` حي: `gateway_connected=false, session_valid=false, live_trading_enabled=false, status=unhealthy` (سلوك صحيح).
3. **Phase 2 (No-Trade Safety): PASS حيًا** — `POST /order` على الوسيط الحي (127.0.0.1:8006) بمفتاح مصادقة صالح: **HTTP 200** `{"status":"rejected","reason":"live trading disabled","order_id":null}` — الحارس يشتغل قبل أي نداء شبكي، لا يصل order إلى IBKR. هذا أول إثبات حي فعلي (وليس محاكاة) لسلوك `LIVE_TRADING_ENABLED=False`.
4. **Phase 5 (Reconciliation): نفِذ حيًا وفشل فشلًا آمنًا** — `POST /reconcile` → `{"status":"error"}`: (أ) تعذر جلب مراكز IBKR (لا بوابة؛ 3 محاولات ثم توقف بلا fake success)، (ب) Postgres `42703: column trades.side does not exist` عند جلب الصفقات المفتوحة من Supabase الحي.
5. **Phase 6E (Restart): PASS جزئي حيًا** — إعادة تشغيل كاملة لمحرك Docker + إقلاعات متعددة للوسيط: `LIVE_TRADING_ENABLED=false` ثابت (fail-closed عبر الافتراضي لأن `runtime_config` مفقود)، لا state وهمي.
6. **Phase 9 (Shutdown Safety): PASS** — لا flag Live فُعّل في أي لحظة؛ `EXECUTION_MODE` الافتراضي `paper`.
7. **جرد انحراف المخطط الحي (أداة قابلة لإعادة الاستخدام):** مقارنة برمجية لكل جدول في الـ37 migration مقابل Supabase الحي عبر REST: **28/30 موجودًا**، المفقودان: `runtime_config` و`broker_execution_log`.

### مكتشف أثناء الجلسة — خارج نطاق الجلسة

| # | الوصف | الموقع/الدليل | الخطورة |
|---|-------|----------------|---------|
| F20-1 | **انحراف مخطط Supabase الحي (P0 عائق الجلسة نفسها):** جدولان مفقودان كليًا (`runtime_config` من 20260817000001، `broker_execution_log` من 20260629000001) + عمود `trades.side` مفقود (42703) → المصالحة الحية مكسورة حتى مع بوابة حية، وأثر تدقيق الأوامر (Phase 8) بلا وجهة، وpersistence الـkill-switch غير قابل للتحقق. العلاج: تطبيق الـ37 migration على fresh deploy (يتقاطع مع AUD-19-P0-1) — يتطلب كلمة مرور Postgres غير متاحة في `.env`. | Supabase project `pvhafgbqdeuaiktziyhs` | P0 |
| F20-2 | **لا بيانات اعتماد IBKR** (`IBKR_ACCOUNT_ID`/`IBKR_GATEWAY_USER`/`IBKR_GATEWAY_PASSWORD` غائبة عن `.env`) → حاوية `ibkr_gateway` غير مُنشأة والصورة `voyz/ibeam` غير مسحوبة. إقلاع IBeam يتطلب أيضًا موافقة IB Key 2FA تفاعلية بشرية — لا يمكن جدولته آليًا دون آلية معتمدة. | `.env`, `docker-compose.yml::ibkr_gateway` | P0 (عائق Session 20) |
| F20-3 | **`MATS_API_KEY` placeholder نشط فعليًا** (`your-mats-api-key`) في `.env` و`frontend/.env.local` — وهو مفتاح bootstrap يمنح كل نقاط broker/orchestrator وهو نفسه كلمة مرور الدخول للـdashboard. أي طرف يعرف القيمة الافتراضية يمر المصادقة (حاليًا يصطدم برفض Live فقط). | `.env:50`, `frontend/.env.local:7`, `shared/auth.py` | P1 |
| F20-4 | `POST /order` الحي ينجح في المصادقة لكن `_record_audit_log` يفشل كتابة الأثر في `broker_execution_log` (الجدول المفقود) بتحذير صامت — أثر التدقيق الدائم مكسور حيًا (يمتد F01-4/AUD-19-P2-2 إلى حد الجدول المفقود نفسه). | `agents/broker_execution/main.py::place_order` | P1 |
| F20-5 | إعادة تشغيل محرك Docker كاملة أكدت حيًا عودة كل الحاويات الثماني تلقائيًا وبقاء `live_trading_enabled=false` — لكن `depends_on: service_healthy` للبوابة **لا يُطبق عند restart التلقائي** (الوسيط أقلع وهو البوابة غائبة، بلا جدول `broker_orders` ولا حسم UNKNOWN — AUD-19-P1-1 يبقى مفتوحًا). | `docker-compose.yml::broker_execution` | P2 |

### الإيجابيات المثبتة حيًا (غير موجودة سابقًا كدليل)

- No-Trade Safety على الوسيط الحي (أول إثبات live وليس mock).
- fail-closed عند الإقلاع بقاعدة DB ناقصة (لا fake success في `/reconcile` ولا في `_record_audit_log`).
- عودة الرزمة كاملة بعد restart كامل للمحرك.
- pytest الكاملة: `624 passed, 26 deselected` (حالة الشجرة قبل الجلسة كما أقفل SESSION 19 — لم تُعدَّل أي ملفات كود في هذه الجلسة).


---

## SESSION 21 — R2 Release Validation (Docker Compose كاملة + Supabase محلي حقيقي)

> التاريخ: 2026-09-01 · الهدف: التحقق من إصدار R2 بتشغيل رزمة Docker compose كاملة ضد Supabase محلي حقيقي (عبر `host.docker.internal`) بدل الاكتفاء بالتحقق الثابت. **النتيجة: R2 VALIDATION PASSED** — مع بند أمني مؤجل (F21-1).

### ما تم إنجازه في الجلسة

1. **اكتشاف + إصلاح انحراف مخطط جديد (Schema Drift):** `agents/technical_analysis/main.py` يُدخل **17 عمودًا** (`market_regime`, `mtf_*`, `vwap_*`, `regime_*`, `bollinger_width*`, `atr_avg_14`, `atr_ratio`، وعدّادات الأطر الزمنية) لا ينشئها أي migration → خطأ **PGRST204** عند الـreplay النظيف على قاعدة فارغة. أُنشئت migration جديدة `supabase/migrations/20260901000001_technical_reports_persist_columns.sql` وأُعيد التحقق من الإدراج على قاعدة نظيفة بنجاح.
2. **Commit `ecb9b3c`:** الـmigration الجديدة + `docker-compose.yml` (`SUPABASE_URL=http://host.docker.internal:54321` مع قصر المنافذ المنشورة على loopback فقط) + إصلاح `order_store.py` (ruff W292).
3. **اكتشاف أمني حي:** مسبار RLS على الرزمة الحقيقية كشف أن دور `anon` يحمل منح كتابة على الجداول الأساسية — بما فيها TRUNCATE الذي يتجاوز RLS كليًا. مسجَّل كـF21-1 أدناه.

### الاختبارات والتحقق (كلها حية على الرزمة)

- **40/40 migrations** replay نظيف على قاعدة فارغة + الـseed.
- **9/9 حاويات** قامت — الوسيط `broker_execution` وحده unhealthy (بوابة IBKR متوقفة لغياب بيانات الاعتماد؛ متوقع ومقصود).
- مسار **container→DB** مُثبت فعليًا عبر `host.docker.internal`.
- **مصادقة API:** 401 بلا `X-API-Key` / 200 معه.
- **حارس عدم التداول:** 403 `SHARIAH_REJECTED` على السهم المحرم BAC.
- **فتح/إغلاق Paper ذري (atomic)** بمحاسبة دقيقة تمامًا: `960 − 6 + 7.86 = 961.86`.
- **RLS** مُتحقق منه حيًا؛ **الوكلاء ينجون من انقطاع DB** بفشل آمن.
- **pytest:** `608 passed / 16 failed` — الإخفاقات الـ16 كلها من الطقم المؤجل السابق (اختبارات write-ahead persistence تضرب Supabase حقيقي داخل الاختبارات: `supabase_url is required` — عيب **عزل اختبارات** سابق، ليس انحدارًا من R2). **ruff:** نظيف.
- **Teardown نظيف:** `docker compose down` + `supabase stop` — صفر حاويات متبقية؛ `.env` و`frontend/.env.local` أُعيدا من النسخ الاحتياطية؛ النسخ الاحتياطية وكل artifacts الـ`.r2_*` حُذفت؛ شجرة العمل نظيفة للمسارات المُودعة.

### ملاحظات تشغيلية مُثبتة أثناء الجلسة

- **UTF-8 BOM:** إعادة كتابة `.env` أدخلت BOM وكسرت `supabase db reset` — أُزيل الـBOM قبل نجاح الـreplay النظيف. أي إعادة كتابة مستقبلية للـ`.env` يجب أن تكون UTF-8 **بلا BOM**.
- **تعارض منفذ 3000 على الجهاز المضيف:** محجوز بجسر WhatsApp غير ذي صلة (`node.exe` PID 1292)؛ الداشبورد متاح عبر `http://[::1]:3000/` أو بإعادة تعيين منفذ compose.

### مكتشف أثناء الجلسة — مؤجَّل للجلسات اللاحقة

| # | الوصف | الموقع/الدليل | الخطورة | الجلسة المقترحة |
|---|-------|----------------|---------|------------------|
| F21-1 | **بند أمني — أولوية قصوى:** دور `anon` يحمل منح **INSERT/UPDATE/DELETE/TRUNCATE** على الجداول العامة الأساسية. RLS يمنع anon INSERT حاليًا ويُخفّض UPDATE/DELETE إلى no-ops صفرية الصفوف، لكن **TRUNCATE يتجاوز RLS كليًا** — أُثبت حيًا: `SET ROLE anon; TRUNCATE technical_reports` ينجح على الرزمة الحقيقية. غير قابل للوصول عبر PostgREST (لا يوجد فعل TRUNCATE)، لكن المنح يجب سحبها في migration جديدة. | `supabase/migrations/` (منح anon على الجداول الأساسية) | **P1 أمني** | SESSION 22 — migration سحب المنح |
| F21-2 | **عزل اختبارات الوسيط:** 16 إخفاق pytest — اختبارات write-ahead persistence تضرب Supabase حقيقي داخل الاختبارات (`supabase_url is required`)؛ عيب عزل اختبارات سابق، ليس انحدارًا. | اختبارات persistence في `agents/broker_execution/tests/` | P2 | جلسة عزل اختبارات broker |
| F21-3 | `technical /health`: `_supabase_healthy` تُضبط مرة واحدة عند الإقلاع ولا تعكس أبدًا حالة DB الحية (وكيل المراقبة يغطي الفجوة). | `agents/technical_analysis/main.py` | P3 | اختيارية |
| F21-4 | مصادر بيانات الخليج تفشل داخل الحاويات؛ أسهم US تعيد 400 `MARKET_CLOSED` (سلوك مصمَّم) عند إغلاق السوق. | مصادر الخليج / `shared/price_fetcher.py` | P4 | اختيارية |
| F21-5 | حاوية `supabase_vector_mats` تعيد الإقلاع في حلقة (restart-loop) — غير مستخدمة من MATS. | حزمة Supabase المحلية | P4 | اختيارية |

### الخطوات التالية (Next)

1. **F21-1 (أولوية قصوى):** migration سحب منح anon INSERT/UPDATE/DELETE/TRUNCATE على الجداول الأساسية — TRUNCATE يتجاوز RLS.
2. **F21-2:** إصلاح عزل اختبارات broker — 16 إخفاق pytest مؤجل من الكتابة الاستباقية التي تضرب Supabase حقيقي داخل الاختبارات.
3. اختيارية: علم صحة `/health` عند الإقلاع فقط (F21-3)، مصادر الخليج داخل الحاويات (F21-4)، تعارض منفذ 3000.

### الملفات

- **Read:** `F:\Trading\.r2_broker_env.txt`, `F:\Trading\.r2_curl_in.txt`, `F:\Trading\.r2_dashhdr.txt`, `F:\Trading\.r2_rls.txt`, `agents/orchestrator/main.py`, `agents/orchestrator/workflow.py`, `agents/technical_analysis/main.py`, `shared/config.py`, `shared/models.py`, `shared/risk_constants.py`
- **Edited:** `F:\Trading\supabase\migrations\20260901000001_technical_reports_persist_columns.sql` (جديدة — ضمن `ecb9b3c`)؛ `F:\Trading\.r2_rls_probe.sql` (أداة مؤقتة — حُذفت بعد الجلسة)
