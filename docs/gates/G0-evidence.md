# حزمة أدلة بوابة G0 — 2026-09-13

> **الجلسة:** P0-16 (الرقم 21 وفق الفهرس الرقمي §8) · **الفرع:** core-v2 · **HEAD وقت الجمع:** `c27c049afb24f1960a656e2e5f6b29136397b88a`
> **المرجع الحاكم:** الخطة الأم §5.3 (البنود السبعة — كلها إلزامية) + بند التمرين الحاكم من P0-15 (G0-7).
> قاعدة الحكم: بند بلا دليل = FAIL افتراضياً. الأدلة الكاملة غير الحساسة في `docs/agent-artifacts/P0-16/`.

| البند (من الوثيقة الحاكمة §5.3) | الحد الإلزامي | النتيجة الفعلية | PASS/FAIL | الدليل (مخرجات/رابط) |
|---|---|---|---|---|
| 1. `ruff check . && ruff format --check . && pyright && pytest` خضراء بالكامل | صفر أخطاء + **≥ 300 اختبار** | ruff check: `All checks passed!` exit=0 · ruff format: `235 files already formatted` exit=0 · pyright (1.1.408): `0 errors, 0 warnings, 0 informations` exit=0 · pytest repo-wide منعزلة: **1265 passed, 44 deselected** في 44.64s | **PASS** | `docs/agent-artifacts/P0-16/quality-gates.txt` · `docs/agent-artifacts/P0-16/pytest-repowide.txt` |
| 2. `git grep -rEn "host.docker.internal\|:8001\|:8002\|:8003\|:8004\|:8005" core/ src/` → صفر | صفر نتائج | exit=1 (صفر نتائج) على core/ بـ`--untracked`؛ `src/` غير موجودة في الشجرة (`git ls-files src/` فارغ) — التوثيق مُصدَر في الملف | **PASS** | `docs/agent-artifacts/P0-16/grep-gates.txt` (قسم Item 2) |
| 3. `git grep -nE "0\.02\|0\.03\|threshold = 65" core/ --exclude-dir=tests` → صفر أرقام مكررة | صفر أرقام خارج params | exit=1 (صفر نتائج) على core/ خارج الاختبارات (`':!*tests*'` — مكافئ pathspec لـ`--exclude-dir` غير المدعومة في git grep، درس MEM-027) بـ`--untracked` | **PASS** | `docs/agent-artifacts/P0-16/grep-gates.txt` (قسم Item 3) |
| 4. مرجع توثيقي نشط واحد في `docs/` (الأرشيف مستثنى ومعرّف) | مرجع واحد لكل مجال | المصادر الحاكمة الأربعة حية في `docs/`: Master-Plan v2.0 + Agent-Execution-Plan + Execution-Starter-Guide + التدقيق؛ `docs/archive/` أرشيف معلَّم بmanifest في `docs/archive/README.md` (تأسس PRE-4)؛ مراجع مالك الحيّة في جذر المستودع (خارج docs/) | **PASS** | `git ls-files docs/` + `docs/archive/README.md` (قسم أرشفة PRE-4 في `docs/agent-reports/SESSION-PRE-4-source-of-truth-archive-readme.md`) |
| 5. سيناريو إسقاط DB أثناء القرار → لا صفقة + سجل + استمرار (من P0-6) | لا صفقة + سجل + استمرار | `TestDbDropScenario` (الإسقاط + أسلوب السائق المُصنَّف): **4 passed in 0.23s** — REJECT مصنَّف + تسجيل + استمرار النظام | **PASS** | `docs/agent-artifacts/P0-16/quality-gates.txt` (قسم pytest scenarios) · العقد: `core/pipeline/tests/test_risk_gate.py` |
| 6. سيناريو timeout فحص مخاطر → REJECT (من P0-6) | REJECT لا PROCEED | `TestTimeoutScenario`: **4 passed in 0.23s** (تشغيلة مشتركة مع البند 5) — timeout → تصنيف REJECT | **PASS** | نفس الأثر أعلاه (العقد: `core/pipeline/tests/test_risk_gate.py`) |
| 7. سيناريو فشل EOD → `trading_halt` يصمد عبر restart (من P0-15) | halt باقٍ + CRITICAL + رفض الدخول | `TestFailureDrillG0Seven` (التمرين الحاكم G0-7 الآلي بالكامل): **2 passed in 0.91s** — بيع مرفوض → FLATTEN_FAILED → trading_halt v0→1 → إقلاع كلي جديد → يرفض الإصدار ويستمر بالمحاولة → CRITICAL | **PASS** | `docs/agent-artifacts/P0-16/quality-gates.txt` · العقد: `core/monitors/tests/test_eod_flatten.py` |

**النتيجة الإجمالية: 7/7 PASS** — البوابة جاهزة للتوقيع.

إصدار params.yaml: **"0.7.0"** · sha256: `4b7fb11a3a006ad150abfd4589cf4078df3ce66fbc9b90dd09f484b68c742c9f` · إصدار الكود: commit `c27c049afb24f1960a656e2e5f6b29136397b88a` (فرع core-v2) — الأثر الكامل في `docs/agent-artifacts/P0-16/identity.txt`.

## تعارضات صيغة محسومة أثناء جمع الأدلة (لا تؤثر على المسند)

| الوثيقة تقول | المنفَّذ فعلياً | السبب |
|---|---|---|
| `git grep -rEn ... core/ src/` | `git grep --untracked -nE ... -- core/` + إثبات غياب `src/` | `-r` خيار GNU grep لا git grep؛ `src/` غير موجودة في الشجرة (كشف H1)؛ `--untracked` واجب أثناء جلسة أنشأت ملفات (MEM-031/033) |
| `git grep -nE ... core/ --exclude-dir=tests` | `git grep --untracked -nE ... -- core/ ':!*tests*'` | `--exclude-dir` غير معرفة في git grep — الإقصاء بpathspec magic (MEM-027، الحسم بالمسند لا الصيغة) |

## الحكم والانتقال

- أي FAIL كان يستوجب دورة إصلاح (`P0-16-Fx`) ثم إعادة فحص كاملة — لم يطرأ أي FAIL؛ لا جلسات إصلاح مطلوبة.
- **حالة التوقيع (الأصلية):** مغلقة — الحزمة الأصلية (`c27c049`) تجاوزت بلا توقيع ثم عادت لإعادة الفحص الكامل بعد P0-16-F1؛ **التوقيع الفعلي على حزمة إعادة الفحص أدناه** (E-C أُغلق 2026-09-15).

توقيع المالك: ~~____________~~ **موقّع عبر حزمة إعادة الفحص (P0-16-F2) — Osama Mohamed — 2026-09-15** (يُحفظ في manual_actions — الجدول يُنشأ مع أول تدوين P2-4؛ التوقيع موثق مؤقتاً أدناه وفي execution-log 2026-09-15)

---

# إعادة الفحص بعد P0-16-F1 — جلسة P0-16-F2 — 2026-09-15

> **الجلسة:** P0-16-F2 · **الفرع:** core-v2 · **HEAD وقت الجمع:** `3681ecb4d68073871592f2626e67fc217bbcdbc7` (ما بعد P0-16-F1).
> **السبب:** مراجعة 2026-09-14 كشفت عبور G0 بلا توقيع؛ أُصلحت الأعطال عبر P0-16-F1، وتُعاد كتابة البوابة كاملة على الحالة المُصلَّحة (لا اكتفاء بالفروقات).
> **طريقة التنفيذ:** جلسة معزولة في worktree مستقل `F:/Trading-wt-p016f2` من `core-v2` — شجرة المالك على `main` لم تُلمس. قفل الجلسة مطبق (`.active-session` + سطر 🔄 في INDEX.md — MEM-011).
> قاعدة الحكم نفسها: بند بلا دليل = FAIL افتراضياً. الأدلة غير الحساسة في `docs/agent-artifacts/P0-16-F2/`.

## البنود السبعة

| # | البند (من الوثيقة الحاكمة §5.3) | النتيجة الفعلية على `3681ecb` | PASS/FAIL | الدليل |
|---|---|---|---|---|
| 1 | `ruff check . && ruff format --check . && pyright && pytest` خضراء بالكامل | ruff check: `All checks passed!` exit=0 · ruff format: `238 files already formatted` exit=0 · pyright (1.1.408): `0 errors, 0 warnings, 0 informations` exit=0 · pytest repo-wide منعزلة: **1277 passed, 59 deselected** in 98.79s | **PASS** | `docs/agent-artifacts/P0-16-F2/g0-1-ruff.txt` · `g0-1-format.txt` · `g0-1-pyright.txt` · `g0-1-pytest.txt` |
| 2 | grep الإرث `host.docker.internal\|:8001..:8005` في `core/ src/` → صفر | `git grep --untracked -nE 'host\.docker\.internal\|:8001\|:8002\|:8003\|:8004\|:8005' -- core/ src/` → exit=1 (صفر نتائج)؛ و`src/` غير موجودة (tracked: 0، وعلى القرص: غائبة) | **PASS** | `g0-2-grep-legacy.txt` |
| 3 | params المصدر الوحيد (أنماط الأرقام السحرية) → صفر خارج tests | `git grep --untracked -nE '0\.02\|0\.03\|threshold = 65' -- core/ ':!*tests*'` → exit=1 (صفر نتائج — pathspec magic، درس MEM-027) | **PASS** | `g0-3-params-gate.txt` |
| 4 | مرجع توثيقي حاكم واحد في docs/ (إغلاق 152) | نسخة حاكمة واحدة v1.1 (`docs/MATS-Agent-Execution-Plan.md`)؛ نسختا v1.0 في `docs/archive/old-plans/` فقط بلافتة SUPERSEDED؛ تطابق بايت (sha256 واحد `3141b437…`) مع النسخة الموقّعة خارج docs/ | **PASS** | `g0-4-single-reference.txt` |
| 5 | سيناريو إسقاط DB أثناء القرار → لا صفقة + سجل + استمرار | عقد `core/pipeline/tests/test_risk_gate.py`: **11 passed** — REJECT مصنَّف + سجل + استمرار (المشتركة مع البندَين 6-7: 29 passed إجمالاً) | **PASS** | `g0-6-7-scenarios.txt` |
| 6 | timeout فحص المخاطر → REJECT | ضمن العقد نفسه (timeout → تصنيف REJECT `RISK_CHECK_UNAVAILABLE`) — **11 passed** | **PASS** | `g0-6-7-scenarios.txt` |
| 7 | تمرين EOD الحي: فشل → halt في Postgres → restart كامل → رفض دخول مقروء من القاعدة (يُمنع `live_state_read_skipped` في السجل الملصوق) | إعادة بناء الصورة من الشجرة → إقلاع نظيف (`new_entries_refused:false`) → فشل EOD مكتوب عبر `SystemStateStore.freeze_halt` الحقيقية (expected_version=0 → version_after=1، won=True، reason=EOD_FLATTEN_FAILED) → صف `trading_halt` حي في Postgres → **إعادة تشغيل كاملة للحاوية** → `CRITICAL trading_halt_boot reason=EOD_FLATTEN_FAILED` + `/health`: `new_entries_refused:true, halt_reason:"EOD_FLATTEN_FAILED"` — **صفر `live_state_read_skipped/failed` في السجل كله** | **PASS** | `g0-7-live-drill.txt` · العقد الآلي الحاكم `TestFailureDrillG0Seven` ضمن `core/monitors/tests/test_eod_flatten.py` (**18 passed**) |

**ملاحظة صياغة للبند 7:** المسند نُفِّذ حرفياً: **فشل** → **كتابة halt في Postgres** عبر كود المتجر الحقيقي → **restart كامل** → **رفض دخول مقروء من القاعدة**. شرط «يُمنع ظهور `live_state_read_skipped` في السجل الملصوق» فرضته الفجوة بين المسند والتمرين الآلي في P0-16، وتحقق فعلياً (سطر إثبات صريح في نهاية الأثر). التمرين الآلي الحاكم من P0-16 (`TestFailureDrillG0Seven`) أخضر كذلك — المسارَان كلاهما مغطى.

## أدلة التدعيم الأربعة

| # | الدليل | النتيجة | PASS/FAIL | الدليل |
|---|---|---|---|---|
| A | append-only: رفض UPDATE/DELETE الحي (10×/10×) على جداول التدقيق | **15/15 اختباراً** بصف `mats_app` (يحاول ويفشل — Permission denied) + مجموعة ضبط المالك (تنجح) — `15 passed, 36 deselected in 1.74s` على شبكة مشروع matsfix المعزول | **PASS** | `support-a-append-only.txt` |
| B | صفر أسرار في التاريخ: مسح `--all` بأنماط المفاتيح → صفر حقيقي | 11 تطابقاً مصنفاً بالكامل: كلها عائلة الـplaceholder الموثق `change-me-…` (إثبات منطقي على مستوى أجزاء DSN الثلاثة، بلا طباعة أي قيمة) — صفر أسرار حقيقية؛ الـ`.env` المحلي يستعمل الـplaceholder عمداً (حزمة محلية بلا منافذ منشورة) | **PASS** | `support-b-secret-scan.txt` · `support-b-classification.txt` · `support-b-verdict-refined.txt` |
| C | pyright يشمل core/ (ألصق config + صفر أخطاء) | كتلة `include = ["app", "agents", "core", ...]` كاملة ملصوقة — `core` ضمن النطاق (إغلاق debt 153) · **`0 errors, 0 warnings, 0 informations`** | **PASS** | `support-c-pyright-scope.txt` · `g0-1-pyright.txt` |
| D | strategy/ بلا import config (اختبار بنيوي أخضر) | `core/strategy/tests/test_no_params_reads.py`: **2 passed** — حارس AST الحي + اختبار العَلَم الذاتي (الإثبات الديناميكي أن الحارس يعلِّم ما يمنعه) | **PASS** | `support-d-strategy-purity.txt` |

## الاتساق الرقمي 1277/59 مقابل توثيق F1 (1277/56) — محسوم

- الممرَّر متطابق بالضبط: **1277 = 1277**.
- الفرق في المستبعد فقط: 59 الآن مقابل 56 في توثيق إغلاق F1. الجذر: عدّاد `integration` عند كتابة توثيق F1 أُخذ من **مسودة قبلية لملف البوابة** (12 حالة، قبل إعادة الكتابة النهائية بمحرك Mimosa — لاحقاً commit `eaf98a4`)؛ عند `eaf98a4` الجرد الكامل هو **59 أصلاً** (15+13+4+18+9). لا اختبارات integration أُضيفت بعد الفحص الأول — الفرق توثيقي بحت لا سلوكي.

## هوية الحزمة (params + commit)

- إصدار params.yaml: **"0.7.0"** · **sha256 لمحتوى المستودع** (`git cat-file blob HEAD:params.yaml`): `4b7fb11a3a006ad150abfd4589cf4078df3ce66fbc9b90dd09f484b68c742c9f` — **مطابق تماماً لحزمة P0-16 الأصلية** (فرق شجرة العمل `2a1db605…` هو إعادة كتابة CRLF من `autocrlf` — لا اختلاف محتوى).
- بصمة runtime للتطبيق (من `/health` في التمرين الحي): `c58092a4864063ff374a058bc4559435aedb5234d9e7204138e5bd2b73595f5d` — **مطابقة بايت لما سجّله تمرين F1 على نفس الالتزام** (توافق عبر جلستين مستقلتين).
- إصدار الكود: commit **`3681ecb4d68073871592f2626e67fc217bbcdbc7`** (فرع core-v2 — ما بعد P0-16-F1).

## عيوب بيئية أثناء التنفيذ (شفافية — لا تمس المسند)

1. `.venv` غائب في worktree جديد → فشل أول pyright (psycopg لا يُحل) — عولج بجَنكسون إلى الـvenv الحقيقية **قبل أي حكم على الكود** (درس MEM-034: تطبيع البيئة أولاً).
2. أول تمرين حي اشتغل بلا override المنفذ (مسار F1 غير موجود في worktree) → بروفة بلا أثر؛ أُعيد ضبط قاعدة التمرين وأُعيد التشغيل كاملاً بالـoverride.
3. `grep -oP` يفشل تحت locale الـGit Bash → كلمة السر لم تصل لسكربت الكتابة (`fe_sendauth`) — استُبدل بمستخرج sed.

كلها عيوب بيئة/تنفيذ بواسطة الجلسة، صفر منها عيب كود — والأثر الملصوق للتمرين الحي هو للتشغيلة النهائية الكاملة الناجحة.

## نتيجة الحزمة

- **البنود السبعة: 7/7 PASS** · **أدلة التدعيم: 4/4 PASS** — كلها بأدلة معاد إنتاجها من الشجرة عند `3681ecb` (سكربتات الحزمة محفوظة في `docs/agent-artifacts/P0-16-F2/`).
- **حالة التوقيع: ✅ موقعة من المالك — Osama Mohamed — 2026-09-15** (params "0.7.0" · commit `3681ecb`). **tag `v0.2.0-base` أُنشئ على `3681ecb` بعد التوقيع** (الوسم الوحيد في المستودع). لا push — E-A قائم (الريموت 404؛ والدفع بعد فتحه يتطلب `--force` لسبب إعادة كتابة التاريخ).

### سطر manual_actions المُسجَّل بعد التوقيع

> تأخر توقيع G0: كشفت مراجعة 2026-09-14 عبورها بلا توقيع؛ أُصلحت عبر P0-16-F1 وأُعيد الفحص كاملاً في P0-16-F2.

سُجّل أعلاه في `docs/execution-log.md` (2026-09-15) — **التدوين المؤقت الأول**: جدول `manual_actions` الفعلي ملكية P2-4 (§14.3 لم يُنشأ بعد) وسيعتمد هذا السطر أول تدوين فيه.

### توقيع المالك

| البند | القيمة |
|---|---|
| الاسم | **Osama Mohamed** |
| التاريخ | **15 / 09 / 2026** |
| params_version | 0.7.0 |
| بصمة params (sha256 لمحتوى المستودع) | `4b7fb11a3a006ad150abfd4589cf4078df3ce66fbc9b90dd09f484b68c742c9f` |
| بصمة params (runtime fingerprint) | `c58092a4864063ff374a058bc4559435aedb5234d9e7204138e5bd2b73595f5d` |
| commit | `3681ecb4d68073871592f2626e67fc217bbcdbc7` (core-v2) |
| التوقيع | **«راجعت حزمة G0 المُعاد فحصها وأوقّعها — Osama Mohamed — 2026-09-15 — params 0.7.0 — commit 3681ecb»** (نص توقيع المالك في أمر التنفيذ 2026-09-15 — يُنقل للتدوين الأول في جدول manual_actions عند إنشائه P2-4) |

التسلسل المنفَّذ بعد التوقيع (2026-09-15): commit `df9fc46` لتغييرات F2 ← `git tag v0.2.0-base 3681ecb` ← سطر manual_actions أعلاه ← تحديث INDEX/progress/الذاكرة (MEM-052) ← تحرير القفل (حذف `.active-session` + إزالة سطر 🔄).
