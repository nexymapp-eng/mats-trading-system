# MATS trading-core kernel image (P0-14, Master-Plan §14.4 local form).
#
# The kernel is ONE FastAPI process + ONE APScheduler (C4) — the decision
# chain runs by direct calls inside this container (C3), so the image
# needs ONLY what core/ imports: fastapi, uvicorn, apscheduler, pydantic,
# PyYAML. Deliberately NOT the agents/pandas/TA-Lib stack: the kernel is
# a small, auditable surface (Legacy §8: what is abandoned stays out).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# curl powers the compose healthcheck (§14.4 test verbatim).
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

# Pinned kernel runtime deps (versions match the dev venv; upgrade = a
# reviewed params/version change, never a silent float).
# psycopg[binary] (P0-16-F1, H6): the kernel READS `trading_halt` from the
# live Postgres at boot (§14.3-9 / R9) — without the driver the boot gate
# refuses on `state_unavailable` instead of on a real halt (debt-ledger 150).
# Pinned to the dev-venv version; binary wheels need no libpq build step.
RUN pip install --no-cache-dir \
    "fastapi==0.135.3" \
    "uvicorn==0.44.0" \
    "apscheduler==3.11.2" \
    "pydantic==2.13.5" \
    "PyYAML==6.0.3" \
    "psycopg[binary]==3.3.5"

# The kernel imports only core/ and reads params.yaml at the repo root
# (R5). Nothing else is baked in — no agents/, no legacy modules.
COPY core/ ./core/
COPY params.yaml ./params.yaml

EXPOSE 8080

# workers=1 إلزامي (C4): المجدول الوحيد — لا تكرار مهام. The launcher
# (core.main:main) also refuses a UVICORN_WORKERS != 1 environment.
CMD ["python", "-m", "core.main"]
