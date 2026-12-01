# تقرير الجلسة P0-8 — FIX-A5: إلغاء كشف قاعدة البيانات (نهاية anon)

| الحقل | القيمة |
|-------|--------|
| التاريخ | 2026-09-12 |
| رقم الجلسة | 13 |
| المعرّف | P0-8 |
| المسار/اليوم | P0 / D5-أ (نصف يوم) |
| الحالة النهائية | ✅ مكتملة (كل معايير النجاح الثلاثة بأدلة حية) |
| commit(s) | `860c797` (migration + حارس بنيوي + .gitignore /data/) · `269e102` (compose + security-model + env) · الالتزام الختامي للتقرير والأدلة: يُذكر في INDEX.md (قاعدة الجلسات السابقة — التقرير يُلزم قبل الالتزام الأخير) |

## 1. ملخص السياق (مرحلة التقصّي — كُتب قبل أي كود)

- الهدف الحرفي (§0.2-5): «صفر سياسات anon؛ اتصال DB بشبكة داخلية فقط» (الخطة §2.1 FIX-A5). التدقيق §11 وثّق سلسلة RLS القديمة: 7 migrations تصحيحية انتهت بـ`20260903000001` (REVOKE كل anon writes) — المعمارية الجديدة تبدأ من سطح صفر فلا تحتاج السلسلة أصلاً.
- الحالة الراهنة عند الفتح: HEAD `d544c92` (P0-7 ✅)، شجرة نظيفة، `core/data/` هيكل فارغ (`__init__.py` فقط)، لا compose للنواة الجديدة، لا migration جديدة للمكدس الجديد، صفر `anon` في `core/`.
- المخطط الحاكم: §14.3 بنود 8-9 (`go_live_checklist` + `system_state` حرفياً) + §14.4 (postgres:16-alpine بلا ports).
- افتراضات ثبتت بالقراءة: لا `psql` محلي (سيتجاوز عبر `docker exec`)؛ `.env.example` ينقصه متغيرات يقرؤها الكود فعلاً (ثبت لاحقاً: 10).

## 2. الخطة المكتوبة (قبل التنفيذ)

- **ملفات تُنشأ**: `db/migrations/20260912120000_core_init.sql` · `db/README.md` · `docker-compose.core.yml` · `docs/security-model.md` · `core/data/tests/test_core_init_migration.py` · تقرير + artifacts.
- **ملفات تُعدَّل**: `.env.example` · INDEX.md · progress.md · execution-log.md · AGENT-MEMORY.md · code-inventory.md (صف FIX-A5).
- **اختبارات القبول المتوقعة**: 11 اختباراً بنيوياً أخضر · grep صفر توكنات على `db/migrations/` · `docker compose config` بلا ports · connect_ex=10061 (رفض) بحاوية healthy · تطبيق مزدوج idempotent · تغطية env 100%.
- **المخاطر ونقاط التراجع**: Docker غير متاح → D6 ثم E-A (لم يحدث) · منفذ 5432 مشغول بخدمة خارجية يضلل الدليل (لم يحدث — الرفض منعقد) · تراجع: revert للـcommits الثلاثة مستقلة؛ الحاوية down -v.

## 3. مراجعة ما قبل التنفيذ

- تغطية معايير النجاح بنداً بنداً:
  - [P0-8-1 صفر anon] ← migration نظيفة + grep + اختبار بنيوي دائم ✅
  - [P0-8-2 إثبات عدم النشر + رفض الاتصال] ← compose + ps + socket مع حاوية healthy ✅
  - [P0-8-3 تغطية env 100%] ← فحص تقاطعي آلي على 48+3 متغيراً ✅
- فحص النطاق — ملفات خارج قائمة المخرجات مع مبرر مكتوب:
  1. `.gitignore` — **إصلاح حاجب مكتشف**: السطر `data/` غير المثبت على الجذر كان يتجاهل حزمة `core/data/` كاملة (نمط عيب المستودع الأصلي: ملفات يستوردها كود متتبع وهي غير متتبعة). الإصلاح: `/data/` (تثبيت الجذر — الجذر ما زال متجاهلاً، `core/data/` صارت تُلزم). أُلزم داخل commit 1 لأن الاختبار البنيوي للجلسة لا يُلتزم بدونه.
  2. `!docs/security-model.md` — إضافة استثناء لقائمة `docs/*` بنمط `!docs/code-inventory.md` القائم.
  3. `docker-compose.core.yml` — ليس في قائمة «المخرجات» الحرفية، لكن معيار النجاح الثاني («docker compose config يُظهر postgres بلا ports») يتطلب تعريف postgres في compose وإلا كان الدليل فارغاً (H5: الدليل الحقيقي لا الفارغ). هيكل §14.4 حرفي — خدمات النواة تُضاف في P0-14.

## 4. سجل التنفيذ

### 4.1 بروتوكول البدء (§0.2)
- الذاكرة مُرشّحة بالوسوم db/infra/security/tests/git: طُبقت MEM-004 (`python -m pyright`)، MEM-025 (ruff كتلة الاستيراد)، MEM-026 (صفر توكنات حتى بالتعليقات)، MEM-027 (pathspec)، MEM-024 (pytest منعزلة).
- قفل الجلسة `.active-session` + سطر 🔄 في INDEX (MEM-011) — رُفع عند الإغلاق.
- المهارات: SK-07 ✅ `Docker version 29.3.1` + `Docker Compose version v5.1.1` + `docker run --rm hello-world` ناجح. SK-08 ✅ (قراءة `20260903000001_session22_anon_write_lockdown.sql` و`20260413000001_create_assets.sql`). `psql` محلي غير موجود — موثق، والتطبيق عبر docker exec.

### 4.2 migration الجديدة
`db/migrations/20260912120000_core_init.sql` — جدولا §14.3-8/9 حرفياً بـ`IF NOT EXISTS`، صفر أدوار/امتيازات/سياسات (التعليقات نفسها خالية من التوكنات — MEM-026).

### 4.3 الأدلة الحية (كاملة في `docs/agent-artifacts/P0-8/`)

**1) صفر توكنات أمنية على المكدس الجديد** — `grep-anon-gates.txt`:
```
$ grep -rin "anon" db/migrations/
exit=1
$ grep -rinE "anon|grant|policy|create role" db/migrations/
exit=1
```

**2) compose بلا منافذ منشورة** — `compose-config.txt`:
```
$ docker compose -f docker-compose.core.yml config
name: mats-core
services:
  postgres:
    image: postgres:16-alpine
    ...
$ ... | grep -c "ports:"   # expected 0
0
exit=1
```

**3) الحاوية healthy بلا port mapping ثم رفض الاتصال الخارجي** — `port-refusal-live.txt`:
```
NAME                   IMAGE                COMMAND                 SERVICE    STATUS                    PORTS
mats-core-postgres-1   postgres:16-alpine   "docker-entrypoint.s…"  postgres   Up 37 seconds (healthy)   5432/tcp

$ .venv/Scripts/python.exe -c "import socket; s=socket.socket(); s.settimeout(3); rc=s.connect_ex(('127.0.0.1', 5432)); print('connect_ex_result', rc)"
connect_ex_result 10061
```
(10061 = WSAECONNREFUSED — الرفض مع DB حي، دليل حقيقي لا فارغ.)

**4) تطبيق فعلي على قاعدة نظيفة — مرتين (idempotency)** — `live-apply-idempotent.txt`:
```
$ docker exec -i mats-core-postgres-1 psql -U mats -d mats < db/migrations/20260912120000_core_init.sql
CREATE TABLE
CREATE TABLE
$ ... second apply -v ON_ERROR_STOP=1
NOTICE:  relation "go_live_checklist" already exists, skipping
NOTICE:  relation "system_state" already exists, skipping
CREATE TABLE
CREATE TABLE
$ ... psql -c "\dt"
 public | go_live_checklist | table | mats
 public | system_state      | table | mats
(2 rows)
$ teardown: docker compose -f docker-compose.core.yml down -v   → تم
```

**5) تغطية `.env.example` 100%** — `env-coverage-crosscheck.txt`:
```
ALL PRESENT — coverage 100% (48/48 environs vars)
MIN_LIVE_ORDER_NOTIONAL_USD PRESENT
MAX_LIVE_ORDER_NOTIONAL_USD PRESENT
MAX_LIVE_CONCURRENT_POSITIONS PRESENT
## Documented exclusion: USERNAME (scripts/setup_scheduler.py:36)
```
الفجوة المثبتة والمغلقة (تدقيق §6): `.env.example` كان ينقصه 10 متغيرات يقرؤها الكود — أُضيفت بقيمها الافتراضية من `shared/config.py`: RISK_PORT (8005)، ORCHESTRATOR/RISK/SHARIAH/TECHNICAL/NEWS_AGENT_HOST (127.0.0.1)، MATS_ENV (development)، LOG/CACHE/OHLCV_RETENTION_DAYS (= RETENTION_DAYS). قسم core-v2 الجديد: MATS_ENV · POSTGRES_USER/PASSWORD/DB · DATABASE_URL · API_KEY_INTERNAL (بلا قيم حقيقية). `SUPABASE_ANON_KEY` بقي (كود legacy يقرؤه) موسوماً `LEGACY-ONLY — ممنوع في core-v2 (FIX-A5)`.

**6) الحارس البنيوي الدائم** — `core/data/tests/test_core_init_migration.py`: **11 passed** (تسمية الكتالوج، idempotency، مطابقة أعمدة §14.3 حرفياً، صفر توكنات — parametrized).

### 4.4 بوابة §4.1 repo-wide — `lint-type-final.txt` + `pytest-repowide.txt`
```
$ python -m ruff check .            → All checks passed!          exit=0
$ python -m ruff format --check .   → 194 files already formatted exit=0
$ python -m pyright                 → 0 errors, 0 warnings, 0 informations
$ python -m pyright core/data/tests/test_core_init_migration.py → 0 errors
$ python -m pytest -q               → 1015 passed, 44 deselected, 1 warning in 82.92s
```
(1004 عند إغلاق P0-7 + 11 جديدة = 1015.)

## 5. نتائج معايير النجاح (قائمة المواصفة كاملة)

- [x] **صفر `anon` في migrations الجديدة** — الدليل: grep exit=1 أعلاه (بالتوكن الأربعة) + الحارس البنيوي `test_zero_forbidden_security_tokens` الأخضر الدائم.
- [x] **إثبات عدم نشر منفذ DB + فشل الاتصال الخارجي** — الدليل: `docker compose config` (صفر `ports:`) + `compose ps` (PORTS = `5432/tcp` داخلي فقط، الحاوية healthy) + `connect_ex(('127.0.0.1',5432)) = 10061` (رفض) — كلها في artifacts ملصوقة.
- [x] **`.env.example` يغطي 100% من المتغيرات التي يقرؤها الكود** — الدليل: الفحص التقاطعي الآلي 48/48 environs + 3/3 risk_constants، استثناء وحيد موثق (`USERNAME` — متغير OS).

## 6. الانحرافات وقائمة «لاحقاً»

- **انحراف مقصود موثق (§3-فحص النطاق)**: `docker-compose.core.yml` أُنشئ في هذه الجلسة (postgres فقط) — مبرره: معيار النجاح الثاني يصبح فارغ المعنى بدونه. خدمات trading-core/dashboard/backtester وربط env_file تُستكمل في P0-14 وفق §14.4 (تُدمج في نفس الملف).
- **تعارض naming توثيقي**: `supabase/migrations/` يستخدم `YYYYMMDDNNNNNN` بينما §4.4 يلزم `YYYYMMDDHHMMSS` — المكدس الجديد أتبع §4.4 (الأعلى أولوية)، والاختبار البنيوي يفرضها. لا تعارض سلوكياً.
- **لاحقاً** (سُجلت ولم تُنفذ — خارج النطاق):
  1. خدمات trading-core/dashboard/backtester + تنفيذ مصادقة `API_KEY_INTERNAL` فعلياً (P0-14).
  2. بقية جداول §14.3: orders/order_fills (P2-4) · shariah_reviews (P0-12) · القفل التفاؤلي `version` (P0-9).
  3. حسم وضع Supabase المُدارة (UNKNOWN — MEM-014) مع انتقال Postgres في P3.
  4. إزالة `SUPABASE_ANON_KEY` من قوالب legacy عندما يُفكك المكدس القديم (H8 — جلسة تفكيك).
- **إفصاح Mimosa**: ملاحظتا LOW (`random` غير آمن) في `core/risk/tests/test_limits.py:127` و`test_sizing.py:325` ظهرتا على hook الcommit — بذور مزروعة مقصودة في اختبارات P0-4/P0-5 (حتمية C6)، خارج ملفات هذه الجلسة، غير حاجبتين.

## 7. تحديثات المنظومة

- INDEX.md: صف P0-8 → ✅ مكتملة (قفل الجلسة رُفع).
- الذاكرة: مدخل جديد واحد — **MEM-028** (وسم git): `.gitignore` بنمط `data/` غير المثبت يحتهم حزم production في أي عمق.
- execution-log.md: سطرا اليوم.
- progress.md: عداد 1015/0 + P0-8.
- code-inventory.md: صف FIX-A5 → **مغلق ✅** بمرجعيات حية.
- artifacts: `docs/agent-artifacts/P0-8/` (6 ملفات + manifest.sha256).
