# تقرير الجلسة P0-14 — هيكل trading-core: FastAPI واحد + مجدول واحد + docker-compose محلي

| الحقل | القيمة |
|-------|--------|
| الجلسة | **P0-14** (الرقم 19 من الفهرس الرقمي §8) |
| التاريخ | 2026-09-13 |
| يعتمد على | P0-4, P0-8 — كلاهما ✅ (INDEX.md) |
| المهارات المطلوبة | SK-01, SK-07, SK-09, SK-16 |
| الحالة | 🔄 قيد التنفيذ |

## 1. ملخص السياق (المرحلة 1 — READ-ONLY)

**أين يقع العمل فعلياً:**
- `docker-compose.core.yml` — أنشأته P0-8 (FIX-A5): خدمة `postgres:16-alpine` وحدها، شبكة داخلية بلا منافذ منشورة، `name: mats-core`. ترويستة P0-8 تنص حرفياً: «trading-core / dashboard / backtester services join this file in session P0-14» — فالجلسة توسّع هذا الملف ولا تنشئ compose جديداً (تجنّب ازدواج مصدري compose).
- `core/` — الحزم موجود من P0-1: `config` (محمّل params fail-closed)، `strategy` (نقية)، `risk`، `compliance` (بوابة R8)، `pipeline` (يحوي `risk_gate.py` من P0-6 فقط)، `execution/monitors/scheduler` فارغة، `data` (calendar + optimistic_lock)، `advisor` (طبقة تقارير P0-13).
- `core/pipeline/__init__.py` — docstring واحد يحدد التركيب المطلوب حرفياً: `signal, validate, shariah_gate, risk, size, execute, journal`.
- القراءة الميتة: `shared/config.py:105` `PAPER_TRADING_MODE = env.bool(..., True)` — grep حي أثبت **صفر مستهلكين** في الكود (الوحيد: `shared/tests/test_config.py:45-48` اختبار وثائقي إرثي يثبت الافتراض True فقط). لذا «الاستبدال» العملي = إقامة `PAPER_MODE` الحاكم في طبقة core/config + رفض تعارض الإقلاع، بلا لمس إرث agents/shared (D2/H8).
- `core/` يستهلك صفر استيرادات من `shared` اليوم — حد وحدات يُحفظ.

**الحالة الراهنة مقابل المطلوب (الفجوة):** لا `core/main.py`، لا مجدول، لا تركيب pipeline، لا خدمة core في compose، لا إنفاذ `PAPER_MODE` في طبقة النواة.

**الافتراضات التي تحتاج تثبتاً (وُثّقت ثم فُحصت):**
1. APScheduler 3.11.2 مثبت محلياً وpyproject يقيد `apscheduler>=3.10.0` (الخطة الأم §4.6 «APScheduler 4» تجاوزها واقع بيئة الإرث — مرجع MEM-034: الالتزام بقيود pyproject لا بالسطر الوصفي). → مُثبت بمخرجات pip show.
2. الملفان `docker-compose.yml` و`docker-compose.core.yml` موجودان على القرص لكن **غير متتبعين في git** (git ls-files). → الالتزام بـ`--untracked` في كل بوابات grep (MEM-031).
3. `.env` فعلياً يحمل `PAPER_TRADING_MODE=true-ish` → سيناريو التعارض يُبنى آلياً في الاختبارات (لا يُنشأ في البيئة الحية).

**اقرأ قبل البدء (منفذة):** الخطة §3.1 (النواة الواحدة) + §3.2 (القواعد الست: قرار بلا شبكة، مجدول واحد، DB مخزن حالة، نفس strategy/، بوابة الوسيط المجردة، dashboards تقرأ) + §14.4 (هيكل compose — `workers=1` إلزامي، healthcheck، لا منافذ postgres) + التدقيق §8 (جدول الخدمات التسع الإرثية بمنافذها 8001-8006 — أي أثر لها في core/ = FAIL).

## 2. الخطة المكتوبة (المرحلة 2)

**ملفات تُنشأ:**
| الملف | الغرض |
|-------|-------|
| `core/config/mode.py` + `core/config/tests/test_mode.py` | `PAPER_MODE` الحاكم: قراءة `mode.paper_only` (refuse-on-false) + التعامل مع `PAPER_TRADING_MODE` صراحة (قيمة خاطئة صريحة = رفض إقلاع) |
| `core/main_doc.py` | docstring حاكم: إثبات C4 (`workers=1`) وجدولة المهام الأربع واستبعاد المستهلكين الثانويين — قابل الفحص آلياً |
| `core/main.py` | FastAPI واحد + lifespan + فحوص الإقلاع + `/health` + نقاط داخلية للقراءة فقط |
| `core/scheduler/jobs.py` + `core/scheduler/tests/test_jobs.py` | مجدول APScheduler واحد بمهام placeholder الأربع |
| `core/pipeline/stages.py` + `core/pipeline/tests/test_composition.py` | سلسلة القرار سبع مراحل، استدعاءات مباشرة، execute=placeholder |
| `core/main_test_support.py` (قابل للاستيراد من الاختبارات) | دوال فحوص الإقلاع الصرفة القابلة للاختبار |

**ملفات تُعدَّل:**
| الملف | التغيير |
|-------|---------|
| `params.yaml` | v0.6.0 — إضافة `mode.paper_mode: true` (الاسم الحاكم من المواصفة) |
| `core/config/params.py` | ModeBlock + حقول إلزامية + رفض paper_mode:false |
| `core/pipeline/__init__.py` | توثيق تركيب P0-14 في docstring |
| `docker-compose.core.yml` | خدمة `core` (build، env_file، depends_on healthy، workers=1، healthcheck، بلا منافذ منشورة) |
| `Dockerfile.core` (جديد) + `.dockerignore` + `pyproject.toml` | صورة نواة رشيقة؛ إلحاق core بruff-src وpyright-include |
| `.env.example` | قسم P0-14 (PAPER_MODE + PAPER_TRADING_MODE + حقول POSTGRES الموجودة تعمل كما هي) |
| تقارير/فهارس/ذاكرة/سجل التنفيذ | بروتوكول الإغلاق §0.3 |

**اختبارات القبول التي ستشغَّل (المتوقع):**
1. `pytest core/` → كلها خضراء (≈ 25 اختباراً جديداً).
2. `pytest` repo-wide → خضراء (الخط الأساسي 1183/1227 من P0-13 + الجديدة).
3. `ruff check . && ruff format --check . && python -m pyright` → صفر أخطاء.
4. `docker compose -f docker-compose.core.yml up -d --build` → healthcheck postgres خضراء ثم core خضراء.
5. `curl -sf http://127.0.0.1:8080/health` → 200 مع `{"status":"ok","paper_mode":true,...}`.
6. بوابة الإرث: `git grep --untracked -rEn "host.docker.internal|:8001|:8002|:8003|:8004|:8005" -- core/` → exit 1 (صفر).
7. اختبار رفض التعارض: `paper_mode:false` أو `PAPER_TRADING_MODE=false` → ParamsError/CoreBootError.

**المخاطر وكيف أتحقق أن شيئاً لم ينكسر:**
- إضافة `core` لruff-src/pyright قد تُظهر أخطاء قديمة → العدّاد قبل/بعد يوثّق؛ أي خطأ قديم خارج ملفات الجلسة يوثق لا يُصلح هنا (D2).
- بناء صورة قد يطول (TA-Lib غير مطلوب للنواة — Dockerfile.core يثبت pyproject الحد الأدنى) → ملف مراحل منفصل بدل backend.Dockerfile الثقيل.
- صحو الاختبارات الزمنية تحت الحمل → MEM-024: pytest بمعزل عن أدوات ثقيلة؛ إعادة منعزلة عند أي فشل وحيد.
- حزم ignore: `git check-ignore -v core/scheduler/jobs.py` قبل الإلزام (MEM-028).

**نقاط التراجع:**
- كل تغيير ملفي محلي قابل للتراجع بـ`git checkout -- <file>` (S1) — الشجرة نظيفة عند البدء (HEAD 1433254).
- compose: `docker compose -f docker-compose.core.yml down` يوقف الأثر بالكامل؛ الحجم `pgdata` باقٍ.
- فشل بناء الصورة → الخدمة core تُترك معلقة والجلسة 🔁/⛔ مع تصعيد، دون العبث بخدمة postgres الحية.

## 3. المراجعة والتدقيق المسبق (المرحلة 3)

| بند معيار النجاح | النشاط المقابل في الخطة | الحالة |
|------------------|--------------------------|--------|
| `docker compose up` يشغّل النواة + `/health` يرد 200 | تعديل compose + Dockerfile.core + main.py → البوابة 1 | مغطى |
| فحص الإرث صفر نتائج | بند الجلسة 5 + بوابة 2 بـ--untracked | مغطى |
| رفض الإقلاع عند `PAPER_MODE` متعارض موثق باختبار | mode.py + اختبارات params/main | مغطى |
| خطوات الجلسة 1-4 (main/pipeline/compose/PAPER_MODE/فحص الإرث) | الأقسام أعلاه | مغطى |
| ممنوعات الجلسة (لا وسيط حقيقي؛ التنفيذ مسار P2) | execute = placeholder موثق | مغطى |

**المهارات الآن (لا في منتصف التنفيذ):** SK-01 Python 3.13.0 ≥3.11 ✅ (MEM-001) · SK-07 Docker 29.3.1 + Compose v5.1.1 ✅ · SK-09 FastAPI/uvicorn مثبتة ومقيدة ✅ · SK-16 ci.yml متتبع منذ PRE-3 (لم تلمسه الجلسة؛ لا تعديل workflow) ✅.

**النطاق:** كل ملف أعلاه من مخرجات المواصفة أو تبعية تشغيل مباشرة لها (Dockerfile/env/pyproject — مبرر مكتوب أعلاه). ما خرج عن المواصفة → «لاحقاً»: وحدة `monitors/` لتنبيهات timeout (P0-14 تشير إليها في docstring risk_gate — لم تُنص في مخرجات هذه الجلسة)، دمج dashboard/backtester في compose (خدمات لاحقة بصورة منفصلة — خارج نص البند 3)، migration system_state (P0-15).

**نتيجة المراجعة: جاهز للتنفيذ.**

## 4. التنفيذ والاختبار (المرحلة 4) — مكتمل

**المخرجات المنفذة:**

| الملف | المحتوى |
|---|---|
| `params.yaml` | v0.6.0 — `mode.paper_mode: true` (المفتاح الحاكم، R1 مقفول بالوادر) |
| `core/config/params.py` | `Mode.paper_mode: StrictBool` + validator قفل false (نفس سياسة paper_only) |
| `core/config/mode.py` | `resolve_paper_mode()` — قرار الإقلاع من المفتاح الوحيد + تصنيف التعارض مع الإرث (`PAPER_TRADING_MODE=false` يرفض الإقلاع بالسبب `legacy_paper_trading_mode_false`)؛ غير المضبوط/true/garbage = خامل مع ملاحظة شفافة |
| `core/main.py` | تطبيق FastAPI واحد + lifespan بثلاث بوابات إقلاع fail-closed (params → PAPER_MODE → بنية C4) + `/health` + `/v1/kernel` + `/v1/params` + رفض workers≠1 في `main()` أيضاً (دفاع عميق) |
| `core/main_doc.py` | عقد C4 القابل للفحص الآلي (نواة واحدة، مجدول واحد، أربع مهام إلزامية) |
| `core/main_test_support.py` | دوال البوابات النقية (CoreBootError/KernelBuildError مصنفة) — الاستهلاك الوحيد core/main.py |
| `core/scheduler/jobs.py` | APScheduler واحد (AsyncIOScheduler) بالمهام الأربع الإلزامية `scanner` 15m / `reconciler` 1m / `eod_flatten` / `daily_report` — placeholders سجّل-واخرج بلا أثر جانبي |
| `core/pipeline/stages.py` | سلسلة §3.2-1 الكاملة signal→validate→shariah_gate→risk→size→execute(placeholder)→journal باستدعاءات مباشرة على الوحدات الحقيقية (C3) — قص عند أول رفض + سجل مراحل مصنف في `PipelineOutcome` المجمّد |
| `core.Dockerfile` | صورة النواة 237MB: python:3.12-slim + fastapi/uvicorn/apscheduler/pydantic/PyYAML مثبتة الإصدارات — بلا agents/pandas/TA-Lib |
| `docker-compose.core.yml` | خدمة `core` وفق §14.4 محلياً: build + depends_on healthy + env_file + workers=1 + healthcheck curl (منفذ مضيف 8080 للوصول المحلي فقط) |
| `.env.example` | قسم النواة: CORE_HOST/CORE_PORT/UVICORN_WORKERS=1 + توثيق PAPER_TRADING_MODE (اتركه غير مضبوط) |

**الاختبارات الجديدة (42):** `core/pipeline/tests/test_composition.py` (15: المرور الكامل عبر المراحل السبع حتى JOURNAL مع execute مجمد `executed=false`، القص عند كل مرحلة، فشل الـadapters = حجب مصنف، صفر REST داخلي AST+توقيع، R7 sanity) · `core/config/tests/test_mode.py` (11: كل متغيرات التعارض + رفض الإقلاع) · `core/tests/test_main.py` (11: /health 200 مع كل الحقول، رفض PAPER_TRADING_MODE=false، رفض workers=4، رفض params فاسدة، رفض تشغيل المجدول مرتين) · `core/tests/test_scheduler.py` (3: أربع مهام بالفواصل الإلزامية، placeholders بلا أثر) · `core/config/tests/test_params.py` (+2: قبول v0.6.0، رفض paper_mode=false).

## 5. الأدلة الحية (المرحلة 5) — البوابات الثلاث

**بوابة 1 — `docker compose up` + `/health` 200** ✅ PASSED:
- `docker compose -f docker-compose.core.yml up -d --build` → postgres (healthy) ثم core (healthy بعد 30ث).
- سجل الإقلاع الحي: `kernel booted (event=kernel_boot mode=paper params_version=0.6.0 fingerprint=7dea2d71... jobs=['reconciler','scanner','eod_flatten','daily_report'])` — والمتغير الإرثي المضبوط في .env المحلي مصنف شفافاً `legacy_mode_var_present_but_inert` (المفتاح الحاكم وحده يقرر — R5).
- `curl http://localhost:8080/health` → **HTTP 200** مع status/mode/paper_mode/params_version/params_fingerprint/scheduler_jobs/workers=1 (الملصق: `docs/agent-artifacts/P0-14/health.json`).

**بوابة 2 — فحص الإرث (G0-2)** ✅ PASSED:
```
grep -rEn "host.docker.internal|:8001|:8002|:8003|:8004|:8005" core/
grep exit code: 1 (1 = zero matches)
0
```

**بوابة 3 — رفض الإقلاع موثق باختبار** ✅ PASSED: `test_legacy_false_env_refuses_the_boot` يمر عبر lifespan حقيقي على حلقة asyncio (CoreBootError `legacy_paper_trading_mode_false`) + `test_legacy_false_conflict_is_refused` على مستوى المحلل النقي + رفض params فاسدة وworkers=4 بنفس النمط.

**حصيلة الجودة النهائية:** **pytest repo-wide 1225/0** (1183 → +42; التقارير والبنية) منعزلة (MEM-024) · ruff check **0** · ruff format --check **0** · pyright **0 errors** على الملفات العشرة للجلسة · صورة النواة مبنية (237MB) و Healthy.

## 6. الهيكل النهائي (المرحلة 6)

- **نواة واحدة**: عملية FastAPI واحدة (workers=1 مثبتة بثلاث طبقات: compose، launcher، بوابة C4) — المجدول الوحيد بأربع مهام إلزامية، بلا مجدول ثانٍ ولا host cron.
- **صفر REST داخلي**: سلسلة القرار استدعاءات مباشرة (C3) — مثبت AST على كل ملفات core/pipeline/ الإنتاجية + توقيع run_pipeline بلا url/endpoint.
- **R1/R5**: `mode.paper_mode` المفتاح الحاكم الوحيد، مقفول true بالوادر؛ `PAPER_TRADING_MODE` الإرثي للرصد فقط — false يرفض الإقلاع، غيره خامل مصنف.
- **حد التنفيذ**: execute = placeholder موثق — لا استدعاء وسيط قبل P2 (ممنوعات الجلسة حرفياً).
- **السلسلة النظيفة**: `docker compose -f docker-compose.core.yml down` يوقف كل الأثر (الحجم يبقى).

## 7. لاحقاً / تسليمات الجلسات التالية

- **P0-15**: آلة حالات EOD + trading_halt في system_state (migration + monitors/eod_flatten.py + تمرين G0-7).
- **P2-7**: reconciler الحقيقي + القفل الاستشاري + psycopg طبقة الاتصال (استهلاك optimistic_lock).
- **P2**: استبدال placeholder execute بـ BrokerGateway (C7) داخل core/execution/ فقط.
- **لاحقاً-1**: ربط `read_review`/`read_cooldown_records` بـ Postgres الحي (الواجهة جاهزة — الadapters حقن).
- **لاحقاً-2**: build_enhanced_sentiment_response مع التقارير المجدولة (مؤجل من P0-13 إلى دورة التقارير P3).
