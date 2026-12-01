# نموذج الأمان — المعمارية الجديدة core-v2

| الحقل | القيمة |
|-------|--------|
| **الجلسة المالكة** | P0-8 (2026-09-12) — FIX-A5 · محدَّث في **P0-16-F1** (2026-09-14): دور التطبيق + append-only على مستوى DB |
| **المعيار الحاكم** | «صفر سياسات anon؛ اتصال DB بشبكة داخلية فقط» — الخطة الأم §2.1 (FIX-A5) · §4.4-2 (append-only بصلاحيات DB) · R6/R9 |
| **المصادر** | الخطة §3.2-6 + §14.4 (لا منافذ منشورة) · §4.4-2 + §11.2 (جداول التدقيق التسعة) · التدقيق §11 (سلسلة RLS) · §14.3 (الجداول) |
| **الحالة** | نشط — يُحدَّث في كل جلسة تضيف سطحاً جديداً (P0-14، P0-16-F1، P2-1…) |

---

## 1. القاعدة الحاكمة (FIX-A5)

في المعمارية الجديدة **لا يوجد سطح قاعدة بيانات مفتوح أصلاً**:

1. **Postgres داخل شبكة compose فقط** — بلا `ports:` منشورة إطلاقاً؛ لا شيء من المضيف أو الخارج يصل إلى 5432.
2. **الداشبورد لا تلمس قاعدة البيانات** — تقرأ عبر API النواة (`trading-core`) بمصادقة `API_KEY_INTERNAL` (§14.4).
3. **صفر مفاتيح مُشاركة في الواجهة، وصفر دور anon، وصفر سياسات RLS** — والاستثناء الوحيد المسموح لدور DB هو دور التطبيق المقيّد أدناه (البند 4).

هذه ليست إعدادات تُضبط ثم تُنسى — بل قيود بنيوية في `docker-compose.core.yml` وقاعدة `db/README.md` يفرضها اختبار بنيوي دائم (`core/data/tests/test_core_init_migration.py`).

## 1-ب. دور التطبيق وappend-only على مستوى القاعدة (P0-16-F1)

REVIEW-2026-09-14 أثبت حياً أن `UPDATE`/`DELETE` كانا **ينجحان** على جداول التدقيق: القاعدة كانت تعرف مالكاً واحداً فقط (نفس دور الاتصال)، وقاعدة «append-only» عاشت في تعليق لا في صلاحية. الإصلاح (migration `20260914150000_audit_append_only.sql`):

| البند | القيمة |
|-------|--------|
| دور التطبيق | `mats_app` — `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS` |
| جداول التدقيق التسعة (§4.4-2/§11.2) + `ai_advisory_log` | `SELECT, INSERT` مسموحان · **`UPDATE, DELETE, TRUNCATE` مسحوبة** |
| `system_state` / `go_live_checklist` (حالة تُكتب في المكان) | `SELECT, INSERT, UPDATE` · بلا `DELETE` (لا مسار حذف في `core/` — وصف الهالت لا يُحذف) |
| الجداول المستقبلية | `ALTER DEFAULT PRIVILEGES` يمنح `SELECT, INSERT` ويسحب `UPDATE, DELETE, TRUNCATE` تلقائياً لكل جدول ينشئه دور التراحيل |
| الاتصال | النواة تتصل بـ`mats_app` (DSN في `docker-compose.core.yml`/`.env`) — **لا بالمالك أبداً**؛ كلمة المرور تُزوَّد من `$POSTGRES_APP_PASSWORD` بلا أي قيمة في ملف متتبع |
| الإثبات | `core/data/tests/test_audit_append_only_live.py` (اختبار حي، 15 اختباراً) + مخرجات الرفض الخام في `docs/agent-artifacts/P0-16-F1/audit-append-only-live.txt` (10× UPDATE + 10× DELETE مرفوضة) + إثبات أن البوابة تستطيع الفشل (A/B في نفس المجلد) |

الحصيلة: سقف الصلاحية صار **مفروضاً من القاعدة** لا موصى به في وثيقة؛ أي كود مستقبلي — بما فيه كود خاطئ — لا يستطيع إعادة كتابة سجل تدقيق أو حذف صف هالت.

## 2. المشكلة التاريخية (لماذا هذه القاعدة موجودة)

سلسلة RLS في المكدس القديم (التدقيق §11) — 7 migrations تصحيحية متتالية:

| Migration | ماذا فعل |
|-----------|----------|
| `20260427_add_trade_modification_history` | anon select+insert |
| `20260501000001` | جداول مخاطر لـ anon + GRANT INSERT |
| `20260629000002` | anon SELECT على ~18 جدولاً |
| `20260630000002` | DROP anon writes (يبقى SELECT واسع) |
| `20260828000001` | REVOKE بقايا anon INSERT |
| `20260903000001` | القول الفصل: REVOKE كل anon writes على مستوى الامتيازات والافتراضيات |

الدرس البنيوي: كل إصلاح كان **تضييقاً لسطح كان يجب ألا يُفتح من الأساس**. المعمارية الجديدة تبدأ من سطح صفر، فلا تحتاج سلسلة إصلاحات أصلاً. الحالة الكاملة للـSupabase المستضافة تبقى UNKNOWN حتى انتقال Postgres (MEM-014، الحسم في P3).

## 3. المعمارية الجديدة — من يتحدث مع من

```
المتصفح ──HTTPS──▶ الداشبورد ──CORE_API_URL + CORE_API_KEY (= API_KEY_INTERNAL)──▶ trading-core ──داخلي──▶ postgres:16-alpine
                                                                                                   (بلا ports منشورة)
```

- **الحد الوحيد المنشور** (في P0-14): API النواة فقط.
- **قاعدة البيانات**: لا تُنشر — لا ports في `docker-compose.core.yml` (معيار FIX-A5 الحرفي).
- **مفاتيح**: `API_KEY_INTERNAL` للداشبورد→النواة؛ `POSTGRES_*` لبيانات الاعتماد الداخلية فقط — كلها من `.env` (لا قيم حقيقية في أي template).

## 4. سياسة migrations المكدس الجديد

- الموقع: `db/migrations/` — حصراً. مجلد `supabase/migrations/` ملك للمكدس القديم: لا يُعدَّل ولا يُمدَّد.
- التسمية: `YYYYMMDDHHMMSS_description.sql`، idempotent (`IF NOT EXISTS` / `IF EXISTS`) — القاعدة §4.4-1.
- **البوابة البنيوية الدائمة**: `core/data/tests/test_core_init_migration.py` يفرض على كل migration: صفر توكنات أمنية محظورة (حتى في التعليقات — درس MEM-026)، idempotency، ومطابقة أعمدة §14.3 حرفياً.
- أول migration: `20260912120000_core_init.sql` — `go_live_checklist` (§14.3-8) + `system_state` (§14.3-9).

## 5. خريطة متغيرات البيئة (تغطية 100%)

مصادر القراءة: `shared/config.py` (environs — 48 متغيراً)، `shared/risk_constants.py:418-424` (os.environ — 3)، `scripts/setup_scheduler.py:36` (`USERNAME` — متغير نظام تشغيل، خارج نطاق template المشروع). قسم core-v2 في `.env.example` يغطي متغيرات compose الجديدة.

| المجموعة | المتغيرات | الحالة في `.env.example` |
|----------|-----------|--------------------------|
| Supabase (legacy) | SUPABASE_URL / SERVICE_KEY / ANON_KEY | موجودة — ANON_KEY موسومة `LEGACY-ONLY (FIX-A5)` |
| AI | GOOGLE_AI_API_KEY_1..3 / GOOGLE_AI_KEY_DAILY_LIMIT | موجودة |
| Telegram | TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID | موجودة |
| المنافذ | ORCHESTRATOR/SHARIAH/TECHNICAL/NEWS/MONITORING/RISK/BROKER_PORT | موجودة (**RISK_PORT أُضيفت في P0-8**) |
| المضيفون | AGENT_HOST + BROKER/ ORCHESTRATOR/RISK/SHARIAH/TECHNICAL/NEWS_AGENT_HOST | موجودة (**الخمسة أُضيفت في P0-8**) |
| التواصل والauth | AGENT_CALL_TIMEOUT_SECONDS / RETRY_COUNT / HEALTH_CHECK_INTERVAL · AUTH_KEY_PEPPER / RATE_LIMIT_* | موجودة |
| Paper | INITIAL_CAPITAL / PAPER_TRADING_MODE / EXECUTION_MODE | موجودة |
| أخبار الخليج | MARKETAUX_API_KEY / SAHMK_API_KEY | موجودة |
| API المالك | MATS_API_KEY | موجودة (بلا قيمة افتراضية — F20-3) |
| المراقبة | HEALTH_CHECK_INTERVAL/TIMEOUT / DEGRADED_THRESHOLD / METRICS_SCHEDULE_HOUR | موجودة |
| الاحتفاظ | RETENTION_DAYS / MAX_BATCHES + CANCELLED_TRADES/SECURITY_AUDIT (**+ LOG/CACHE/OHLCV أُضيفت في P0-8**) | موجودة |
| IBKR (legacy) | IBKR_GATEWAY_* / IBKR_ACCOUNT_ID | موجودة |
| Live calibration | MIN/MAX_LIVE_ORDER_NOTIONAL_USD / MAX_LIVE_CONCURRENT_POSITIONS | موجودة |
| **core-v2 (جديدة)** | **MATS_ENV / POSTGRES_USER / POSTGRES_PASSWORD / POSTGRES_DB / POSTGRES_APP_PASSWORD / DATABASE_URL / API_KEY_INTERNAL** | **أُضيفت في P0-8 — قسم مستقل** · `POSTGRES_APP_PASSWORD` أُضيف في **P0-16-F1** (كلمة مرور دور التطبيق؛ `DATABASE_URL` يشير إلى `mats_app` لا المالك) |

> المصدر الوحيد لمعاملات المخاطر يبقى `params.yaml` (R5) — متغيرات البيئة هنا للاتصال والهوية فقط، لا للقرارات.

## 6. legacy مقابل core-v2 (نظرة واحدة)

| السطح | legacy (قديم) | core-v2 (جديد) |
|-------|---------------|----------------|
| قاعدة البيانات | Supabase مُدارة + Kong على 54321 عبر `host.docker.internal` | Postgres 16 داخل compose — بلا ports |
| مفتاح anon | موجود ومُستخدم للقراءة (موسوم LEGACY-ONLY الآن) | **غير موجود بنيوياً** |
| وصول الداشبورد | supabase-js مباشر + proxies بمفتاح | API النواة + `API_KEY_INTERNAL` حصراً |
| سياسات الصفوف | 7 migrations تصحيحية متتالية | صفر — لا حاجة لها |
| migrations | `supabase/migrations/` (41 ملفاً — مُجمد) | `db/migrations/` (يبدأ من P0-8) |

## 7. أوامر التحقق (تُعاد في أي وقت)

```bash
# 1) صفر توكنات أمنية في migrations المكدس الجديد (المتوقع: exit=1 — لا مطابقات)
grep -rin "anon\|grant\|policy\|create role" db/migrations/

# 2) compose يُظهر postgres بلا منافذ منشورة
docker compose -f docker-compose.core.yml config | grep -A15 "postgres:"

# 3) الحاوية تعمل بلا port mapping (المتوقع: لا عمود PORTS)
docker compose -f docker-compose.core.yml ps

# 4) فشل الاتصال الخارجي إلى 5432 (المتوقع: ConnectionRefusedError)
python -c "import socket; s=socket.socket(); s.settimeout(3); print(s.connect_ex(('127.0.0.1', 5432)))"
# 0 = اتصال ناجح (فشل المعيار) · غير الصفر = مرفوض (المعيار محقق)

# 5) البوابة البنيوية الدائمة
pytest core/data/tests/test_core_init_migration.py -q
```

الأدلة الحية لحظة إنشاء هذه الوثيقة: `docs/agent-artifacts/P0-8/` (manifest بصعارات sha256).
