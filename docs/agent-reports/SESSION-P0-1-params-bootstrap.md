# تقرير الجلسة P0-1 — فرع core-v2 + params.yaml v0.1 + محمّل المعاملات الموثق

| الحقل | القيمة |
|---|---|
| الجلسة | `P0-1` (الرقم التسلسلي 06 من 53) — أول جلسة في مسار P0 |
| التاريخ | 2026-09-11 |
| يعتمد على | PRE-5 ✅ (`f2199ed`) |
| الفرع | `core-v2` (جديد، من `clean-main@f2199ed`) |
| الحالة | ✅ مكتملة |
| الوكيل | Buffy (Codebuff) — وكيل وحيد (قفل `.active-session`) |

---

## 1 — ملخص السياق (المرحلة 1)

**المصادر المقروءة**: الذاكرة كاملة (MEM-001..016 — مرشح git/tests/docs/security) · الخطة §3.1-3.2 (نواة واحدة) · §4.3 (القيم النهائية) · §4.4 (سلسلة الاشتقاق — لسياق جلسة P0-5) · §14.2 (مخطط params.yaml) · `pyproject.toml` كاملاً · `conftest.py` · `docs/code-inventory.md` (خريطة الثوابت القديمة).

**الوضع قبل الجلسة**: `clean-main@f2199ed` نظيف، 656/0 خضراء، مسار PRE مكتمل 5/5. لا `params.yaml`، لا `core/`، واختبارات المشروع تُجمع من `[agents, shared, tests]` فقط.

**الفرع**: `git checkout clean-main` (كان عليها) + `git pull` فشل — الريموت ما زال 404 (**E-A قائم منذ PRE-1**، موثق، لا يحجب هذا الجلسة لأن لا بند فيها يتطلب push) — ثم `git checkout -b core-v2` ✅.

**الفجوة الوحيدة المكتشفة**: مجلد `core/` الجديد **لن يُجمع** من pytest قبل إضافته لـ`testpaths` في pyproject — معالجة داخل الجلسة (مبرر موثق في §4).

## 2 — الخطة المكتوبة (المرحلة 2)

1. **الملفات**: إنشاء `params.yaml` · `core/config/params.py` · `core/config/tests/test_params.py` · `core/__init__.py` + 9 `__init__.py` للحزم المستهدفة (strategy/risk/compliance/advisor/pipeline/execution/scheduler/monitors/data + config) · تعديل `pyproject.toml` (testpaths + core) · تقرير + artifacts + تحديثات المنظومة.
2. **اختبارات القبول**: pytest core/config ≥5 أخضر (متوقع 20) · pytest كاملة بلا انحدار (متوقع 676) · ruff + format نظيفان · pyright صفر أخطاء على core/ · grep `uses_ai_signal` يظهر false · جدول مطابقة §4.3/§14.2.
3. **المخاطر**: كسر جمع الاختبارات القديمة (أثر testpaths → تحقق repo-wide) · انزياح قيمة عن §4.3 (→ جدول مطابقة + اختبارات قيم صريحة) · تسرّب أرقام سحرية (→ Model واحد لكل كتلة، صفر ثوابت خارج pydantic validators).
4. **نقاط التراجع**: commit واحد للتنفيذ على فرع جديد — `git restore`/`git checkout clean-main` يعيد الحالة؛ لا تعديل على أي ملف قائم إلا pyproject (سطر واحد).

**المرحلة 3 — المراجعة**: كل بند نجاح من مواصفة P0-1 يقابله نشاط (الجدول في §6). لا ملفات خارج قائمة المخرجات إلا تعديل pyproject المبرر. المهارات SK-01/03/06/14 مثبتة (python 3.13.0 · pytest 9.0.3 · pyyaml 6.0.3 · فرع موثق). **جاهز للتنفيذ.**

## 3 — التنفيذ (المرحلة 4)

| الخطوة | النتيجة |
|---|---|
| `core-v2` فرع جديد | ✅ (`db22e47` عليها) |
| `params.yaml` v0.1.0 حرفياً وفق §14.2 + §4.3 | ✅ — جدول المطابقة أدناه |
| `core/config/params.py` — pydantic v2، 14 كلاس، extra=forbid + frozen، أقفال R1/R7، سلسلة توقيت، بصمة sha256 | ✅ — pyright 0 |
| هيكل `core/` العشر حزم بـ`__init__.py` ووصف سطر | ✅ |
| 20 اختباراً (قيمة §4.3 كلها + meta + نطاقات + أقفال + توقيت + fail-closed IO) | ✅ |
| `pyproject.toml`: `testpaths += "core"` | ✅ مبرر: لا تُجمع اختبارات core بدونه — بند `pytest core/config` في مواصفة الجلسة نفسها يستلزم الجمع |

### جدول مطابقة params.yaml ↔ §14.2/§4.3 (معيار القبول الثاني)

| الحقل | §14.2/§4.3 | params.yaml | مطابقة |
|---|---|---|---|
| meta.version / changed_by / change_reason | إلزاميان + إصدار | "0.1.0" / "agent:P0-1" / bootstrap | ✅ |
| mode.paper_only / reference_equity | true / 1000.00 | true / 1000.00 | ✅ |
| market (calendar/timezone/session) | XNYS / America/New_York / 09:30-16:00 | نفسها | ✅ |
| risk.fraction | 0.02 | 0.02 | ✅ |
| sizing (method/stop_type/buffer/k) | risk_budget / market / 50 / 3.0 | نفسها | ✅ |
| position (max_concurrent/notional_pct/min_notional/overnight) | 4 / 0.40 / 50.00 / false | نفسها | ✅ |
| stops (daily/weekly/kill/3days) | 0.05 / 0.10 / 0.25 / pause | نفسها | ✅ |
| cooldown_after_daily_halt_hours | 4 | 4 | ✅ |
| execution (entry/slippage/eod/deadline/no_entries/tier) | marketable_limit / 15 / 15:45 / 16:05 / 15:15 / primary | نفسها | ✅ |
| strategy.timeframes / context / min_score / patterns | [5m,15m,1h] / [1d] / 65 / engulfing+hammer+shooting_star | نفسها | ✅ |
| strategy.regime (adx 25 / weak [20,25] / atr 1.5) | نفسها + adx_ranging_max:20 (حد الكتلة السفلي الموثق في التدقيق §6 — يمنع فراغاً في نطاق RANGING) | ✅ (+صف توضيحي) |
| strategy.trend_filter (ema 9/21) | نفسها | ✅ |
| uses_ai_signal | false | false | ✅ |
| ai_advisor (enabled/model/budget/writes) | true / gemma-4-27b / 300 / false | نفسها | ✅ |

**قرار موثق (H5)**: أضيف `adx_ranging_max: 20` — موجود في الخطة §14.2؟ لا؛ لكنه الحد الفاصل الموثق في التدقيق §6 (RANGING < 20) ويغلق الفراغ الرياضي في نطاق الضعف [20,25]؛ لا قيمة سلوكية جديدة (نفس حد الكود القديم). الرفض كان سيترك regime بلا حدّ أدنى موثق — الأكثر أماناً هو إثباته في params منذ اليوم الأول.

## 4 — أدلة الأوامر (مقتطفات منقحة — الكامل في artifacts)

```
$ git checkout clean-main && git pull   → remote: Repository not found (E-A قائم، موثق)
$ git checkout -b core-v2               → Switched to a new branch 'core-v2'

$ .venv/Scripts/python.exe -m pytest core/config -q
20 passed in 0.78s

$ .venv/Scripts/python.exe -m ruff check core/   → All checks passed!
$ .venv/Scripts/python.exe -m ruff format --check core/ → 12 files already formatted
$ .venv/Scripts/python.exe -m pyright core/      → 0 errors, 0 warnings, 0 informations

$ .venv/Scripts/python.exe -m pytest -q --tb=no     (repo-wide)
676 passed, 44 deselected, 1 warning in 35.37s      ← 656 سابقة + 20 جديدة، صفر انحدار

$ git grep -n "uses_ai_signal" params.yaml
params.yaml:72:  uses_ai_signal: false

$ fingerprint demo → f8b461d8315e70e0 ... (sha256 المحتوى المُتحقق منه)
```

## 5 — قائمة معايير النجاح (الحكم)

| # | المعيار | الحالة | الدليل |
|---|---|---|---|
| 1 | `pytest core/config` أخضر (≥5 اختبارات) وملصوق | ✅ | 20 passed — أعلاه |
| 2 | params.yaml يطابق §14.2/§4.3 قيمةً قيمة — جدول مقارنة في التقرير | ✅ | الجدول أعلاه (انحراف واحد موثق: adx_ranging_max) |
| 3 | `git grep uses_ai_signal params.yaml` يظهر false | ✅ | params.yaml:72 |

**ممنوعات الجلسة محترمة**: لا نقل كود قديم (core/ بلا منطق أعمال بعد) · لا قيم خارج §4.3/§14.2 (إلا الصف الموثق أعلاه) · صفر أرقام سحرية في الكود (كل الأرقام قيم params أو قيود بنية validators).

## 6 — الإغلاق

- commit التنفيذ: `db22e47` — رسالة معيارية `[P0-1] Add params.yaml v0.1.0 ...`
- الذاكرة: MEM-017 (فجوة testpaths) — وسم tests.
- «لاحقاً»: ربط `params_fingerprint` بسجلات القرار عند بناء pipeline (P0-4/P0-6) · المراجعة الافتتاحية لقسم ai_advisor من advisor/ في P0-13.
- الدفع معلق على E-A (26+ التزاماً محلياً على clean-main + db22e47 على core-v2) — لا يمنع P0-2.
