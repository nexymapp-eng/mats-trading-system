# MATS — Dependency & Git Integrity Audit Report

| | |
|---|---|
| **التاريخ** | 2026-09-08 |
| **الفرع المفحوص** | `clean-main` @ `ecb9b3c` |
| **نوع الجلسة** | READ-ONLY / ANALYSIS ONLY — لم يُحذف أو يُعدّل أو يُنقل أو يُنكّمِت (commit) أي ملف |
| **المنهجية** | فحص Git (status/ls-files/log/branch) + قراءة كود + grep مراجع شامل عبر src/tests/configs/Docker/CI + 5 تدقيقات متوازية (سلامة التداول، الفرونت‌إند، الوثائق، الـmigrations/الاختبارات، رسم الاعتماديات) |
| **قاعدة الأدلة** | كل تصنيف مصحوب بـ confidence: HIGH / MEDIUM / LOW؛ "يبدو غير مستخدم" ليس دليلًا — الدليل هو "لم يوجد أي reference بعد فحص X وY وZ" |

---

## Table of Contents

- [الجزء الأول — التدقيق التفصيلي](#الجزء-الأول--التدقيق-التفصيلي)
  - [1. Git Integrity Audit](#1-git-integrity-audit)
  - [2. Fresh-Clone Reproducibility](#2-fresh-clone-reproducibility)
  - [3. Untracked Files — التحليل الكامل](#3-untracked-files--التحليل-الكامل)
  - [4. Deleted Files — تحليل الحذف](#4-deleted-files--تحليل-الحذف)
  - [5. Duplicate / Overlap Analysis](#5-duplicate--overlap-analysis)
  - [6. Source-of-Truth Audit](#6-source-of-truth-audit)
  - [7. Runtime Dependency Graph](#7-runtime-dependency-graph)
  - [8. Docker Dependency Audit](#8-docker-dependency-audit)
  - [9. CI/CD Dependency Audit](#9-cicd-dependency-audit)
  - [10. Test Dependency Audit](#10-test-dependency-audit)
  - [11. Supabase Migration Audit](#11-supabase-migration-audit)
  - [12. Scripts Audit](#12-scripts-audit)
  - [13. Generated / Temporary Files](#13-generated--temporary-files)
  - [14. Frontend Structure Audit](#14-frontend-structure-audit)
  - [15. Documentation Drift](#15-documentation-drift)
  - [16. Critical Safety Audit](#16-critical-safety-audit)
  - [17. Pending Entry Dependency Audit](#17-pending-entry-dependency-audit)
  - [18. Broker Execution Audit](#18-broker-execution-audit)
- [الجزء الثاني — التقرير النهائي](#الجزء-الثاني--التقرير-النهائي)
  - [19. Final Classification Table](#19-final-classification-table)
  - [20. Executive Report](#20-executive-report)
  - [21. Recommended Cleanup Plan (غير منفَّذة)](#21-recommended-cleanup-plan-غير-منفذة)

---

# الجزء الأول — التدقيق التفصيلي

## 1. Git Integrity Audit

### ملخص الحالة

| المؤشر | القيمة |
|---|---|
| ملفات متتبعة (tracked) | **255** |
| مدخلات status | 214 (104 M / 87 ?? / 23 D) |
| حجم الـdiff غير الملتزم | 127 ملفًا، **+8,310 / −5,994 سطرًا** |
| Commits غير مدفوعة على `clean-main` | **5** (origin/main = `9f11cc7`) |
| الفرع المحلي `main` | ahead 24 / behind 1 مقارنة بـ origin/main |
| فروع محلية | 14 (أغلبها قديم: `claude/*` ×4، `feature/*` ×2، `003/004/005-*`، `phase2-*`، `base-branch`، `empty-base`) |
| Stashes / Worktrees | لا شيء / F:\Trading فقط |
| Remote | `origin → github.com/mark00998877665544-oss/mats-trading-system-v2.git` |

### A — Tracked files (255)

| النطاق | العدد |
|---|---|
| `frontend/` | 102 |
| `agents/` | 80 (orchestrator 20, news_sentiment 15, technical_analysis 15, risk_management 11, monitoring 8, shariah_compliance 9, broker_execution **1 فقط** [order_store.py]) |
| `shared/` | 29 |
| `supabase/` | 25 (24 migration + seed.sql) |
| `scripts/` | 10 |
| ملفات جذر | 9: pyproject.toml, docker-compose.yml, conftest.py, backend.Dockerfile, README.md, .python-version, .gitignore, .env.example, .dockerignore |

**لا يوجد `.github/` متتبع إطلاقًا.**

### B — Untracked files

87 مدخلًا — الجرد الكامل والتصنيف في [القسم 3](#3-untracked-files--التحليل-الكامل).

### C — Deleted tracked files (23)

كلها حذف مقصود — التحليل في [القسم 4](#4-deleted-files--تحليل-الحذف).

### D — Modified tracked files (104)

كل الكود تقريبًا: agents ×7، shared بالكامل، scripts، backend.Dockerfile، pyproject.toml، .env.example، frontend/hooks/lib/types. هذا هو عمل R2 validation (المحلي) غير الملتزم بعد.

### E — Ignored files (المقصود تجاهله)

- **أسرار (صح):** `.env`، `frontend/.env.local` (وكلاهما مطلوب تشغيليًا لكن استثناؤه صحيح)
- **مولّدة:** `__pycache__/` ×14، `.pytest_cache/`، `.ruff_cache/`، `node_modules/`، `.venv/`
- **وثائق داخلية مستثناة عمدًا من Git (قرار قابل للمراجعة):** `AGENTS.md`، `DESIGN.md`، `PRODUCT.md`، `MATS-MASTER-REFERENCE.md`، `MATS-PROGRESS-REPORTS.md`، `docs/`، `specs/`، `report/`، `data/`
- **أدوات AI:** `.agent/`، `.agents/`، `.claude/`، `.opencode/`، `.specify/`، `.impeccable/`، `brain/`، `thoughts/`، `history/`، `claude/`، `skills-lock.json`
- **أخرى:** `uv.lock`، `wt-009-fe/`، `New folder/`، `scripts/qa_*.py|txt`، `*.log`
- **فجوات تغطية .gitignore (غير مغطاة):** `.codex/`، `.freebuff/`، `.mimosa/`، `.project/`، `.trae/`، `supabase/.temp/`، `supabase/.branches/`، `*.exe`، `.r22_*`، `.tmp_*`، `_audit_files.txt`

---

## 2. Fresh-Clone Reproducibility

## ❌ REPRODUCIBLE FROM FRESH CLONE: **NO**

سلسلة الفشل الحتمية بعد fresh clone (بأدلة file:line):

| # | الخلل | الأثر |
|---|---|---|
| 1 | `shared/db_typing.py` **غير متتبع**، ويستورده ملفات متتبعة: `shared/auth.py:29`، `shared/optimistic_lock.py:16`، `shared/funding_rate_fetcher.py:12` | ImportError → **كل وكيل يفشل عند الإقلاع** (كلهم يستوردون shared.auth) |
| 2 | `shared/asset_types.py` **غير متتبع**، ويستورده ملفات متتبعة: `agents/orchestrator/scanner.py:24`، `orchestrator/main.py:54`، `position_monitor.py:21`، `shariah_compliance/main.py:31`، `classifier.py:24`، `risk_management/smart_exit.py:12` (+ lazy في `entry_confirmation.py:281`) | انهيار عند الاستيراد في orchestrator/shariah/risk |
| 3 | `agents/broker_execution/` شبه كامل غير متتبع (المتتبع الوحيد `order_store.py` — يتيم: لا يستورده إلا كود غير متتبع) | خدمة compose `broker_execution` تفشل (`agents.broker_execution.main:app` غير موجود)، monitoring يعلنها stopped، الوضع الحي ميت |
| 4 | **17 migration غير متتبعة** (20260629 → 20260903) | قاعدة بيانات جديدة تنقصها: `pending_entries`، `broker_orders`، `runtime_config` (مفتاح kill switch!)، `broker_execution_log`، `api_keys`، `api_access_log`، `funding_rate_cache`، `mtf_reports`، `asset_correlations`، `strategy_recommendations`، `trade_partial_closes`، `security_audit_log` + كل الـRPCs الذرية (open/close_trade_atomic) + قيود idempotency + قفل RLS النهائي |
| 5 | `.github/workflows/ci.yml` **غير متتبع** — وحتى لو أُضيف: يشغّل `shared/tests/test_migration_static.py` (غير متتبع) وpytest بـtestpaths يشمل `tests/` (غير متتبعة) | **CI يفشل على fresh clone** |
| 6 | الفرونت‌إند: الصفحات القديمة محذوفة (D) والبديل `(dashboard)/` + `login/` + `api/auth|broker/` + `lib/auth.ts` **غير متتبع** | **بناء الفرونت‌إند يفشل** |
| 7 | `scripts/__init__.py` غير متتبع | `from scripts.weekly_strategy_analyzer import ...` في `agents/orchestrator/main.py:271` يفشل (محاط بـtry/except → تدهور فقط) |
| 8 | `.env` و`frontend/.env.local` مستثنيان (طبيعي) لكن compose يتطلب `env_file: ./frontend/.env.local` لخدمة dashboard | dashboard لا تقلع بغير إنشاء يدوي |
| 9 | `uv.lock` مستثنى + قيود `>=` فضفاضة في pyproject | بناء غير حتمي |

> **الخلاصة:** المستودع البعيد يحتوي نسخة قديمة من النظام. جوهر العمل الحقيقي (broker execution، الدفاع الأمني DB، الداشبورد الجديد، CI، آخر 5 أسابيع من الإصلاحات) كله خارج Git. الثقة: **HIGH**.

---

## 3. Untracked Files — التحليل الكامل

أعمدة الجدول: هل مستخدم في Runtime؟ هل مستورد؟ هل مُشار إليه؟ هل يلمسه Docker/CI/Tests؟ هل مطلوب؟

| Path | Runtime? | Imported? | Referenced? | Docker? | CI? | Tests? | Required? | Classification | Confidence |
|---|---|---|---|---|---|---|---|---|---|
| `agents/broker_execution/{__init__,main,execution_adapter,ibkr_gateway_client,kill_switch,reconciliation}.py` | ✅ | ✅ داخليًا | compose:205، health_checker.py:64، workflow.py:1751، position_monitor.py:928 | ✅ | ✅ pytest | ✅ | **نعم — حاسم** | **MUST_COMMIT** | HIGH |
| `agents/broker_execution/tests/` (5 ملفات، 53 اختبارًا) | — | — | pytest | ✅ COPY | ✅ | ✅ | نعم | **MUST_COMMIT** | HIGH |
| `shared/db_typing.py` | ✅ | ✅ من 3 ملفات متتبعة | — | ✅ | ✅ | — | **نعم** | **MUST_COMMIT** | HIGH |
| `shared/asset_types.py` | ✅ | ✅ من 7 ملفات متتبعة | — | ✅ | ✅ | test_asset_types | **نعم** | **MUST_COMMIT** | HIGH |
| `shared/risk_constants_baseline.json` | — | test_risk_constants_baseline | — | ✅ | ✅ | ✅ | نعم | **MUST_COMMIT** | HIGH |
| `shared/tests/{test_asset_types,test_migration_static,test_risk_constants_baseline,test_security_definer_grants}.py` | — | — | ci.yml يشغّل test_migration_static صراحة | ✅ | ✅ | ✅ | **نعم** | **MUST_COMMIT** | HIGH |
| `supabase/migrations/` (17 ملف 20260629→20260903) | ✅ schema | — | الكود يتوقع جداولها | — | test_migration_static | ✅ | **نعم** | **MUST_COMMIT** | HIGH |
| `supabase/config.toml` | ✅ CLI محلي (R2 validation) | — | — | — | — | — | نعم | **MUST_COMMIT** | HIGH |
| `.github/workflows/ci.yml` | — | — | — | — | هو نفسه | — | **نعم** | **MUST_COMMIT** | HIGH |
| `tests/` (جذر — 11 ملفًا) | — | — | pyproject testpaths | — | ✅ (لو تُتبعت) | ✅ | **نعم** | **MUST_COMMIT** | HIGH |
| `scripts/__init__.py` | ✅ | orchestrator main.py:271 | — | ✅ | ✅ | — | **نعم** | **MUST_COMMIT** | HIGH |
| `scripts/deploy_fixes.sh`, `scripts/rebuild.sh` | Deployment | — | — | يدير compose | — | — | مفيد | **MUST_COMMIT** | MEDIUM |
| `scripts/smoke_test.py` | QA gate | — | docstring SM13 | — | غير مربوط | — | مفيد | **MUST_COMMIT** | MEDIUM |
| `frontend/src/app/(dashboard)/` (8 صفحات+layout) | ✅ | — | Sidebar/التنقل | ✅ | ✅ tsc/vitest | ✅ | **نعم** | **MUST_COMMIT** | HIGH |
| `frontend/src/app/login/` + `api/auth/` + `api/broker/` | ✅ | — | auth gate | ✅ | ✅ | ✅ | **نعم** | **MUST_COMMIT** | HIGH |
| `frontend/src/components/{auth,broker,dash}/` | ✅ | ✅ | — | ✅ | ✅ | جزئيًا | **نعم** | **MUST_COMMIT** | HIGH |
| `frontend/src/lib/auth.ts` + `lib/dashboard/` + `lib/utils/{tradeActions,tradeMapper}.ts` | ✅ | ✅ | — | ✅ | ✅ | ✅ | **نعم** | **MUST_COMMIT** | HIGH |
| `frontend/src/hooks/{useBrokerStatus,useTradingControl}.ts` | ✅ | ✅ | — | ✅ | ✅ | — | **نعم** | **MUST_COMMIT** | HIGH |
| `frontend/tests/unit/` (4 ملفات جديدة) | — | — | vitest | — | ✅ | ✅ | نعم | **MUST_COMMIT** | HIGH |
| اختبارات agents متفرقة: news conftest، test_news_upsert، test_yahoo_finance، orchestrator test_retention، technical test_data_fetcher | — | — | pytest | ✅ | ✅ | ✅ | نعم | **MUST_COMMIT** | HIGH |
| `scripts/test_{gemma,reddit,supabase,telegram}.py` | Manual QA فقط | لا شيء | لا شيء | ❌ | ❌ | ❌ | لا | **ARCHIVE** (أو إبقاء كأدوات QA يدوية) | HIGH |
| تقارير الجذر MD (9 ملفات: AUDIT_REPORT_2026-09-01، BROKER_RISK_AUDIT، CODE_REVIEW_FINDINGS ×2، DEEP_SYSTEM_AUDIT، IBKR_PAPER_VALIDATION_REPORT، MATS-Go-Live-Master-Plan، PRODUCTION_READINESS_AUDIT، SESSION_FINDINGS) | — | — | — | ❌ | ❌ | ❌ | لا (تاريخية) | **ARCHIVE** (الإبقاء على SESSION_FINDINGS وGo-Live كمراجع حية محل قرار) | HIGH |
| `FIXS/` (5 ملفات) | — | مقتبس كتعليق في order_store.py docstring | تصميمي | ❌ | ❌ | ❌ | تصميمي | **ARCHIVE** | HIGH |
| `package.json` + `package-lock.json` + `node_modules/` (الجذر) | ❌ | لا شيء (framer-motion فقط، 59 بايت) | لا شيء | ❌ | ❌ | ❌ | لا | **DELETE_CANDIDATE** | MEDIUM |
| `ZCode-3.11.2-win-x64.exe` (163MB) | ❌ | — | — | ❌ | ❌ | ❌ | لا | **DELETE_CANDIDATE** (SAFE_CLEANUP) | HIGH |
| `.codex/`, `.freebuff/`, `.mimosa/`, `.project/`, `.trae/` | أدوات AI محلية | — | — | ❌ | ❌ | ❌ | لا | **KEEP محليًا + إضافة إلى .gitignore** | HIGH |
| `supabase/.branches/`, `supabase/.temp/` | CLI ephemeral | — | — | ❌ | ❌ | ❌ | لا | **SAFE_CLEANUP_CANDIDATE + gitignore** | HIGH |
| `.r1_key.tmp` (45B، token طويل) + `.r22_status.env` (17 سطرًا مفاتيح/روابط) | — | — | — | ❌ | ❌ | ❌ | لا | **SAFE_CLEANUP_CANDIDATE ⚠️ أسرار — حذف يدوي + تدوير مفاتيح** | HIGH |
| `.r22_*.sql/.txt`, `.tmp_*.txt`, `_audit_files.txt` | مخرجات probes مؤقتة | — | — | ❌ | ❌ | ❌ | لا | **SAFE_CLEANUP_CANDIDATE** | HIGH |

---

## 4. Deleted Files — تحليل الحذف

23 ملفًا محذوفًا من working tree — **كلها INTENTIONAL DELETE، لا يوجد ACCIDENTAL DELETE.**

| الملف | بديل؟ | مراجع متبقية؟ | Docker/CI/Tests/Docs تعتمد عليه؟ | الحكم | Confidence |
|---|---|---|---|---|---|
| `agents/news_sentiment/collectors/gulf_news.py` + `tests/test_gulf_news.py` | ✅ `marketaux_fetcher.get_gulf_news_with_sentiment` (technical_analysis) | grep شامل على `gulf_news/GulfNews/gulf-news` عبر agents/shared/scripts/tests/compose/Dockerfile: **صفر** reference للوحدة المحذوفة (المطابقات كلها للدالة في marketaux المتتبعة) | لا | **INTENTIONAL DELETE** | HIGH |
| `agents/risk_management/Dockerfile` | ✅ صورة موحدة `backend.Dockerfile` — compose يوثّق صراحة (تعليق "N17 — dependency drift risk") | compose لا يشير له | لا | **INTENTIONAL DELETE** | HIGH |
| 21 ملف فرونت‌إند: `app/{page,agents,alerts,performance,reports,trades,watchlist}/page.tsx`، `components/{ScannerControl,StatusBar}.tsx`، `components/dashboard/*` (7)، `hooks/{useScannerControl,useWatchlist}.ts`، اختباران | ✅ استُبدلت بـ`(dashboard)/` + `components/dash/` + hooks جديدة | grep على كامل frontend (src+tests+e2e+configs) لكل المعرّفات المحذوفة (PortfolioCard، PositionsPanel، PnLDisplay، CapitalAtRiskCard، EmptyPortfolio، EmptyPositions، PositionCard، useWatchlist، useScannerControl، ScannerControl، StatusBar): **صفر مطابقة** | لا | **INTENTIONAL DELETE** | HIGH |

**التوصية:** اعتماد الحذف الثلاث والعشرين عبر commit عادي. لا استرجاع مطلوب.

---

## 5. Duplicate / Overlap Analysis

### أ. كود فعّال مزدوج (الأخطر)

**لوحا تحكم حيّان بالتوازي:**

| السطح | التنفيذ عبر Routes (Tailwind/recharts) | التنفيذ داخل SPA (chart.js/CSS مخصص/عربي) |
|---|---|---|
| Trades | `(dashboard)/trades` + `trades/*` + useRealtimeTrades | `dash/pages.tsx:379` TradesPage |
| Watchlist | `(dashboard)/watchlist` + useEnhancedWatchlist | `dash/pages.tsx:587` |
| Performance | `(dashboard)/performance` (recharts) | `dash/pages.tsx:678` (chart.js) |
| Reports | `(dashboard)/reports` (Supabase مباشر) | `dash/pages.tsx:876` |
| Broker | `(dashboard)/broker` + useBrokerStatus | `dash/pages.tsx:1145` |
| Alerts / System | `(dashboard)/alerts` و`agents` | `dash/pages.tsx:1080,948` |

- SPA عند `/` منقول من mockup HTML (`lib/dashboard/helpers.ts:2`) — 1,315 سطرًا في `dash/Dashboard.tsx` بتنقل داخلي خاص (`NAV_GROUPS` :48-70).
- تكرارات رمزية: `AgentCard` مزدوج (`dash/widgets.tsx:103` مقابل `agents/AgentCard.tsx:13`)، `ShariahBadge` مزدوج، `HeatRing` ×3، منظومتا theme (next-themes مقابل data-theme يدوي)، مكتبتا charts معًا في package.json، منظومتا formatting (format.ts مقابل helpers.ts).

### ب. كود ميت مؤكد (لا reference بعد فحص src+tests+configs كاملة)

| الملف | الدليل | Confidence |
|---|---|---|
| `frontend/src/hooks/useRealtimePositions.ts` (194 سطرًا) | توأم شبه حرفي لـuseRealtimeTrades — صفر مستورد | HIGH |
| `frontend/src/hooks/useTheme.ts` | Header.tsx:3 يستورد useTheme من next-themes مباشرة | HIGH |
| `frontend/src/lib/utils/calculations.ts` | **متتبع ومعدَّل ومع ذلك صفر مستورد** | HIGH |
| `frontend/src/lib/utils/preferences.ts` | صفر مستورد | HIGH |
| `frontend/src/lib/supabase/server-client.ts` | صفر مستورد | HIGH |
| `frontend/src/components/ui/{Skeleton,ErrorBoundary}.tsx` | صفر مستورد (app/error.tsx يغطي الدور) | HIGH |
| `frontend/src/components/layout/ReconnectingBanner.tsx` | صفر مستورد | HIGH |
| `frontend/src/components/watchlist/AddAssetForm.tsx | صفر مستورد (كلا الواجهتين تنفذان modal داخلي) | HIGH |
| سلسلة test-only: `watchlist/{WatchlistItem,ShariahBadge,RemoveAssetButton}.tsx` | المستورد الوحيد اختبار WatchlistItem.test.tsx | HIGH |
| 8 exports ميتة في `lib/dashboard/helpers.ts` (:47,:123,:139,:144,:149,:154,:224,:234) | grep بالاسم | MEDIUM-HIGH |
| `frontend/src/app/api/auth/logout/route.ts` | لا زر logout في الـUI (grep "logout" = 0) | MEDIUM |
| كود backend ميت: `_mtf_score_adjustment` في `workflow.py:376-387` | موثق كميت في CODE_REVIEW_FINDINGS_2026-08-17:312 | HIGH |

### ج. وثائق مكررة

- `CODE_REVIEW_FINDINGS.md` (Aug 15) → **SUPERSEDED** بـ`CODE_REVIEW_FINDINGS_2026-08-17.md` (يتحقق أن بنود سابقتها أُصلحت).
- سلسلة التدقيق (DEEP_SYSTEM_AUDIT → PRODUCTION_READINESS_AUDIT → IBKR_PAPER_VALIDATION_REPORT → AUDIT_REPORT_2026-09-01) لقطات زمنية متراكبة — ليست تكرارًا ضارًا لكن أعلاها سطوةً: AUDIT_REPORT_2026-09-01 + SESSION_FINDINGS.

### د. Migrations

إعادة التأكيد/التكرار بين الملفات **مقصودة وموثقة** (20260727000001 و20260831000002 إصلاح/تقارب idempotent) → **KEEP جميعها** (القاعدة الصارمة).

---

## 6. Source-of-Truth Audit

| Domain | Current Source of Truth | Other Conflicting Sources | Risk |
|---|---|---|---|
| **Architecture** | `MATS-Go-Live-Master-Plan.md` (هدف) + `README.md` (كواقع — لكنه يقول "6 agents" ويتطلب تحديثًا) | `MATS-MASTER-REFERENCE.md` (May 7: "PRODUCTION READY — 6 agents")، AGENTS.md (auto-gen)، specs/ | MEDIUM |
| **Strategy (timeframes/MTF)** | `shared/risk_constants.py:197` — `MTF_TIMEFRAMES=["4h","1h","15m"]` | وثائق تتحدث عن 4 timeframes؛ **عيب داخلي**: `technical_analysis/analyzer.py:316-320` برومبت AI يقول "/4 bullish timeframes" ويذكر `1d` — خاطئ | MEDIUM |
| **Regime definitions** | `indicators.py:91-152` + `risk_constants.py:157-177` (HIGH_VOLATILITY: atr_ratio≥1.5؛ TRENDING: ADX≥25؛ WEAK_TREND: 20-25؛ RANGING: <20) | Go-Live plan:860 (`adx_trending:25, atr_spike:1.5`) — **متطابق**، لا تعارض | LOW |
| **Correlation** | `risk_constants.py:134-137` (HARD_REJECT 0.85 / SOFT_REDUCE 0.70 / multiplier 0.40؛ lookback 30d/min 15) | الوثائق صامتة كليًا (فجوة توثيق لا تعارض) | LOW |
| **Risk constants** | `risk_constants.py` + `risk_constants_baseline.json` (**متزامنان** — اختبار baseline سيجتاز لكنه يحمي 7 ثوابت فقط) | MASTER-REFERENCE: MAX_CONCURRENT=5 مقابل **20** فعليًا (:82)، MIN_CONFIDENCE=65 مقابل **48** (:52)؛ Go-Live:96-97 يذكر `MAX_CRYPTO/STOCK_CONCURRENT` **غير موجودين** و`MAX_TRADE_CAPITAL_PCT=0.03` مقابل **0.04** (:120) | MEDIUM–HIGH |
| **Broker execution** | كود `agents/broker_execution/` + تصميم `FIXS/LIVE-EXECUTION-DESIGN.md` | **تعارض استراتيجي غير محسوم**: Go-Live plan (Sep 3) يتحول لـAlpaca/US-equities/monolith ويتجاهل مسار IBKR كاملًا | **HIGH** (قرار مالك مطلوب) |
| **Database schema** | migrations فقط (42 ملفًا) — بشرط commit الـ17 غير المتتبعة | drift في Supabase المستضافة (F20-1: runtime_config، broker_execution_log، trades.side مفقودة) — **غير موثق أنه أُصلح**؛ R2 تحقق على المكدس المحلي فقط | HIGH للنشر |
| **Seed data** | **`scripts/seed_db.py` فعليًا**: 25 أصلًا (:28-235) + portfolio نشط واحد (:299-304، مطلوب لفهرس one_active_portfolio) + 25 watchlist (:322-352)، idempotent | `supabase/seed.sql` = **stub سطرين** لا يزرع شيئًا — فراغ في دورة `db reset` | MEDIUM |
| **Environment configuration** | `.env` (محلي مستثنى) | `.env.example` ناقص: MATS_ENV، RISK_PORT، 5 متغيرات host؛ `frontend/.env.example` ناقص MATS_API_KEY وORCHESTRATOR_URL/BROKER_URL (بدونها login يعود 503)؛ `PAPER_TRADING_MODE` معرفة بلا قارئ؛ `NEXT_PUBLIC_ORCHESTRATOR_URL` في .env.local متغير ميت | MEDIUM |
| **Frontend API contracts** | proxies: `api/mats/[...path]/route.ts` (→:8000) + `api/broker/[...path]/route.ts` (→:8006) بمفتاح X-API-Key + قراءة مباشرة Supabase (anon) للجداول القرائية | انظر عمود Conflicting أعلاه | LOW |

> أكثر من Source of Truth لنفس الشيء = مشكلة مصنفة: risk constants (docs مقابل code)، broker track (IBKR مقابل Alpaca)، seed (stub مقابل script).

---

## 7. Runtime Dependency Graph

### الطبقات (بأدلة file:line)

```
Frontend (3000)
 ├─ /api/mats/[...path] ──X-API-Key──► orchestrator:8000      (route.ts:17)
 ├─ /api/broker/[...path] ─X-API-Key──► broker_execution:8006  (route.ts:15)
 └─ supabase-js (anon): system_alerts, trades, portfolio, agent_status(_history),
    app_logs, risk_assessments, technical_reports, sentiment_reports,
    shariah_classifications, trade_cooldowns, trade_partial_closes,
    trade_modifications, smart_exit_signals, watchlist + Realtime channels

orchestrator:8000 ──► risk_management:8005
 │     GET /cooldown/check/{symbol}   (workflow.py:507)
 │     GET /correlation/check/{symbol}(workflow.py:559)
 │     POST /assess                    (workflow.py:588)
 │     POST /cooldown/register         (main.py:170)
 ├─► shariah_compliance:8001  GET /compliance/{symbol}  (workflow.py:674)
 ├─► technical_analysis:8002  POST /analyze, /cache/warm (workflow.py:819; main.py:2393)
 ├─► news_sentiment:8003      POST /collect, /analyze    (workflow.py:799,825)
 ├─► broker_execution:8006    POST /order — فقط إذا EXECUTION_MODE=live (workflow.py:1749-51)
 │                            POST /reconcile (position_monitor.py:928)
 └─► نفسه: POST /trades/{id}/close (position_monitor.py:148)

monitoring:8004 ──► /health لكل الوكلاء الستة كل HEALTH_CHECK_INTERVAL_SECONDS
                    (health_checker.py:54-66,128) + view portfolio_reconciliation_status (:478)

الوكلاء السبعة ──► shared/ (config, supabase_client, logger, auth, models,
                  ai_client, ai_cache, risk_constants, portfolio,
                  optimistic_lock, price_fetcher, funding_rate_fetcher, utils, db_typing, asset_types)

broker_execution ──► IBeam (voyz/ibeam) ──► IBKR Client Portal API
   (ibkr_gateway_client.py:296+: /v1/api/iserver/auth/status،
    /portfolio/accounts|summary|positions،
    POST /iserver/account/{id}/orders + /reply/{prompt_id}،
    DELETE /iserver/account/{id}/order/{coid}؛
    HTTPS إجباري + VERIFY_SSL افتراضيًا ON؛ RETRYABLE=GET فقط)

الجميع ──► Supabase (42 جدولًا/RPC — أبرزها: trades, portfolio, assets,
           watchlist, pending_entries, broker_orders, runtime_config,
           trade_cooldowns, risk_assessments, smart_exit_signals,
           api_keys, api_access_log, security_audit_log [SQL-triggers فقط])
```

- **ملاحظة معمارية:** الترابط بين الوكلاء **HTTP فقط** — لا وكيل يستورد وكيلًا آخر (فحص شامل).
- **الحواف المنكسرة على fresh clone:** كل حافة تلمس `db_typing`/`asset_types`/`broker_execution` (القسم 2).
- المصفوفة الكاملة shared-module → consumers موثقة (أهمها: `shared.auth` يستهلكه كل وكيل؛ `risk_constants` يستهلكه 14+ ملفًا).

---

## 8. Docker Dependency Audit

**ملف واحد:** `docker-compose.yml` (متتبع، 9 خدمات) + `backend.Dockerfile` (متتبع) + `frontend/Dockerfile` (متتبع).

| Service | Port | Healthcheck | ملاحظات |
|---|---|---|---|
| orchestrator | 127.0.0.1:8000 | curl /health ✅ | env_file .env، host.docker.internal لSupabase |
| shariah-compliance | 127.0.0.1:8001 | ✅ | |
| technical-analysis | 127.0.0.1:8002 | ✅ | |
| news-sentiment | 127.0.0.1:8003 | ✅ | |
| monitoring | 127.0.0.1:8004 | ✅ | يطلب أسماء الخدمات عبر compose env |
| risk_management | 127.0.0.1:8005 | ✅ | كان له Dockerfile خاص — حُذف عمدًا (توحيد الصورة) |
| ibkr_gateway | داخلي 5000 فقط | curl -skf auth/status ✅ | voyz/ibeam (الصورة السابقة ghcr غير موجودة — SM13) |
| broker_execution | 127.0.0.1:8006 | ✅ | depends_on: ibkr_gateway service_healthy |
| dashboard | 0.0.0.0:3000 | ❌ لا healthcheck | env_file: ./frontend/.env.local؛ يعتمد على كل الوكلاء |

**هل كل service موجود فعليًا على القرص؟ نعم** — كل الأهداف (`agents.*.main:app`) موجودة. لكن على fresh clone: broker_execution يفشل (كود غير متتبع) وdashboard يفشل (env_file مفقود + صفحات غير متتبعة).

**ملاحظات بناء:**
- تنزيل TA-Lib من sourceforge بلا pin/checksum.
- `pip install .` بلا lock file → غير حتمي.
- `.dockerignore` لا يستثني `.venv`/`supabase`/`data`/`.freebuff` (تضخيم سياق بلا أثر وظيفي).
- dashboard منشور على 0.0.0.0:3000 بينما الوكلاء على 127.0.0.1 فقط (قرار مقصود — لكنه السطح المكشوف الوحيد).

---

## 9. CI/CD Dependency Audit

Workflow واحد: `.github/workflows/ci.yml` — **غير متتبع**.

- **Backend job:** ruff → pyright → `pytest shared/tests/test_migration_static.py` → pytest بـ`-m "not integration"`.
- **Frontend job:** npm ci → lint → tsc --noEmit → vitest run.

### CI COVERAGE GAPS

| # | الفجوة | الأثر |
|---|---|---|
| 1 | الـworkflow نفسه خارج Git | لا CI على الإطلاق على GitHub |
| 2 | خطوة migration-static تشير لملف غير متتبع | فشل على clone |
| 3 | pytest على clone يشغّل سطحًا أصغر (بدون tests/ الجذر وbroker tests) | CI صامت عن أهم الاختبارات الأمنية |
| 4 | **لا يبني Docker إطلاقًا** | compose/SM13 غير محسومين في CI |
| 5 | **لا يطبق migrations على DB حي** ولا يختبر seed | الـstatic وحده لا يثبت الـreplay |
| 6 | **لا يشغل Playwright** (والـ3 specs قديمة عن auth gate — ستُحمرّ يدويًا أيضًا) | لا E2E مطلقًا |
| 7 | **smoke_test.py غير مربوط** رغم أن docstring يصفه كبوابة نشر | فجوة نشر |
| 8 | تقرير Sep 1 يسجل 16 اختبارًا فاشلًا — الحالة الراهنة UNKNOWN (لم تُشغَّل التزامًا بقراءة-فقط) | يلزم تمريرة خضراء |

**فروق CI مقابل المحلي:** المحلي لديه tests/ الجذر + broker tests + إمكانية integration بلا `not integration` + Playwright + Docker — أي أن CI المحلي/اليدوي أوسع بكثير من CI المفترض.

---

## 10. Test Dependency Audit

| الفئة | الملفات/العدد | ملاحظات |
|---|---|---|
| **UNIT** | ~200 اختبارًا: agents/*/tests (orchestrator 9 ملفات، monitoring 49، shariah 22، risk 20، technical 49، news 6+) + shared/tests (13 ملفًا) | كلها mocked؛ broker tests (53) **غير متتبعة** |
| **STATIC** | `test_migration_static.py` (11)، `test_security_definer_grants.py` (6)، `tests/test_session_16_modify_trade_rpc_defense.py` | فحص SQL على القرص — بديل مقصود للـintegration |
| **INTEGRATION (live DB)** | `shared/tests/test_migrations.py` (13)، `test_seed_db.py` (4)، `tests/test_session_16_integration_*`، `tests/migrations/test_session22_anon_write_lockdown.py` | مستثناة من CI بـ`-m "not integration"` + skip بلا SUPABASE_URL — **أخطر الملفات غير المتتبعة تقع هنا** |
| **E2E** | Playwright ×3 (portfolio/positions/workflow) | خارج CI؛ قديمة عن auth gate والواجهة الجديدة — **ستفشل يدويًا** (page.goto('/') بلا login) |
| **SMOKE** | `scripts/smoke_test.py` | غير متتبع، غير مربوط |
| **FRONTEND** | vitest: 4 متتبعة (AgentCard/AlertItem/TradeFilters/WatchlistItem) + 4 غير متتبعة (api-auth-login/auth-session/performance-metrics/session-14) | تعمل في CI لو تُتبعت |
| **BROKER** | `test_session_17_ibeam_connectivity.py` + adapter/gateway/reconciliation/main tests (mocked) | كلها غير متتبعة عدا لا شيء |
| **OTHER/MANUAL** | `scripts/test_{gemma,reddit,supabase,telegram}.py` | تتطلب مفاتيح حقيقية — يدوية |

**نتائج أساسية:**
- **لا يوجد اختبار يشير لكود غير موجود** (فحص 31 مسار استيراد — كلها قائمة).
- تكرار مبرر: static/live pairing للـmigrations؛ تكرار جزئي مقبول: alert delivery ×3، broker failure ×2.
- حذفًا مرافِقَين صحيحَين: PortfolioCard/PositionsPanel tests حُذفت مع مكوناتها.
- **لا تحذف اختبارات لمجرد أنها لا تعمل حاليًا** (قاعدة مستخدمة — لم يُصنف أي اختبار للحذف).
- عيوب هيكلية: لا `__init__.py` في `agents/risk_management/tests/` (خطر تصادم أسماء pytest)؛ اسم `test_integration.py` هناك مضلل (كله mocked بلا integration marker).
- `performance-metrics.test.ts` يعيد تنفيذ الرياضيات inline بدل استدعاء الكود (اختبار ضعيف الربط).

---

## 11. Supabase Migration Audit

**42 migration على القرص: 25 متتبعة + 17 غير متتبعة** + seed.sql (متتبع، stub).

### سلسلة RLS/الامتيازات (تسلسل سليم — كل ملف لاحق يُسقط صراحة ما أنشأه سابقه)

```
20260413000016 (service-role full access)
  → 20260427 (trade_modifications anon select+insert)
  → 20260501000001 (risk tables anon + GRANT INSERT)
  → 20260629000002 (anon SELECT على ~18 جدولًا)
  → 20260630000002 (DROP anon writes + DROP service-role policies، يبقي SELECT + watchlist INSERT + mark-read)
  → 20260828000001 (REVOKE بقايا anon INSERT grants)
  → 20260903000001 (القول الفصل: REVOKE كل anon writes على مستوى الامتيازات،
                     UPDATE(is_read) column-scoped فقط، إصلاح DEFAULT PRIVILEGES)
```
إعادة تشغيل نظيفة تنتهي بالحالة المقفلة الصحيحة.

### حالات خاصة (كلها KEEP)

| الحالة | التفاصيل |
|---|---|
| تسمية غير قياسية | `20260420_015_update_asset_type_constraint.sql` و`20260427_add_trade_modification_history.sql` — الترتيب المعجمي سليم مصادفة، لكن CLI الحديث قد يرفضهما → **أعد التسمية قبل commit** إلى صيغة `YYYYMMDDHHMMSS_` |
| BOM | `20260712000001_add_updated_at_to_trades.sql` يبدأ بـUTF-8 BOM (efbbbf) |
| إصلاح drift مقصود | `20260727000001` (~30 عمودًا مكررًا عمدًا) و`20260831000002` (إصلاح targeted للـDB المستضافة، idempotent، تعليقات "canonical:" تشير للأصول) |
| إشارات لكائنات خارج الـrepo | `modify_trade_with_audit` و`rls_auto_enable` وسياسات `anon_all` لا ينشئها أي migration — محمية بguards لكنها توثق drift تاريخيًا خارج Git |
| dependencies متسلسلة | 20260630000001 RPC يُستبدل بـ20260727000001:318؛ close_trade_atomic مُعرَّف 3 مرات تراكميًا (20260705 → 20260727 → 20260817) — سليم |

**القاعدة الصارمة مطبَّقة: كل الـ42 = KEEP. لا اقتراح حذف لأي migration.**

### Seed

`seed.sql` فارغ (سطرا تعليق) — المصدر الفعلي `scripts/seed_db.py` (متتبع). لا تعارض لكن **فجوة**: لا شيء يشغل seed_db.py بعد `db reset` تلقائيًا.

---

## 12. Scripts Audit

| Script | Tracked | التصنيف | الدليل |
|---|---|---|---|
| run_all_agents.py | ✅ | Development launcher | يطلق الوكلاء السبعة كعمليات subprocess |
| start_mats.bat | ✅ | Deployment/Dev (Windows) | يستدعي run_all_agents عبر .venv |
| monitor.py | ✅ | **Runtime** (مراقبة مستمرة + تنبيهات Telegram) | مستورد في tests/test_session_19 |
| daily_report.py | ✅ | **Runtime** (تقرير يومي مجدول) | يجدوله setup_scheduler |
| setup_scheduler.py | ✅ | Deployment/One-off (schtasks) | :10-24 |
| seed_db.py | ✅ | **Deployment/Setup** — مصدر الزرع الفعلي | مستورد في shared/tests/test_seed_db.py |
| cleanup_old_data.py | ✅ | Ops (مدخل يدوي لretention) | يفوّض لـorchestrator/retention.py |
| weekly_strategy_analyzer.py | ✅ | **Runtime مكتبة في مكان خاطئ** | يستورده orchestrator/main.py:271 — يعتمد على `scripts/__init__.py` **غير المتتبع** |
| clear_shariah_cache.py | ✅ | One-off | :1-5 |
| diagnose_no_trades.py | ✅ | One-off diagnostic (قراءة فقط) | :1-4 |
| `__init__.py` | ❌ | Package marker (مطلوب) | 0 بايت؛ بدونه ينكسر استيراد scripts.* |
| deploy_fixes.sh, rebuild.sh | ❌ | Deployment | compose down/build/up |
| smoke_test.py | ❌ | QA/Testing (بوابة نشر معطلة) | يجمع كل الإخفاقات — SM13؛ غير مربوط بCI |
| test_gemma/reddit/supabase/telegram.py | ❌ | Manual testing (مفاتيح حقيقية) | docstrings؛ `__test__=False` في test_gemma |
| qa_* (8 ملفات) | gitignored | **Obsolete** | Apr/May؛ مخرجاتها *.txt مؤرخة Apr 23 |

---

## 13. Generated / Temporary Files

**SAFE_CLEANUP_CANDIDATE** (تصنيف فقط — لا حذف نفّذ):

| العنصر | ملاحظات |
|---|---|
| `ZCode-3.11.2-win-x64.exe` (163MB) | مثبّت أداة — لا علاقة له بالمشروع |
| `.tmp_docker.txt`, `.tmp_find.txt`, `.tmp_git.txt`, `.tmp_where.txt` | مخرجات أوامر مؤقتة (Sep 3) |
| `.r22_after_out.txt`, `.r22_before_out.txt`, `.r22_err.txt`, `.r22_live_out.txt` | مخرجات probes |
| `.r22_inventory_probe.sql`, `.r22_live_probe.sql`, `.r22_after_probe.sql` | probes مؤقتة |
| `_audit_files.txt` (22KB) | مخرجات جرد سابقة |
| `__pycache__/` ×14، `.pytest_cache/`، `.ruff_cache/` | مولّدة |
| `supabase/.temp/`, `supabase/.branches/` | CLI ephemeral (v2.116.0) |
| `node_modules/` الجذر + `package.json` (59B) + `package-lock.json` الجذر | تبعية شاردة (framer-motion) لا يستوردها شيء |
| `scripts/qa_*.py/txt` (8) | obsolete ومستثناة أصلًا |
| `New folder/` | مستثناة بالفعل — فارغة/مهملة |

**⚠️ استثناء أمني (ليس cleanup آليًا):** `.r1_key.tmp` (يحتوي tokenًا طويلًا) و`.r22_status.env` (17 سطرًا مفاتيح/روابط/حالات) — يحتملان بيانات اعتماد. التوصية: حذف يدوي فوري + **تدوير المفاتيح المعنية**.

---

## 14. Frontend Structure Audit

### Routes الفعلية (كلها حية — لا dead routes)

| Route | الملف | الوصف |
|---|---|---|
| `/` | `(dashboard)/page.tsx` → `dash/Dashboard.tsx` | **SPA الجديد** (عربي RTL، منقول من mockup) |
| `/login` | `login/page.tsx` | شاشة دخول |
| `/trades` `/watchlist` `/performance` `/reports` `/agents` `/broker` `/alerts` | `(dashboard)/*/page.tsx` | صفحات Tailwind/recharts خلف auth gate |
| POST `/api/auth/login` / `/api/auth/logout` | api routes | جلسة cookie HttpOnly + rate-limit لكل IP |
| ALL `/api/mats/*` → :8000، `/api/broker/*` → :8006 | proxies | X-API-Key + جلسة |

- **Auth gate:** `(dashboard)/layout.tsx` server component يقرأ `mats_session` ويوجه لـ`/login` — لا middleware.ts.
- Sidebar يربط 8 مسارات كلها حية. لكن `/` (SPA) يتجاوز Sidebar/Header كليًا — انتقال بين منظومتي UI.

### Components غير مستخدمة (بإثبات grep شامل)

القائمة الكاملة في [القسم 5-ب](#ب-كود-ميت-مؤكد-لا-reference-بعد-فحص-srctestsconfigs-كاملة): 9 ملفات كاملة + سلسلة test-only ×3 + 8 exports ميتة + logout بلا زر.

### Duplicate dashboards

نعم — الازدواجية الكاملة الموثقة في [القسم 5-أ](#أ-كود-فعّال-مزدوجالأخطر) (SPA مقابل صفحات routes، بمكتبتي charts ومنظومتي theme وتنسيق). **هذا أكبر قرار معماري معلق في الفرونت‌إند.**

### فجوات إعداد

- `frontend/.env.example` يوثق متغيري Supabase فقط — **ينقصه MATS_API_KEY** (بدونه login = 503 دائم) وORCHESTRATOR_URL/BROKER_URL وLOGIN_RATE_LIMIT_*.
- E2E (Playwright ×3) قديمة عن auth gate — تذهب لـ`/` بلا login وتتوقع نصوصًا إنجليزية قديمة → **ستفشل**.

---

## 15. Documentation Drift

### DOCUMENTATION CONFLICTS

| Document | Claim | Actual Implementation | Conflict Severity | Recommended Canonical |
|---|---|---|---|---|
| README.md:78,164-175 | "6 agents" + جدول خدمات بلا 8006 | 7 وكلاء + ibeam (compose، run_all_agents) | MEDIUM | README بعد التحديث |
| MATS-MASTER-REFERENCE.md:9,905,865 | PRODUCTION READY، MAX_CONCURRENT=5، MIN_CONFIDENCE=65 | العبارة محظورة (PRODUCTION_READINESS_AUDIT:18)، **20** (risk_constants:82)، **48** (:52) | HIGH لقارئ الوثيقة | risk_constants.py |
| MATS-PROGRESS-REPORTS.md:9 | "PRODUCTION READY — 6 Agents" | كذلك | MEDIUM | أرشفة |
| MATS-Go-Live-Master-Plan.md:96-97 | MAX_CRYPTO/STOCK_CONCURRENT موجودة؛ MAX_TRADE_CAPITAL_PCT=0.03 | **غير موجودين في الكود**؛ 0.04 (risk_constants:120) | MEDIUM | risk_constants.py |
| MATS-Go-Live-Master-Plan.md:12-14,128 | تحول لAlpaca/US/monolith | مسار IBKR مبني ومُدقق ورقيًا (Sessions 1-21) | **HIGH** — تعارض طريقين | قرار مالك المشروع |
| MATS-Go-Live-Master-Plan.md:100 (FIX-A7) | يقر بذاته بتعارض 3-vs-4 timeframes ويستهدف 5m+15m+1h+1d | MTF_TIMEFRAMES = 3 ("4h","1h","15m") | MEDIUM | risk_constants.py + params.yaml مستقبلًا |
| technical_analysis/analyzer.py:316-320 | (عيب كود يعكس drift) برومبت "/4 bullish timeframes" + صف 1d | 3 MTF فقط؛ 1d دائمًا "N/A" | MEDIUM | إصلاح الكود |
| IBKR_PAPER_VALIDATION_REPORT.md | FAILED بسبب F20-1 (hosted DB drift) | R2 تحقق محلي PASSED (40/40)؛ hosted drift **غير موثق إصلاحه** | HIGH للنشر | SESSION_FINDINGS |
| AUDIT_REPORT_2026-09-01.md:4 | "6 وكلاء" | 7 | LOW | تصحيح سطر |
| specs/architecture.../spec.md:8 | "5 independent agents" (Apr 12) | 7 | LOW | أرشفة |

**قاعدة عملية:** لا تفترض صحة أي رقم في MASTER-REFERENCE أو inventory الـGo-Live — راجع `shared/risk_constants.py` (المرجع الوحيد المتزامن مع الكود، محمي جزئيًا بbaseline test يغطي 7 ثوابت فقط).

---

## 16. Critical Safety Audit

### مصفوفة الضوابط

| Control | التعريف | التطبيق | الوجهة عند الفشل |
|---|---|---|---|
| **LIVE_TRADING_ENABLED** | `risk_constants.py:402` افتراضي False (ليس env)؛ persist في `runtime_config` (kill_switch.py:22-59) | يُحمَّل عند إقلاع broker (main.py:44-52) ويُفحص داخل place_order (execution_adapter.py:203,358) | **Fail-closed** (DB error → False) |
| **EXECUTION_MODE** | config.py:80 (افتراضي paper) | 3 مواضع فقط: workflow.py:1750، position_monitor.py:927، dynamic_sizer.py:187,208 | paper = محاسبة DB فقط (بلا محاكاة تنفيذ) |
| **Kill switch (broker)** | reconciliation يزيحه تلقائيًا عند mismatch >$1 (risk_constants:417) أو UNKNOWN ≥3 دورات (reconciliation.py:364-419) | persist فوري memory+DB | **Fail-safe** |
| **Pause (orchestrator)** | portfolio.is_trading_paused عبر optimistic lock (main.py:1763-1871) | risk_manager.py:444-474 | Fail-closed (:472-474) |
| **Circuit breaker يومي 10%** | risk_constants.py:92 | risk_manager.py:384-442؛ يوقف السكان (:94, scanner.py:219-235)؛ reset 00:00 UTC | **Fail-closed** (:440-442) |
| **حدود المركز 2% / رأس المال $10k / sanity 20** | risk_constants:78,82,85 | risk_manager.py:57-314 (المقاس يُخفَّض لا يُرفض :200-218) | Fail-closed (:121-123,:220-222) |
| **حدود الحي: notional $15-20 + مواقع متزامنة 1** | risk_constants:412-414 (env-overridable) | execution_adapter.py:232-276؛ dynamic_sizer.py:187-214 | Fail-closed عند فشل الجلب (:267-276) |
| **Cooldown 4h** | risk_constants:113؛ DB table trade_cooldowns | cooldown_tracker.py؛ workflow.py:502-551 + risk /assess | **⚠️ Fail-OPEN عند timeout/HTTP** (:536-551) — الاستثناء الوحيد |
| **منع الأوامر المكررة** | idempotency_key فريد (20260630000001)؛ write-ahead broker_orders بclient_order_id فريد + lifecycle trigger (20260831000001)؛ POST يُرسل مرة واحدة (RETRYABLE=GET فقط، gateway:30,464-537)؛ AGENT_RETRY_COUNT=0 | workflow.py:1656-1747؛ order_store.py:136-284 | **متين** |
| **Heat الحافظة** | risk_constants:128-129,358 | portfolio_heat.py:43-117؛ /assess يرفض (:311-313) | Fail-closed |
| **Smart exit** | smart_exit.py | فشل → تخطي + alert متدرج بعد 3 (:42-68)؛ سعر غير طازج → تأجيل (:340-347) | Fail-safe |

### الاختراقات/المخاطر المكتشفة

1. **CRITICAL — لا أوامر خروج للوسيط:** موقع `place_order` الوحيد هو workflow.py:1751 (دخول فقط). الإغلاقات/الخروج الجزئي عبر `close_trade_atomic` RPC (DB) — لا SELL يُرسل لـIBKR أبدًا. أول إغلاق حي ← اختلاف يتجاوز $1 ← reconciliation يعطّل التداول. (Fail-safe في الاتجاه لكنه عطل تشغيلي حتمي.)
2. **MEDIUM — pending entry بلا فلتر اتجاه** (انظر القسم 17).
3. **MEDIUM — cooldown fail-open** (الاستثناء الوحيد في سلسلة الدخول).
4. **MEDIUM — حدود الحي env-relaxable بلا backstop ثانٍ.**
5. **مفتاحا إيقاف مستقلان بلا رؤية متبادلة** (orchestrator pause ≠ broker kill switch؛ ولا يمنع أيهما الخروج).
6. `PAPER_TRADING_MODE` ميت (config.py:105 بلا قارئ) — خطر توقع مشغل لأثر لا يحدث.
7. `runtime_config` يُقرأ عند الإقلاع فقط — تعديل DB أثناء التشغيل لا يُلتقط حتى restart (والتمكين يدوي-SQL فقط — لا API).
8. أعلام hard-reject معطلة عمدًا (FUNDING/BTC/MTF_4H — risk_constants:202,219,239) — قرار مالك موثق.
9. Man trades تتخطى Shariah/توافق الإشارة (تبقى risk-checked) ولا تمر بالوسيط (main.py:930-940).
10. مفتاح API واحد مشترك + dashboard مكشوف 0.0.0.0:3000 (AUDIT_REPORT P1).

**لم يُنفذ أي أمر ولم تُلمس أي حالة تشغيل خلال هذا التدقيق.**

---

## 17. Pending Entry Dependency Audit

**الإجابة المباشرة على السؤال المالي الحرج:**

### الآلية: تأكيد إغلاق شمعة — **ليست** تأخير 15 دقيقة

- لا يوجد أي مؤقت 15 دقيقة في الكود (grep شامل).
- الثوابت: `PENDING_ENTRY_EXPIRY_MINUTES = 120` (risk_constants:269)؛ `PATTERNS_REQUIRING_CONFIRMATION` (:271-274).

### المسار (entry_confirmation.py + workflow.py + scanner.py)

1. إشارة جديدة تصل Step 6 → `needs_confirmation()` (workflow.py:1459 → entry_confirmation.py:23-159): انتظار إذا تطابق نمط شمعة مدرج (:129-135) أو السعر <0.3% من دعم/مقاومة (:138-149)؛ **تخطي** الانتظار إذا MTF كامل 3/3 (:94-100) أو score ≥ threshold+10 (:110-116).
2. عند الانتظار → `save_pending_entry` يخزن صفًا في `pending_entries` بscore/threshold لحظة الإشارة (:162-219)؛ الworkflow يعيد HOLD — **لا أمر**.
3. كل دورة سكان: `check_and_confirm_pending_entries()` (scanner.py:249-256 → :309-365) يُبلّغ `confirmed=True` **فقط إذا** سعر طازج تجاوز سعر دخول الإشارة في اتجاهها (`_candle_confirmed` :259-306؛ سعر غير طازج → استمرار انتظار :288-294).
4. السكان يحقن الرموز المؤكدة في الدفعة التالية (scanner.py:306-333) → **إعادة تشغيل كاملة لـrun_workflow**.
5. في التشغيل الجديد: صف pending المؤكد يُحذف ويُستخدم **كعلامة one-shot لتخطي انتظار الشمعة فقط** (entry_confirmation.py:57-89).

### ما يُعاد جلبه وتقييمه عند التنفيذ (كل شيء — القرار القديم يُهمل)

| البند | الدليل |
|---|---|
| سعر السوق + guard الطلاقة | workflow.py:918-973 |
| Shariah | :673-713 |
| BTC/funding | :722-769 |
| فلاتر ما قبل التداول + ثقة AI | :276,317-319 |
| الارتباط | :1106-1129 |
| regime/VWAP/MTF-adjusted score والعتبة | :1189-1305، بوابة score :1358-1366 |
| فحوصات الخطر (position/concurrent/capital) | :1372-1389 |
| Circuit breaker | :1393 |
| إيقاف المشغل | :1411 |
| تحجيم/SL/TP/cooldown/heat من وكيل الخطر | :1427-1452 |
| حد رأس المال النهائي | :1560-1570 |

### الثغرتان

1. **لا فلتر اتجاه في الصف المؤكد** (`entry_confirmation.py:59-60`: فقط symbol+confirmed) → تأكيد BUY قد يتخطى انتظار الشمعة لإشارة SELL والعكس. (HIGH confidence على الكود؛ MEDIUM على الأثر — القرار النهائي يظل خلف الworkflow الكامل.)
2. `_candle_confirmed` يقارن سعر spot لحظيًا وليس شمعة مغلقة فعلية (MEDIUM confidence على الأثر).

---

## 18. Broker Execution Audit

**بدون تنفيذ أوامر — تدقيق كود فقط.**

### البنية

| الملف | السطور | الدور | التصنيف |
|---|---|---|---|
| `main.py` | 235 | FastAPI :8006؛ endpoints: POST /order، GET /balance، /positions، /order/{id}، DELETE /order/{id}، POST /reconcile؛ lifespan يستعيد kill switch + يشغل مجدول reconciliation (300s) | **IMPLEMENTED** |
| `execution_adapter.py` | 792 | البوابة النهائية: فحص LIVE_TRADING_ENABLED مرتين (:203,:358 داخل lock)، نطاق notional، حد التزامن، write-ahead قبل أي شبكة، UNKNOWN لا يُعتبر رفضًا أبدًا | **IMPLEMENTED** |
| `ibkr_gateway_client.py` | 711 | عميل Client Portal عبر IBeam؛ HTTPS إجباري؛ POST مرة واحدة؛ تصنيف reply-prompts (auto-confirm لقائمة whitelist آمنة :117-132) | **IMPLEMENTED / live-behavior UNVERIFIED** |
| `kill_switch.py` | 59 | persist/load في runtime_config؛ تمكين يرفض عند فشل DB؛ تعطيل يفرض False فورًا | **IMPLEMENTED** |
| `order_store.py` | 388 | write-ahead إلى broker_orders؛ dedupe على client_order_id؛ حل UNKNOWN بأدلة فقط | **IMPLEMENTED** |
| `reconciliation.py` | 470 | دورة 300s + /reconcile: حل UNKNOWN/معلق، مقارنة مراكز DB مقابل IBKR (توقيع sign+remaining_quantity، USD، سماحية 60s)؛ mismatch >$1 → تعطيل حي + alert حرج | **IMPLEMENTED** |
| tests/ (4 ملفات) | 53 اختبارًا | adapter/gateway/main/reconciliation (mocked) | **IMPLEMENTED** (غير متتبعة!) |

### التصنيف المطلوب

- **IMPLEMENTED:** كل الملفات أعلاه بمنطق متماسك (طبقات ثلاث: orchestrator checks → risk agent /assess → adapter gates).
- **UNVERIFIED:** السلوك الحي أمام بوابة IBKR حقيقية (تحقق Paper أُجهض في مرحلته الأولى لغياب اعتماد + hosted DB drift — IBKR_PAPER_VALIDATION_REPORT §Phase 1)؛ persistence الـkill switch على المستضافة.
- **MISSING:** توجيه أوامر الخروج (SELL) للوسيط؛ أي API/CLI لتسليح LIVE_TRADING_ENABLED (SQL يدوي فقط، موثق في migration 20260817000001:25-29).
- **DUPLICATED:** لا ازدواج داخل broker_execution (المسار الحصري للأوامر).
- **UNKNOWN:** ممارسة التسليح الفعلية في الإنتاج.

### IBeam integration

- صورة `voyz/ibeam:latest` (compose:149-175)؛ منفذ 5000 داخلي فقط؛ healthcheck على auth/status بTLS self-signed.
- broker يعتمد `service_healthy` للبوابة (F17-3) ويستخدم `IBKR_GATEWAY_URL=https://ibkr_gateway:5000` مع تحقق TLS افتراضيًا ON (CA bundle أو opt-out صريح مسجل).

---

# الجزء الثاني — التقرير النهائي

## 19. Final Classification Table

| Path | Classification | Reason | Evidence | Confidence | Action |
|---|---|---|---|---|---|
| `agents/broker_execution/` (غير المتتبع) | MUST_COMMIT | خدمة compose + وضع الحي + 53 اختبارًا | compose:205، workflow.py:1751، health_checker:64 | HIGH | **COMMIT** |
| `shared/{db_typing,asset_types}.py` | MUST_COMMIT | يستوردها 10 ملفات متتبعة | auth.py:29، scanner.py:24… | HIGH | **COMMIT** |
| `shared/risk_constants_baseline.json` + 4 shared tests | MUST_COMMIT | CI يشغّل أحدها صراحة | ci.yml | HIGH | **COMMIT** |
| `supabase/migrations/` (17) + `config.toml` | MUST_COMMIT | schema النظام الحالي | كل الجداول الحرجة | HIGH | **COMMIT** (مع إعادة تسمية الملفين غير القياسيين قبل أول push) |
| `.github/workflows/ci.yml` | MUST_COMMIT | لا CI بدونها | — | HIGH | **COMMIT** |
| `tests/` (جذر 11 ملفًا) | MUST_COMMIT | testpaths + اختبارات migration الوحيدة الآلية | pyproject:70 | HIGH | **COMMIT** |
| `scripts/{__init__.py, deploy_fixes.sh, rebuild.sh, smoke_test.py}` | MUST_COMMIT | package marker + نشر + QA | main.py:271، docstrings | MEDIUM–HIGH | **COMMIT** |
| كل untracked الفرونت‌إند (routes/auth/proxies/components/hooks/lib/tests) | MUST_COMMIT | البديل الوحيد للصفحات المحذوفة | grep صفر مراجع للقديم | HIGH | **COMMIT** |
| اختبارات agents غير المتتبعة (5 ملفات) | MUST_COMMIT | تغطية CI | pytest | HIGH | **COMMIT** |
| الـ104 تعديلًا + 23 حذفًا | MUST_COMMIT | عمل R2 المختبر محليًا | diff +8310/−5994 | HIGH | **COMMIT** (بعد مراجعتكما) |
| `order_store.py` (المتتبع الوحيد في broker) | KEEP | ملكية صحيحة | — | HIGH | **KEEP** |
| كل المتتبع الحالي (agents/shared/scripts/supabase/frontend/configs) | KEEP | أساس النظام | — | HIGH | **KEEP** |
| migrations الـ42 جميعها | KEEP | قاعدة صارمة + سلسلة سليمة | القسم 11 | HIGH | **KEEP** |
| `.codex/ .freebuff/ .mimosa/ .project/ .trae/` | KEEP (محلي) | أدوات AI شخصية | ls | HIGH | **KEEP + gitignore** |
| تقارير الجذر التاريخية (9 MD) | ARCHIVE | لقطات زمنية متراكبة | القسم 5-ج | HIGH | **ARCHIVE** (إبقاء SESSION_FINDINGS + Go-Live بقراركما) |
| `FIXS/` (5) | ARCHIVE | خطط تصميمية منفذة/معلقة | order_store docstring | HIGH | **ARCHIVE** |
| `specs/`, `report/`, `docs/plans/`, `DESIGN.md`, `PRODUCT.md`, `AGENTS.md` | ARCHIVE | تاريخية/داخلية | gitignore أصلًا | HIGH | **ARCHIVE** |
| `scripts/test_{gemma,reddit,supabase,telegram}.py` | ARCHIVE | أدوات يدوية بمفاتيح حقيقية | docstrings | HIGH | **ARCHIVE** أو إبقاء يدوي |
| `ZCode-3.11.2-win-x64.exe` | DELETE_CANDIDATE | 163MB بلا أي reference | grep | HIGH | **DELETE LATER** |
| root `package.json`+`package-lock.json`+`node_modules/` | DELETE_CANDIDATE | تبعية شاردة 59B | grep | MEDIUM | **DELETE LATER** (تأكيد أخير) |
| `.tmp_*.txt`, `.r22_*`, `_audit_files.txt`, `supabase/.temp`, `.branches` | DELETE_CANDIDATE | مولّدة/مؤقتة | ls + محتوى | HIGH | **DELETE LATER** |
| `scripts/qa_*` (8) | DELETE_CANDIDATE | obsolete (gitignored أصلًا) | تواريخ Apr/May | HIGH | **DELETE LATER** |
| الفرونت الميت (9 ملفات + سلسلة ×3 + 8 exports) | DELETE_CANDIDATE | "لم أجد أي reference بعد فحص src+tests+configs" | القسم 5-ب | HIGH | **DELETE LATER** |
| `.r1_key.tmp`, `.r22_status.env` | DELETE_CANDIDATE ⚠️ | أسرار محتملة | فحص محتوى مقنّع | HIGH | **DELETE يدويًا فورًا + تدوير مفاتيح** |
| `_mtf_score_adjustment` (workflow.py:376-387) | DELETE_CANDIDATE | dead code موثق | CODE_REVIEW 08-17:312 | HIGH | **DELETE LATER** |
| لوحا التحكم المزدوجان | MOVE_CANDIDATE/قرار | ازدواج معماري كامل | القسم 5-أ | HIGH | **INVESTIGATE** → قرار توحيد |
| `weekly_strategy_analyzer.py` (موقع scripts/) | MOVE_CANDIDATE | مكتبة runtime | main.py:271 | MEDIUM | **MOVE LATER** أو توثيق |
| root `package.json` الغاية | UNKNOWN | لا مستهلك معروف | grep | MEDIUM | **INVESTIGATE** |
| حالة Supabase المستضافة (F20-1) | UNKNOWN | إصلاح غير موثق | IBKR report vs SESSION 21 | MEDIUM | **INVESTIGATE** |
| حالة الـ16 اختبارًا الفاشلة | UNKNOWN | لم تُشغَّل (قراءة-فقط) | AUDIT_REPORT | LOW | **INVESTIGATE** |
| ممارسة تسليح LIVE فعليًا | UNKNOWN | لا API ولا script | migration docstring | MEDIUM | **INVESTIGATE** |

## 20. Executive Report

### 1) EXECUTIVE SUMMARY — أهم 10 مشاكل

1. **الـGit لا يحتوي النظام** — 5 أسابيع عمل خارج المستودع؛ fresh clone لا يقلع. **(CRITICAL)**
2. **لا أوامر خروج (SELL) للوسيط في الوضع الحي** — الإغلاقات DB-only؛ أول إغلاق حي يفجّر قاعدة الـ$1 ويوقف التداول. **(CRITICAL)**
3. **تعارض استراتيجي IBKR-vs-Alpaca** بلا وثيقة حسم. **(HIGH)**
4. **أسرار على القرص** (`.r1_key.tmp`، `.r22_status.env`) + مفتاح API واحد مشترك. **(HIGH)**
5. **Supabase المستضافة منحرفة عن الـmigrations** (F20-1) — غير موثق الإصلاح. **(HIGH)**
6. **cooldown fail-open** عند timeout — الاستثناء الوحيد في سلسلة الدخول. **(MEDIUM-HIGH)**
7. **pending entry بلا فلتر اتجاه** عند التأكيد. **(MEDIUM-HIGH)**
8. **لوحا تحكم مزدوجان** + 9 ملفات ميتة + مكتبتا charts. **(MEDIUM)**
9. **CI خارج Git وبفجوات بنيوية** (لا docker، لا migrations حية، لا E2E، smoke غير مربوط). **(MEDIUM)**
10. **فجوة seed** — seed.sql فارغ وseed_db.py غير موصول بدورة reset. **(MEDIUM)**

### 2) GIT INTEGRITY

`REPRODUCIBLE FROM FRESH CLONE: NO` — التفصيل في [القسم 2](#2-fresh-clone-reproducibility).

### 3) MUST COMMIT

القائمة الكاملة في [القسم 3](#3-untracked-files--التحليل-الكامل) والجدول النهائي [19](#19-final-classification-table): broker_execution كاملًا، db_typing/asset_types، 17 migration + config.toml، CI، tests/ الجذر، scripts الأربعة، كل untracked الفرونت‌إند، 5 اختبارات agents — **بالإضافة إلى** اعتماد الـ104 تعديلًا والـ23 حذفًا.

### 4) KEEP

كل المتتبع الحالي + migrations الـ42 + untracked المصنف MUST_COMMIT + أدوات AI المحلية (على القرص).

### 5) DELETE CANDIDATES (لا حذف الآن)

القائمة في القسم 19 — أبرزها: ZCode exe، root node_modules، الملفات المؤقتة، الفرونت الميت، qa_*، **والأسرار (يدويًا + تدوير)**.

### 6) ARCHIVE CANDIDATES

سلسلة التقارير التاريخية التسعة + FIXS/ + specs/ + report/ + docs/plans + DESIGN/PRODUCT/AGENTS — إلى `docs/archive/` (وهو ما يوصي به Go-Live FIX-A10 نفسه). يبقى في الجذر: SESSION_FINDINGS + Go-Live Plan + README (بعد تحديثه).

### 7) DUPLICATES

لوحا التحكم، useRealtimePositions، calculations.ts، CODE_REVIEW_FINDINGS القديم، seed stub-vs-script. migrations المكررة = مقصودة (KEEP).

### 8) SOURCE-OF-TRUTH CONFLICTS

أربعة تتطلب قراركم: IBKR-vs-Alpaca، المستضافة-vs-migrations، risk constants (docs-vs-code — اعتمد الكود ووسّع baseline guard إلى الثوابت المنحرفة)، seed (seed_db.py وحده حتى الحسم).

### 9) STRUCTURAL PROBLEMS

(1) ملفات متتبعة تستورد وحدات غير متتبعة؛ (2) مكتبة runtime داخل scripts/ تعتمد على `__init__.py` غير متتبع؛ (3) لوحا تحكم في production معًا؛ (4) لا canonical معلن للتوثيق؛ (5) تسميتا migration غير قياسيتين؛ (6) uv.lock مستثنى + قيود >= → بناء غير حتمي؛ (7) .env.example ناقص متغيرات حرجة (backend وfrontend)؛ (8) لا `__init__.py` في risk_management/tests؛ (9) 14 فرعًا قديمًا وmain متخلف؛ (10) .gitignore لا يغطي أدوات AI الجديدة وsupabase/.temp والـexe والـtmp.

### 10) DOCUMENTATION DRIFT

الجدول الكامل في [القسم 15](#15-documentation-drift) — عشرة بنود، أخطرها: أرقام MASTER-REFERENCE القديمة تعرض كحقائق، inventory الـGo-Live يحوي ثوابت غير موجودة، وبرومبت analyzer "/4" خاطئ.

### 11) TRADING SAFETY RISKS

المصفوفة الكاملة في [القسم 16](#16-critical-safety-audit) — أهمها: غياب أوامر الخروج للوسيط (CRITICAL)، cooldown fail-open، pending بلا فلتر اتجاه، حدود حي env-relaxable، مفتاحا إيقاف منفصلان، PAPER_TRADING_MODE ميت. **نقاط القوة:** منع التكرار متين ثلاثي الطبقات، LIVE_TRADING_ENABLED افتراضيًا OFF ومستمر عبر restart، والإغلاق الذاتي عند أي drift.

**Pending entries:** يُعاد التقييم الكامل عند التنفيذ (القرار القديم يُهمل) — التفصيل الحرفي في [القسم 17](#17-pending-entry-dependency-audit).

**Broker execution:** IMPLEMENTED بالكامل منطقيًا / UNVERIFIED حيويًا / MISSING: توجيه الخروج + API التسليح — [القسم 18](#18-broker-execution-audit).

### 12) UNKNOWN

(1) هل الـ16 اختبارًا الفاشلة ما زالت فاشلة؛ (2) حالة hosted Supabase؛ (3) غاية root package.json؛ (4) ممارسة تسليح LIVE الفعلية؛ (5) محتوى ملفات الأسرار (قنّنت عمدًا)؛ (6) قرار IBKR-vs-Alpaca؛ (7) سلوك IBeam/IBKR الحي.

### 13) RECOMMENDED CLEANUP PLAN — ست مراحل، لم يُنفذ شيء

**Phase 1 — Git integrity (الأعلى أولوية)**
راجعا واعتمدا الـ104 تعديلًا/الحذف؛ ثم commits منطقية (اقتراح 6): broker_execution كاملًا؛ shared+اختبارات الأمن؛ migrations+config (بإعادة تسمية غير القياسيين قبل أول push)؛ CI؛ الفرونت‌إند غير المتتبع؛ scripts+tests الجذر. وسّعا .gitignore (أدوات AI، supabase/.temp|.branches، *.exe، .r22_*، .tmp_*). push `clean-main`. حسم مصير `main` والفروع الـ13.

**Phase 2 — Source of truth**
حسم IBKR-vs-Alpaca كتابيًا؛ اعتماد risk_constants.py مرجعًا للأرقام + توسيع baseline guard (MAX_CONCURRENT_POSITIONS، MAX_TRADE_CAPITAL_PCT، correlation، regime multipliers)؛ تحديث README (7 وكلاء/8006/IBeam)؛ إصلاح برومبت analyzer "/4" وحذف `_mtf_score_adjustment`؛ توثيق حالة/إصلاح hosted drift.

**Phase 3 — Safe archive**
إنشاء docs/archive/ ونقل السلسلة التاريخية + FIXS + specs + report (نقلًا لا حذفًا)؛ الجذر يبقى: SESSION_FINDINGS، Go-Live، README.

**Phase 4 — Safe deletion (بعد 1-3 فقط)**
الأسرار يدويًا + تدوير المفاتيح → المؤقتات → الفرونت الميت → qa_* → root node_modules/package.json (بتأكيد أخير) → exe.

**Phase 5 — Structural reorganization**
توحيد الداشبورد (اختيار stack واحدة)؛ نقل weekly_strategy_analyzer أو توثيق الاعتماد؛ إكمال .env.example (backend: MATS_ENV/RISK_PORT/hosts؛ frontend: MATS_API_KEY/URLs/RATE_LIMIT)؛ إضافة `__init__.py` لاختبارات risk؛ ملء seed.sql أو ربط seed_db.py بدورة reset.

**Phase 6 — Verification**
تمرين fresh clone كامل (clone → sync → supabase db reset → seed → compose up → smoke_test)؛ CI أخضر محليًا وعلى GitHub؛ إعادة تشغيل الـ42 migration على قاعدة نظيفة؛ pytest كاملة على المكدس المحلي؛ ثم جلسة IBKR paper مكملة لإغلاق بنود UNVERIFIED.

---

## خاتمة

الكود — وبخاصة طبقة تنفيذ الأوامر ودفاعاتها — في حالة أفضل بكثير من حالة المستودع الذي يحتويها. الخطر الأكبر الآن ليس في منطق التداول بل في أن **~75% من ذلك المنطق موجود على هذا الجهاز فقط**، مع ثغرة تصميمية واحدة جوهرية (غياب أوامر الخروج للوسيط) وثغرتين اتجاهيتين (فلتر اتجاه الـpending، وfail-open الـcooldown) تستحقان إصلاحًا قبل أي خطوة نحو الوضع الحي.

> **حالة الجلسة:** تحليلية بالكامل — لم يُحذف أو يُعدّل أو يُنقل أو يُنكّمِت أي ملف، ولم تُنفذ أي خطة من الخطوات أعلاه. بانتظار مراجعتك مع ChatGPT وتعليماتك التنفيذية.
