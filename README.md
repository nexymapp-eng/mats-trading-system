<div align="center">

# 🤖 MATS — Multi-Agent Trading System

<p>
  <img src="https://img.shields.io/badge/Python-3.12+-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/FastAPI-0.109+-009688?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/Next.js-14-000000?style=for-the-badge&logo=next.js&logoColor=white" alt="Next.js">
  <img src="https://img.shields.io/badge/PostgreSQL-16-4169E1?style=for-the-badge&logo=postgresql&logoColor=white" alt="PostgreSQL">
  <img src="https://img.shields.io/badge/Supabase-PostgreSQL-3ECF8E?style=for-the-badge&logo=supabase&logoColor=white" alt="Supabase">
  <img src="https://img.shields.io/badge/Docker-Compose-2496ED?style=for-the-badge&logo=docker&logoColor=white" alt="Docker">
</p>

<p>
  <strong>A Shariah-compliant, Paper-First automated trading system</strong><br/>
  featuring a deterministic <code>core-v2</code> trading kernel, statistical backtester, multi-agent microservices, and a Next.js 14 monitoring dashboard.
</p>

</div>

---

## 📋 Table of Contents

- [Architecture Overview](#-architecture-overview)
- [Project Structure](#-project-structure)
- [Documentation & Execution Plans](#-documentation--execution-plans)
- [Prerequisites](#-prerequisites)
- [Quick Start](#-quick-start)
- [Environment Variables](#-environment-variables)
- [Database Migrations](#-database-migrations)
- [Testing & Quality Gates](#-testing--quality-gates)
- [Disclaimer](#-disclaimer)

---

## 🏗️ Architecture Overview

MATS is structured around two clearly separated layers as the system transitions to a hardened **Paper-First** US equities kernel (per [`ADR-001`](docs/decisions/ADR-001-broker-alpaca.md)):

1. **`core-v2` Trading Kernel & Backtester (`core/`, `backtester/`, `db/`, `params.yaml`)**
   - **Single-process kernel** (`core/main.py`): One FastAPI server + one APScheduler (`--workers 1`) coordinating strategy evaluation, human-approved Shariah compliance gates, fail-closed risk checks, risk-budget position sizing, and EOD flatten state machine (`trading_halt`).
   - **Single Source of Truth** (`params.yaml` v0.9.0): Versioned governing parameters for risk limits, market calendar (`XNYS`), transaction cost model, and strategy rules.
   - **Statistical Backtester** (`backtester/`): Bar-by-bar event engine consuming the live `core` pipeline, transaction cost/slippage modeling, Deflated Sharpe Ratio (DSR), cycle gates, and pre-registered experiment logging.
   - **Isolated PostgreSQL 16** (`docker-compose.core.yml`, `db/migrations/`): Internal network only (no published DB ports, zero `anon` surface) with append-only audit permissions enforced via the `mats_app` database role.

2. **Legacy Multi-Agent Stack & Dashboard (`agents/`, `shared/`, `frontend/`, `supabase/`)**
   - **7 FastAPI microservices** (`orchestrator`, `shariah_compliance`, `technical_analysis`, `news_sentiment`, `risk_management`, `monitoring`, `broker_execution`) with shared Pydantic v2 utilities in `shared/`.
   - **Next.js 14 Dashboard** (`frontend/`): Real-time trading UI built with TypeScript, Tailwind CSS, Recharts, Vitest, and Playwright.
   - **Supabase PostgreSQL** (`supabase/migrations/`): 41 SQL migrations supporting the legacy microservices stack.

---

## 📁 Project Structure

```text
mats-trading-system/
├── core/                         # core-v2 single-process trading kernel
│   ├── advisor/                  # Isolated AI advisory & sentiment reporting (non-decision)
│   ├── compliance/               # Human-approved Shariah gate & static screens
│   ├── config/                   # params.yaml loader & strict PAPER_MODE guard
│   ├── data/                     # Market calendar (XNYS) & optimistic-locking DB helpers
│   ├── execution/                # SimGateway & execution boundary
│   ├── monitors/                 # EOD flatten state machine & system_state halt guard
│   ├── pipeline/                 # Direct-call decision chain & fail-closed risk gate
│   ├── risk/                     # Limits, portfolio heat, cooldown, risk-budget sizing
│   ├── scheduler/                # Single-instance APScheduler jobs
│   ├── strategy/                 # Pure indicators, patterns, regime, VWAP, MTF, smart exit
│   ├── tests/                    # Kernel & structural guard tests
│   └── main.py                   # FastAPI kernel entrypoint (/health, /v1/kernel, /v1/params)
│
├── backtester/                   # Historical simulation & statistical validation engine
│   ├── data/                     # Alpaca bar loader, Parquet cache, historical score strip
│   ├── tests/                    # Bit-exact manual reference, DSR, & cycle gate tests
│   ├── costs.py / fills.py       # SEC/TAF fees, slippage, marketable-limit & gap-stop fills
│   ├── dsr.py / cycle_gates.py   # Deflated Sharpe Ratio & repair-cycle gates
│   ├── engine.py / policies.py   # Bar-by-bar event engine & hypothesis policies
│   └── metrics.py / report.py    # Performance metrics & experiment report generator
│
├── agents/                       # Legacy 7 FastAPI microservices
│   ├── orchestrator/             # Workflow coordinator, scanner, Telegram alerts
│   ├── shariah_compliance/       # Shariah screening service
│   ├── technical_analysis/       # Technical indicator & pattern service
│   ├── news_sentiment/           # RSS/news collectors & Gemini sentiment service
│   ├── risk_management/          # Dynamic sizer, SL/TP, correlation, heat
│   ├── monitoring/               # Health checker, metrics, alerts
│   └── broker_execution/         # Frozen IBKR reference adapter (per ADR-001)
│
├── shared/                       # Shared models, config, logger, auth, DB helpers, tests
├── frontend/                     # Next.js 14 App Router dashboard + Vitest/Playwright tests
├── db/                           # core-v2 PostgreSQL 16 migrations (6) & app-role bootstrap
├── supabase/                     # Legacy Supabase config & migrations (41)
├── scripts/                      # Operations, seeding, diagnostics, & smoke-test scripts
├── tests/                        # Integration & cross-session regression tests
├── docs/                         # Active governing plans, tracking, ADRs, gates, & reports
├── .github/workflows/ci.yml      # GitHub Actions CI (ruff, pyright, pytest, frontend)
├── params.yaml                   # Single source of truth for core-v2 parameters (v0.9.0)
├── pyproject.toml                # Python 3.12+ dependencies, ruff, pyright, & pytest config
├── docker-compose.core.yml       # core-v2 kernel + internal Postgres 16 stack
├── docker-compose.yml            # Legacy multi-agent + dashboard stack
├── core.Dockerfile               # Slim image for trading-core
├── backend.Dockerfile            # Image for legacy Python agents
└── .env.example                  # Complete environment variable template
```

---

## 📚 Documentation & Execution Plans

Start from **[`docs/README.md`](docs/README.md)** for the full structured guide. Key documents:

| Document | Description |
|---|---|
| [`docs/MATS-Go-Live-Master-Plan.md`](docs/MATS-Go-Live-Master-Plan.md) | **Master Plan (v2.0)** — Architecture, risk framework, gates `G0`–`G4`, Paper-Only roadmap |
| [`docs/MATS-Agent-Execution-Plan.md`](docs/MATS-Agent-Execution-Plan.md) | **Execution Plan (v1.1)** — 53-session roadmap (`PRE`, `P0`–`P4`, `ADP`) & protocols |
| [`docs/MATS-Execution-Starter-Guide.md`](docs/MATS-Execution-Starter-Guide.md) | **Starter Guide** — Daily execution workflow and acceptance criteria |
| [`docs/progress.md`](docs/progress.md) | **Progress Board** — Current milestone status (`P0` signed off at `G0`, `P1` active) |
| [`docs/code-inventory.md`](docs/code-inventory.md) | **Code Inventory** — Live `file:line` map for fixes `FIX-A1` through `FIX-C8` |
| [`docs/security-model.md`](docs/security-model.md) | **Security Model** — Internal-network Postgres, `mats_app` ACLs, zero `anon` surface |
| [`docs/decisions/ADR-001-broker-alpaca.md`](docs/decisions/ADR-001-broker-alpaca.md) | **ADR-001** — Alpaca US Equities Paper-Only & single-kernel decision |
| [`docs/gates/G0-evidence.md`](docs/gates/G0-evidence.md) | **Gate G0 Evidence** — Verified 7/7 pass evidence package |
| [`docs/agent-reports/INDEX.md`](docs/agent-reports/INDEX.md) | **Session Reports Index** — All `PRE`, `P0`, and `P1` session reports |

---

## 📦 Prerequisites

- **Python 3.12+**
- **Node.js 20+** (for `frontend/`)
- **Docker & Docker Compose**
- **Alpaca Paper Trading API keys** (for `core-v2` market data / paper execution)
- **Supabase / PostgreSQL** and **Google AI Studio** keys (for legacy stack / advisory features)

---

## 🚀 Quick Start

### 1. Clone & Configure Environment

```bash
git clone https://github.com/nexymapp-eng/mats-trading-system.git
cd mats-trading-system

cp .env.example .env
# Edit .env with your credentials (never commit .env)

cp frontend/.env.example frontend/.env.local
```

### 2. Run the `core-v2` Kernel (Docker Compose)

```bash
docker compose -f docker-compose.core.yml up -d --build
```

- Exposes `trading-core` on port `8080` (`GET /health`, `GET /v1/kernel`, `GET /v1/params`).
- PostgreSQL 16 runs on the internal Docker network only with no published host ports.
- See [`db/README.md`](db/README.md) for applying migrations and bootstrapping the restricted `mats_app` role.

### 3. Local Python & Frontend Development

```bash
# Python environment
python -m venv .venv
pip install -e ".[dev]"

# Frontend dashboard
cd frontend
npm ci
npm run dev
```

### 4. Run Legacy Full Stack (Optional Reference)

```bash
docker compose up -d --build
```

---

## 🔧 Environment Variables

See [`.env.example`](.env.example) for the complete, documented list of environment variables covering both `core-v2` (`MATS_ENV`, `POSTGRES_*`, `DATABASE_URL`, `API_KEY_INTERNAL`, Alpaca Paper keys) and the legacy agent stack.

---

## 🗄️ Database Migrations

- **`core-v2` (`db/migrations/`)**: 6 idempotent PostgreSQL 16 migrations (`core_init`, `optimistic_lock_version`, `shariah_reviews`, `ai_advisory_log`, `audit_append_only`, `experiments_log`). See [`db/README.md`](db/README.md).
- **Legacy Stack (`supabase/migrations/`)**: 41 Supabase PostgreSQL migrations.

---

## 🧪 Testing & Quality Gates

All automated checks match [`.github/workflows/ci.yml`](.github/workflows/ci.yml):

```bash
# Backend lint & typecheck
ruff check .
pyright

# Backend tests (unit / non-integration suite)
MATS_API_KEY=test-mats-api-key AGENT_HOST=127.0.0.1 pytest

# Frontend lint, typecheck & unit tests
cd frontend
npm run lint
npx tsc --noEmit
npx vitest run
```

---

## ⚠️ Disclaimer

> This software is provided for **research and Paper-Trading evaluation only**. `mode.paper_only` and `mode.paper_mode` are locked to `true` in `params.yaml`, and live capital execution remains frozen per [`docs/MATS-Go-Live-Master-Plan.md`](docs/MATS-Go-Live-Master-Plan.md).

---

<div align="center">
  <sub>MATS — Multi-Agent Trading System · Maintained under Nexym (`nexymapp-eng`)</sub>
</div>
