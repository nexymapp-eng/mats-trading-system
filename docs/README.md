# MATS — Documentation & Plans Hub

This directory contains the **active plans, architecture decisions, security model, progress tracking, and session reports** for the **MATS (Multi-Agent Trading System)** project.

> **Repository Cleanliness Note:** Superseded historical archives (`docs/archive/`), raw terminal evidence dumps (`docs/agent-artifacts/`), and duplicate planning copies (`go live phase/`) are excluded from this repository to keep the documentation tree focused and maintainable.

---

## 1. Governing Plans & Guides (الخطط الحاكمة والأدلة)

Read in order of precedence:

| Document | Purpose | Version / Scope |
|---|---|---|
| [MATS-Go-Live-Master-Plan.md](MATS-Go-Live-Master-Plan.md) | **Master Plan (Authoritative)** — Architecture, risk rules, gates `G0`–`G4`, and Paper-First roadmap | v2.0 |
| [MATS-Agent-Execution-Plan.md](MATS-Agent-Execution-Plan.md) | **Execution Plan** — 53-session roadmap (`PRE`, `P0`–`P4`, `ADP`), protocols, and acceptance criteria | v1.1 |
| [MATS-Execution-Starter-Guide.md](MATS-Execution-Starter-Guide.md) | **Starter Guide** — Daily workflow, pre-flight checklist, and Phase 0 day-by-day guide | v1.0 |
| [DEPENDENCY_GIT_INTEGRITY_AUDIT_2026-09-08.md](DEPENDENCY_GIT_INTEGRITY_AUDIT_2026-09-08.md) | **Baseline Audit** — Comprehensive dependency, Git, security, and safety audit | 2026-09-08 |

---

## 2. Architecture, Security & Decisions (المعمارية والأمان والقرارات)

| Document | Purpose |
|---|---|
| [decisions/ADR-001-broker-alpaca.md](decisions/ADR-001-broker-alpaca.md) | **ADR-001** — Selection of Alpaca (US Equities, Paper-Only) & single `trading-core` kernel |
| [security-model.md](security-model.md) | **`core-v2` Security Model** — Network-isolated Postgres, `mats_app` append-only ACLs, zero `anon` surface |
| [code-inventory.md](code-inventory.md) | **Code Inventory** — Live `file:line` map for all 25 fixes (`FIX-A1`..`FIX-C8`) |
| [gates/G0-evidence.md](gates/G0-evidence.md) | **Gate G0 Sign-Off Package** — Verified 7/7 pass evidence & sign-off (`v0.2.0-base`) |

---

## 3. Progress, Logs & Session Reports (التقدم والسجلات وتقارير الجلسات)

| Document | Purpose |
|---|---|
| [progress.md](progress.md) | **Project Progress Board** — Phase completion status, test counts, and project health indicators |
| [execution-log.md](execution-log.md) | **Daily Execution Log** — Chronological log of completed sessions and key decisions |
| [agent-reports/INDEX.md](agent-reports/INDEX.md) | **Session Reports Index** — Index of all `PRE`, `P0`, and `P1` session & review reports |
| [agent-reports/CHARTER-P1-5-R3-repair-cycle.md](agent-reports/CHARTER-P1-5-R3-repair-cycle.md) | **Repair Cycle Charter** — Pre-registered hypothesis protocol & DSR/OOS statistical gates |
| [agent-memory/AGENT-MEMORY.md](agent-memory/AGENT-MEMORY.md) | **Agent Memory (`MEM-001`..`MEM-066`)** — Persistent technical lessons and regression guardrails |
| [SESSION_FINDINGS.md](SESSION_FINDINGS.md) | **Legacy Defect Register** — Historical findings tracked across early stabilization sessions `01`–`19` |
