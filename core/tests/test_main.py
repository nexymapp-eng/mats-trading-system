"""P0-14 tests: the kernel shell (core/main.py) and its boot gates.

The kernel is exercised through httpx's ASGI transport (in-process — no
network) under anyio, with the Starlette lifespan driven explicitly so
the boot gates run on a real asyncio loop — which the single
AsyncIOScheduler needs to start. A healthy boot reports paper mode, the
params fingerprint, and exactly the four mandated scheduler jobs; a
legacy ``PAPER_TRADING_MODE=false`` environment REFUSES the boot
(session criterion 3 — documented by test, fail-closed); a ``workers>1``
runtime is refused by the C4 structure gate.

Every test strips the two governing env vars and clears the params cache
first, so injected state cannot leak between tests (C6 discipline).
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from core.config.params import get_params, params_fingerprint
from core.main import create_app, params_version_hint
from core.main_test_support import (
    CoreBootError,
    KernelBuildError,
    verify_kernel_structure,
)
from core.scheduler.jobs import (
    MANDATED_JOB_IDS,
    build_scheduler,
    shutdown_scheduler,
    start_scheduler,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from fastapi import FastAPI

pytestmark = pytest.mark.anyio


@pytest.fixture()
def app(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    get_params.cache_clear()
    monkeypatch.delenv("PAPER_" + "TRADING_MODE", raising=False)
    monkeypatch.delenv("UVICORN_WORKERS", raising=False)
    return create_app()


class _KernelClient:
    """ASGI client + explicit lifespan: boot gates run, scheduler starts."""

    def __init__(self, app: FastAPI) -> None:
        self._app = app
        self._client: httpx.AsyncClient | None = None
        self._lifespan_cm: Any = None

    async def __aenter__(self) -> httpx.AsyncClient:
        self._lifespan_cm = self._app.router.lifespan_context(self._app)
        await self._lifespan_cm.__aenter__()
        transport = httpx.ASGITransport(app=self._app)
        self._client = httpx.AsyncClient(
            transport=transport, base_url="http://kernel.test"
        )
        return await self._client.__aenter__()

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        tb: Any,
    ) -> Any:
        assert self._client is not None
        client_result = await self._client.__aexit__(exc_type, exc_value, tb)
        lifespan_result = await self._lifespan_cm.__aexit__(exc_type, exc_value, tb)
        return client_result if client_result is not None else lifespan_result


@asynccontextmanager
async def _kernel(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with _KernelClient(app) as client:
        yield client


@pytest.fixture()
def fingerprint() -> str:
    return params_fingerprint(get_params())


class TestHealthyBoot:
    async def test_health_returns_200_with_kernel_self_report(
        self, app: FastAPI, fingerprint: str
    ) -> None:
        async with _kernel(app) as test_client:
            response = await test_client.get("/health")
        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "ok"
        assert payload["mode"] == "paper"
        assert payload["paper_mode"] is True
        assert payload["params_version"] == "0.7.0"
        assert payload["params_fingerprint"] == fingerprint
        assert payload["workers"] == 1
        # APScheduler returns jobs by next-run time, so the invariant is
        # the exact SET of mandated ids, not registration order.
        assert sorted(payload["scheduler_jobs"]) == sorted(MANDATED_JOB_IDS)
        assert payload["notes"] == []

    async def test_kernel_report_documents_the_c4_structure(self, app: FastAPI) -> None:
        async with _kernel(app) as test_client:
            response = await test_client.get("/v1/kernel")
        payload = response.json()
        assert response.status_code == 200
        assert payload["workers"] == 1
        assert sorted(payload["jobs"]) == sorted(MANDATED_JOB_IDS)
        assert payload["internal_rest_calls"] == 0
        assert payload["decision_pipeline"] == [
            "signal",
            "validate",
            "shariah_gate",
            "risk",
            "size",
            "execute",
            "journal",
        ]

    async def test_params_snapshot_exposes_meta_and_mode(self, app: FastAPI) -> None:
        async with _kernel(app) as test_client:
            response = await test_client.get("/v1/params")
        payload = response.json()
        assert response.status_code == 200
        assert payload["meta"]["version"] == "0.7.0"
        assert payload["mode"]["paper_mode"] is True
        assert payload["fingerprint"]


class TestBootRefusal:
    async def test_legacy_false_env_refuses_the_boot(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PAPER_" + "TRADING_MODE", "false")
        app = create_app()
        with pytest.raises(CoreBootError, match="legacy_paper_trading_mode_false"):
            async with _kernel(app):
                pass  # pragma: no cover — the lifespan refuses before this

    async def test_workers_gt_one_refuses_the_boot(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("UVICORN_WORKERS", "4")
        app = create_app()
        with pytest.raises(CoreBootError, match="exactly 1 worker"):
            async with _kernel(app):
                pass  # pragma: no cover — the lifespan refuses before this

    async def test_invalid_params_refuse_the_boot(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
    ) -> None:
        import yaml

        from core.config import params as params_module

        broken = tmp_path / "params.yaml"
        raw: dict[str, Any] = yaml.safe_load(
            params_module.DEFAULT_PARAMS_PATH.read_text(encoding="utf-8")
        )
        raw["mode"]["paper_mode"] = False
        broken.write_text(yaml.safe_dump(raw), encoding="utf-8")

        original = params_module.DEFAULT_PARAMS_PATH
        monkeypatch.setattr(params_module, "DEFAULT_PARAMS_PATH", broken)
        get_params.cache_clear()
        try:
            app = create_app()
            with pytest.raises(CoreBootError, match="params invalid"):
                async with _kernel(app):
                    pass  # pragma: no cover — the lifespan refuses before this
        finally:
            monkeypatch.setattr(params_module, "DEFAULT_PARAMS_PATH", original)
            get_params.cache_clear()

    async def test_scheduler_refuses_double_start(self) -> None:
        scheduler = build_scheduler()
        start_scheduler(scheduler)
        try:
            with pytest.raises(RuntimeError, match="already running"):
                start_scheduler(scheduler)
        finally:
            shutdown_scheduler(scheduler)


class TestStructureGate:
    def test_unknown_job_is_refused(self) -> None:
        with pytest.raises(KernelBuildError, match="unknown scheduler jobs"):
            verify_kernel_structure(
                scheduler_job_ids=["scanner", "reconciler", "eod_flatten", "mystery"]
            )

    def test_missing_jobs_are_advisory_notes(self) -> None:
        notes = verify_kernel_structure(scheduler_job_ids=["scanner"])
        assert any("mandated jobs not yet registered" in note for note in notes)

    def test_secondary_scheduler_is_refused(self) -> None:
        with pytest.raises(KernelBuildError, match="secondary schedulers"):
            verify_kernel_structure(secondary_schedulers=[object()])

    def test_version_hint_never_raises(self) -> None:
        assert params_version_hint()
