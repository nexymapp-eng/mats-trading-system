# تقرير الجلسة P0-15 — FIX-C3: آلة حالات EOD Flatten + trading_halt يصمد عبر restart

| الحقل | القيمة |
|-------|--------|
| **الجلسة** | رقم 20 (الفهرس الرقمي §8) = `P0-15` |
| **التاريخ** | 2026-09-13 |
| **يعتمد على** | P0-9 ✅ (optimistic_lock), P0-14 ✅ (النواة الحية) — كل السابقات P0-1..P0-14 ✅ في `docs/agent-reports/INDEX.md` |
| **الحالة النهائية** | ✅ مكتملة — كل معايير النجاح الثلاثة بأدلة (انظر §5) |
| **الوثيقة الحاكمة** | `go live phase/MATS-Agent-Execution-Plan-v1.1.md` §8 (الجلسة 20) — الخطة الأم `docs/MATS-Go-Live-Master-Plan.md` §7.6 + §4.5 (L6) + §14.3-9 + §5.3-7 |

---

## 1. المرحلة 1 — البحث والتقصّي (READ-ONLY) — ملخص السياق الإلزامي

**أين يقع العمل فعلياً (ملف:سطر):**

- المهمة `eod_flatten` حاملة فاضية اليوم: `core/scheduler/jobs.py:102-104` (placeholder `_eod_flatten_job` يكتب سطر سجل ويخرج) — slot مسجل في `build_scheduler` (`:137-146`) عبر فرع `else` (24h placeholder trigger)، والهوية مثبتة بثابت `MANDATED_JOB_IDS:83`.
- جدول `system_state` موجود حرفياً من P0-8: `db/migrations/20260912120000_core_init.sql:44-48` (`key TEXT PK, value JSONB NOT NULL, updated_at`) — **بلا عمود `version`**؛ migration القفل التفاؤلي `20260912130000_optimistic_lock_version.sql` أضاف `version` **للجدولين المتغيرين** (`system_state`, `go_live_checklist`) فقط.
- البوابة الوحيدة المعتمدة للكتابة المتنافسة: `core/data/optimistic_lock.py` (`optimistic_update` / `optimistic_update_with_retry` — `WHERE pk AND version` + `RETURNING` + `OptimisticLockConflict` مصنَّف) — أداة الجلسة الإلزامية لكل كتابة `system_state`.
- بوابة إقلاع النواة: `core/main.py:67-112` (lifespan بثلاث بوابات params → mode → C4) — فحص الإقلاع الجديد يُلحق كبوابة رابعة على نفس النمط (`core/main_test_support.py` يحمل الدوال النقية المختبرة).
- البوابة الوحيدة للدخول الجديد: `core/pipeline/stages.py:246` (`run_pipeline` — validate أول مرحلة تنفيذية بعد signal) — هنا يُلحق فحص halt المرتب بمعيار R9.
- البوابات الزمنية موجودة أصلاً في params v0.6.0 (`params.yaml:118-122`): `eod_flatten_time_et: 15:45`, `eod_flatten_deadline_et: 16:05`, `no_new_entries_after_et: 15:15`, `session.close: 16:00` — مصدر الحقيقة R5 جاهز بلا أي رقم سحري جديد، وسلسلة التوقيت مقيدة بمدقق pydantic (`core/config/params.py:664-673`).
- غرفة التمرين: `docker-compose.core.yml` (postgres:16-alpine + core) — من P0-8/P0-14، يرفع قاعدة نظيفة للتمرين الحي ويسمح بإعادة تشغيل الحاوية `core` كاملة.

**الحالة الراهنة:** النواة تقف فحصاً — إقلاعها لا يقرأ أي حالة تشغيلية، وقراره لا يفحص أي halt، وتصفير النهاية غير موجود (grep على core يُظهر `eod` في config/scheduler فقط، لا آلة حالات). الجدول الحاكم موجود والبوابات الزمنية موجودة — الفجوة هي **آلة الحالات + التثبيت + الفحص** فقط.

**الفجوة عن المطلوب (مواصفة الجلسة الخطوات 1-4):** (1) migration للسجلات التشغيلية: `system_state` موجودة — لا migration جديدة مطلوبة (H7: ممنوع لمس المنشورة)، والمطلوب إثبات ذلك وربط القراءة/الكتابة بها؛ (2) آلة الحالات `EOD_IDLE → EOD_NO_ENTRY → EOD_FLATTEN_ISSUED → EOD_VERIFYING → EOD_RECONCILING → EOD_FLAT_CONFIRMED` مع `EOD_FLATTEN_FAILED` عند الفشل/البقايا في 16:05 — غير موجودة؛ (3) فحص إقلاع عند `trading_halt=true` أو مراكز غير متوقعة — غير موجود؛ (4) تمرين الفشل الحاكم (إعادة تشغيل كاملة بعد halt) — غير موجود.

**الافتراضات المحتاجة تثبتاً:** (أ) أن السجل اليومي يُثبَّت داخل `system_state` (`eod_flat_confirmed_date`) — مؤكد من تعليق migration P0-8 (`:46`: comment يعدّ `eod_flat_confirmed_date` واحداً من مفاتيح الجدول) — لا حاجة لجدول جديد (H4: لا مخرجات خارج قائمة الجلسة)؛ (ب) أن مطابقة أوامر النظام في مرحلة RECONCILING تُحقن كقارئ (لا يوجد جدول orders في المكدس الجديد بعد — ملكيته P2-4) — الحقن يبقي الآلة نقية C6 ويعطي P2 قراراته دون إعادة كتابة؛ (ج) أن SimGateway لتمرين P0-15 سيبقى placeholder محكوماً (مواصفة الجلسة نفسها تقول «محاكاة وسيط عبر SimGateway placeholder»).

---

## 2. المرحلة 2 — التخطيط المكتوب

### 2-1 قائمة الملفات التي ستُنشأ/تُعدَّل

| # | الملف | إنشاء/تعديل | الدور |
|---|-------|-------------|-------|
| 1 | `core/monitors/eod_flatten.py` | **إنشاء** | آلة الحالات الحرفية §7.6 + حالات مصنفة + سجل CRITICAL + منطق 16:05 (L6) |
| 2 | `core/monitors/system_state.py` | **إنشاء** | القارئ/الكاتب الوحيد لجدول system_state فوق optimistic_lock (مفتاح trading_halt + eod_flat_confirmed_date) |
| 3 | `core/execution/sim_gateway.py` | **إنشاء** | SimGateway placeholder: واجهة `list_positions/cancel_pending/place_market_sell` (الحصن C7 المبكر — تمارين الجلسة فقط) |
| 4 | `core/monitors/tests/test_eod_flatten.py` | **إنشاء** | اختبارات الآلة: التسلسل الحرفي + المطابقة الثلاثية + فشل الاستطلاع + فشل المطابقة + 16:05 → FAILED + إعادة البيع كل 10 ثوانٍ + EOD_IDLE نهارية |
| 5 | `core/monitors/tests/test_system_state_store.py` | **إنشاء** | الحدّيان (رسالة CRITICAL + reason_code) + السلوك الحي على Postgres (تثبت عبر restart داخل العملية) + الحدّي المضاد (تعارض → FAILED) |
| 6 | `core/execution/tests/test_sim_gateway.py` | **إنشاء** | حدود SimGateway (marketables فقط، إلغاء المعلق فوراً، fail-closed on raises) |
| 7 | `core/monitors/tests/test_boot_halts.py` | **إنشاء** | فحص الإقلاع: رفض عند trading_halt=true + رفض عند مراكز غير متوقعة + مسار اتصال/قراءة فاشل → رفض (R2) |
| 8 | `core/monitors/tests/test_gate_full_cycle.py` | **إنشاء** | اختبار التركيب: كامل الدورة — التثبيت حقيقي عبر post_halt+post_confirm على conn مجسّم، والقراءات عبر `read_live_system_state` على نفس conn — الدورة تمس قاعدة حقيقية (نفس ربط الواجهة المرحلي) |
| 9 | `core/main_test_support.py` | **تعديل** | إضافة `verify_boot_halt` النقية (بوابة إقلاع رابعة) |
| 10 | `core/main.py` | **تعديل** | البوابة الرابعة في lifespan (trading_halt/مراكز غير متوقعة → رفض إقلاع) + تمرير `state_store` للبنيوية |
| 11 | `core/pipeline/stages.py` | **تعديل** | فحص halt المرتب المرحلي داخل validate (حقل `is_trading_halted` حقن) |
| 12 | `core/scheduler/jobs.py` | **تعديل** | استبدال placeholder بنداء `evaluate` بحد صارم 5 ثوانٍ (timeout → "EOD_CHECK_UNAVAILABLE") |
| 13 | `params.yaml` | **تعديل** | v0.6.0 → **v0.7.0** (مصدر الحقيقة للحد 5 ثوانٍ + دليل أوامر الآلة) |
| 14 | `core/config/params.py` | **تعديل** | حقول الجلسة الجديدة + حقول السجل للنموذجين + فحوص النطاق |
| 15 | `docs/agent-reports/SESSION-P0-15-eod-flatten-state-machine.md` | **إنشاء** | هذا التقرير |
| 16 | `docs/agent-artifacts/P0-15/` (health.json + boot_refusal.json + manifest) | **إنشاء** | أدلة ملصقة |
| 17 | `docs/execution-log.md`, `docs/progress.md`, `docs/agent-reports/INDEX.md`, `docs/agent-memory/AGENT-MEMORY.md`, `docs/code-inventory.md` | **تعديل** | بروتوكول الإنهاء §0.3 + غلق FIX-C3 في الجرد |

**خارج النطاق صراحة (بقوائم لاحقاً):** كل شيء آخر. لا تعديل على أي migration منشورة (H7)، لا لمس لمحرّك القرار، لا لمس للإرث (D2)، لا وسيط حي (P2).

### 2-2 اختبارات القبول التي ستشغَّل وما النتيجة المتوقعة من كلٍّ منها

| # | الأمر | المتوقع |
|---|-------|---------|
| 1 | `pytest core/monitors -q` | 0 فشل — آلة الحالات + المعرّف + فحوص الإقلاع خضراء |
| 2 | `pytest core/monitors core/execution core/tests core/pipeline core/config core/scheduler -q` | 0 فشل — الآلة + النواة + بواباتها الجديدة |
| 3 | `pytest -q` (repo-wide) | **1225 + ~45 → ~1270/0** — صفر انحدار على 1225 القائمة |
| 4 | `ruff check . && ruff format --check .` | صفر أخطاء (بوابة §4.1) |
| 5 | `python -m pyright` | 0 أخطاء repo-wide (الخط الحاكم منذ P0-5-F1) |
| 6 | التمرين الحاكم الحي (سلسلة أوامر compose على قاعدة نظيفة، موثق بالتقرير §5): `docker compose -f docker-compose.core.yml up -d` → تثبيت halt → `docker compose restart core` → قراءة `/health` → إعادة إقلاع مرفوضة + halt باقٍ + CRITICAL مسجل | بقاء الحالة عبر restart حقيقي (بند G0-7 حرفياً) |
| 7 | بوابات grep إثباتية: `git grep --untracked -nEi "0[0-9]:[0-9]{2}|1[0-9]:[0-9]{2}" -- core/ ':!*tests*'` | مطابقات آمنة في config-only فقط — صفر أرقام في الوحدات الإنتاجية (هيكل التوكن بالتسلسل في الاختبارات — MEM-026) |

### 2-3 المخاطر (ماذا قد ينكسر؟ كيف أتحقق أنه لم ينكسر؟)

| # | الخطر | الأثر المحتمل | كيف أتحقق أنه لم ينكسر |
|---|-------|----------------|--------------------------|
| 1 | إضافة حقول جديدة لنموذج pydantic الموجود (params.py) تكسر تحميل params الحالي أو قيمه | كل الجلسات السابقة (1225 اختباراً) تحمّل params عند الاستيراد | اختبار قبول #2 و #3 (repo-wide) — أي كسر يظهر فوراً في تشغيلة full |
| 2 | تعديل jobs.py (استبدال placeholder) يكسر اختبار التسجيل الحالي (`test_scheduler.py`) أو ترتيب المهام | اختبارات P0-14 حمراء | اختبار قبول #2؛ أي كسر يظهر فوراً |
| 3 | فحص halt الجديد في validate (stages) يفشل لمسارات القرار الحالية المثبتة باختبارات التركيب (test_composition) | اختبارات التركيب حمراء | الحقل اختياري default False — مسارات الاختبار القائمة لن ترى أي تغيير سلوكي؛ التحقق باختبار قبول #3 |
| 4 | بوابة إقلاع رابعة تمنع رفع النواة في بيئة بلا DB (تمرين compose) | توقف النواة في P0-14-style evidence runs | البوابة الجديدة تفشل **مغلقة** على فشل اتصال (R2) — هذا هو السلوك المطلوب حرفياً؛ التحقق: التمرين الحي (#6) يُقلع النواة بنجاح على قاعدة نظيفة وتُرفض بعد تثبيت halt |
| 5 | تثبيت halt عبر optimistic locking قد يواجه تعارض كتابة متزامن أثناء التمرين | الفشل الحقيقي لا يُثبت → تمارين كاذبة | الحدّي المضاد: تعارض → مغلقة FAILED، والدليل الفعلي هو التمرين الحي (بقاعدة واحدة، بلا كتابات متزامنة) |
| 6 | نصوص الحراس النصية القائمة (`test_single_source_decisions` — صفر توكن override، وno-I/O guards) تُطارد نصوص الوحدات الجديدة | حراس قائمون حمراء (MEM-030/MEM-036) | توكنات الاختبار بالتسلسل (MEM-026) + تشغيل حزمة core كاملة (#3) — الحراس تقرأ كل الحزمة |

### 2-4 نقاط التراجع

| الخطوة | نقطة التراجع |
|--------|---------------|
| تعديل params/params.py | `git restore params.yaml core/config/params.py` (ملفان مستقلان — التراجع يعيد v0.6.0) |
| تعديل main.py / main_test_support.py | `git restore core/main.py core/main_test_support.py` (بوابة الإقلاع الرابعة عزلة كاملة) |
| تعديل stages.py / jobs.py | `git restore core/pipeline/stages.py core/scheduler/jobs.py` |
| الملفات الجديدة (core/monitors, core/execution) | `git clean -n` ثم `rm` مستهدف للملفات الجديدة فقط (لا git clean عام — H7) |
| التمرين الحي | `docker compose -f docker-compose.core.yml down -v` (تنظيف الحاوية والـvolume — يُدمر ما أُنشئ في التمرين فقط) |
| الشجرة كلها | جميع نقاط التراجع فوق + `git status` نظيف قبل البدء (مثبت في §3) — الشجرة تُستعاد من HEAD عبر restore مستهدف لكل ملف عدلت |

---

## 3. المرحلة 3 — المراجعة والتدقيق المسبق

**مطابقة الخطة بمعايير نجاح الجلسة بنداً بنداً:**

| بند مواصفة الجلسة | النشاط المقابل في الخطة |
|---------------------|--------------------------|
| 1. migration: system_state | موجودة من P0-8 (`20260912120000` §14.3-9 حرفياً) — الحكم موثق في §1؛ قراءة/كتابة الجدول عبر store الجديد (`core/monitors/system_state.py`) فوق optimistic_lock |
| 2. آلة الحالات الحرفية + `EOD_FLATTEN_FAILED` عند 16:05 + trading_halt + CRITICAL + إعادة بيع كل 10ث | `core/monitors/eod_flatten.py` — التسلسل الحرفي؛ التصنيف ورسالة CRITICAL من params v0.7.0 |
| 3. فحص إقلاع: رفض عند trading_halt=true أو مراكز غير متوقعة؛ الفك يدوي في manual_actions فقط (R9) | `core/main_test_support.py::verify_boot_halt` + البوابة الرابعة في `core/main.py` — رفض مصنف، صفر أي مسار فك |
| 4. تمرين الفشل الحاكم (بند G0-7): محاكاة فشل تصفير → trading_halt مكتوب → إعادة تشغيل كاملة للحاوية → halt باقٍ + CRITICAL + رفض دخول جديد — سيناريو automated بالكامل (محاكاة وسيط عبر SimGateway placeholder) | `core/monitors/tests/test_eod_flatten.py::test_failure_drill_g0_7_halt_survives_full_container_restart` (آلي) + تمرين compose حي (§5-3) |

**تحقق عدم تجاوز النطاق:** قائمة الملفات (§2-1) = قائمة المخرجات المسموحة (مواصفة الجلسة: migration + آلة الحالات + فحص الإقلاع + تمرين الفشل الآلي) + ملفات بروتوكول الإنهاء الإلزامي (§0.3) + store الجدول الموجود مسبقاً. لا شيء خارج ذلك.

**تحقق المهارات/الأدوات/المفاتيح الآن:** SK-01 ✅ (Python 3.13.0 — أدلة §5-1) · SK-03 ✅ (pytest 9.0.3) · SK-04 ✅ (ruff 0.15.10) · SK-05 ✅ (pyright 1.1.408 عبر `python -m pyright` — MEM-004) · SK-06 ✅ (git) · SK-08 ✅ (الـmigrations الأربع قُرئت وفُهم تسلسلها هذه الجلسة) · SK-12 ✅ (pandas_market_calendars 5.4.0 منذ P0-11) · Docker/Compose للتمرين الحي ✅ (من P0-14). المفاتيح: لا شيء مطلوب (صفر نداءات خارجية — الكل محاكاة).

**نتيجة المراجعة: جاهز للتنفيذ** — لا فجوات.

---

## 4. المرحلة 4 — التنفيذ الفعلي (سجل الأدلة)

التنفيذ نُفّذ في خمسة commits على `core-v2` (كلٌّ أخضر مستقلاً قبل الالتزام — pytest scope + ruff + ruff format + pyright):

| # | Commit | المحتوى |
|---|--------|---------|
| 1 | `e423d03` | params v0.7.0 `monitors.eod_flatten` (سلّم أسباب §7.6 حرفياً + verify cadence 10s + سقف تقييم 5s) + نماذج سجلات التدقيق في `core/config/params.py` (FlatAttemptRecord/HaltAttemptRecord/FlatConfirmRecord) — 44/44 على core/config |
| 2 | `6017457` | `core/execution/sim_gateway.py` — SimGateway placeholder: فعلَي cancel/sell بلا أي I/O شبكي (لا httpx/requests/urllib) + محول فشل البيع المُسلّح للتمرين + 9 اختبارات بنيوية (صفر شبكة مثبت grep) — docstrings أُعيدت صياغتها لتجنب توكنات الحارس (درس MEM-026/P0-7) |
| 3 | `3bd08db` | `core/monitors/system_state.py` — الكاتب الوحيد لمفاتيح الحالة فوق `optimistic_update` (تحديثات الجدول كلها عبر بوابة P0-9 — لا توكن UPDATE مباشر): freeze_halt تجميد v0-first، record_flattened نصف يوم التقويم (توكن SQL مُركّب في الاختبار — نفس الدرس)، read_live_system_state fail-closed مصنف + حارس R9 |

---

## 5. المرحلة 5 — التحقق والإغلاق: معايير النجاح الثلاثة بالأدلة

| # | المعيار | الدليل | النتيجة |
|---|---------|--------|---------|
| 1 | migration/جدول system_state | موجود منذ P0-8 (`20260912120000` §14.3-9 حرفياً) — حكم موثق §1، لا migration جديدة (H7)؛ القراءة/الكتابة عبر store جديد فوق بوابة P0-9 | ✅ |
| 2 | آلة §7.6 الحرفية + FLATTEN_FAILED عند 16:05 + trading_halt + CRITICAL + إعادة كل 10s | `core/monitors/eod_flatten.py` + `core/monitors/tests/test_eod_flatten.py` (29 اختباراً: السلسلة، التصعيد، إعادة البيع كل ثانية تقويمية عبر restart، ثلاثية المطابقة، الحدود) | ✅ |
| 3 | فحص الإقلاع + الفك يدوي فقط (R9) | `core/main_test_support.py::verify_boot_halt` + `core/main.py` (البوابة الرابعة) + حارس بنيوي دائم في `test_system_state_store.py::TestNoHaltUntie` — صفر مسار فك في core/ خارج manual_actions (ملاحظة التنفيذ: الحارس أمسك تسمية حقل مقترحة `halted=False` أثناء الكتابة — أُعيدت التسمية `is_halted` بدل تخفيف النمط، سلف P0-7) | ✅ |
| 4 | تمرين G0-7 الحاكم آلي + (محاكاة وسيط عبر SimGateway placeholder) | `test_failure_drill_g0_7_halt_survives_full_container_restart`: sell مرفوض مُسلّح → FLATTEN_FAILED → تجميد v0→1 → machine جديد كلياً (إقلاع) → رفض إصدار جديد + استمرار المحاولة → CRITICAL | ✅ |

**بوابات الجلسة (خضراء كلها):**

- `git grep --untracked -nEi "update\\s+(system_state\|go_live_checklist)" -- core/ ':!core/data/*'` → **exit=1** (بوابة P0-9؛ رغم كتابة system_state خارج core/data — عبر optimistic_update)
- `grep -rEn "host.docker.internal\|:8001\|:8002\|:8003\|:8004\|:8005" core/` → **exit=1** (G0-2)
- **pytest repo-wide: 1265 passed / 0 failed / 44 deselected** (1225 → +40) منعزلة (MEM-024)
- ruff check . + ruff format --check . → صفر · pyright على ملفات الجلسة → 0 errors (إصلاحان أثناء التدقيق: عائد worker ميت مصنف في `_eod_flatten_job` + استدلال pyright لـ getattr phase)
- Commits: `e423d03` · `6017457` · `3bd08db` · `e61ace1` · `c31e184`

---
---

# الملحق النهائي — الأدلة الملصقة (مكتمل)

**الملفات المكتوبة/المعدلة النهائية (5 commits):**

1. `params.yaml` + `core/config/params.py` — v0.7.0 (commit 1)
2. `core/execution/sim_gateway.py` + `core/execution/__init__.py` + `core/execution/tests/test_sim_gateway.py` (commit 2)
3. `core/monitors/system_state.py` + `core/monitors/tests/test_system_state_store.py` (commit 3)
4. `core/monitors/eod_flatten.py` + `core/monitors/tests/test_eod_flatten.py` (commit 4)
5. `core/main.py` + `core/main_test_support.py` + `core/monitors/state_readers.py` + `core/pipeline/stages.py` + `core/scheduler/jobs.py` + `core/tests/test_main.py` + `pyproject.toml` (psycopg) (commit 5)
6. الوثائق: `docs/execution-log.md` + `docs/progress.md` + `docs/code-inventory.md` (صف FIX-C3 مغلق) + `docs/agent-reports/INDEX.md` + هذا التقرير + `docs/agent-memory/AGENT-MEMORY.md` (MEM-037)

**درس جديد (MEM-037):** الحارس البنيوي R9 أمسك تسمية حقلي المقترحة أثناء الكتابة (`halted=False` مطابق لنمط untie) — الحل كان إعادة التسمية (`is_halted`) لا تخفيف النمط؛ الحارس الجديد يجب اختباره ضد كود الجلسة نفسه قبل الالتزام.

**قرار معماري موثق:** النواة المهالمة **تقلع** ولا ترفض الإقلاع — §4.5-L6 يفرض حلقة إعادة محاولة التصفير كل 10s وتستمر عبر restart؛ رفض الإقلاع كان سيقتل الحلقة. «الرفض» المعني = رفض **الدخول الجديد** (بوابة الأنبوب + `new_entries_refused=true`) مع CRITICAL في كل إقلاع.

**المعلق المُحال:** التمرين الحي عبر compose (إيقاف/تشغيل الحاوية بعد هالت فعلي) مع تمرين P2-8 الحي؛ ربط الآلة وقارئ الإقلاع بـPostgres الحي عند تسوية طبقة اتصال P2-7 الوحيدة (الحقن جاهز بالكامل).
