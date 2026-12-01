"""AI-assisted Shariah classification pipeline.

Orchestrates the three-layer pipeline:
1. Static haram sector lists (O(1) dictionary lookup)
2. AAOIFI financial ratio screening via yfinance
3. GEMMA 4 (31b) AI fallback classification

Persists all results to Supabase and manages cache lifecycle (30-day validity).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from agents.shariah_compliance.criteria import check_halal_list, check_haram_sector
from agents.shariah_compliance.financial_filters import (
    check_financial_ratios,
    fetch_financial_data,
)
from agents.shariah_compliance.main import ClassificationResult, FinancialRatios
from shared import ai_cache, ai_client, logger, supabase_client
from shared.asset_types import resolve_asset_type


class ClassificationPipeline:
    """Orchestrates asset classification through multiple screening layers."""

    def __init__(self) -> None:
        self.ai_client = ai_client.GeminiClient()
        self.supabase = supabase_client.get_supabase_client()

    def classify_asset(
        self, symbol: str, asset_type: str | None = None
    ) -> ClassificationResult:
        """Run the full classification pipeline for an asset."""
        symbol = symbol.upper()
        effective_asset_type = resolve_asset_type(symbol, asset_type)
        logger.log(
            "INFO",
            "shariah_compliance",
            f"Starting classification for {symbol} ({effective_asset_type})",
        )

        cached_result = self._get_valid_classification(symbol)
        if cached_result:
            logger.log(
                "INFO",
                "shariah_compliance",
                f"Loaded valid cached classification for {symbol}",
            )
            return cached_result

        result: ClassificationResult | None = None

        if effective_asset_type == "crypto":
            # NOTE: Crypto fast-path classification.
            # Changed from confidence=95.0 to 70.0 per CODE_REVIEW_FINDINGS
            # 2026-08-17 §12.7: the old code auto-classified ALL crypto as
            # halal with 95% confidence without checking for gambling tokens,
            # interest-bearing staking (riba), or haram-tied projects.
            # The 'unless tied to haram activities' exception was never
            # implemented. Lower confidence signals uncertainty; operators
            # should manually classify high-risk tokens via the manual
            # classification endpoint.
            result = ClassificationResult(
                symbol=symbol,
                status="halal",
                confidence=Decimal("70.0"),
                classification_method="default",
                reason=(
                    "Crypto fast-path: low-confidence default halal. "
                    "Cannot automatically verify absence of haram activities "
                    "(gambling tokens, interest-bearing staking/riba, etc). "
                    "Operator should manually classify high-risk tokens."
                ),
                shariah_source="System Default",
            )
        else:
            import yfinance as yf

            ticker = yf.Ticker(symbol)
            info: dict[str, str] = {}
            try:
                info = ticker.info or {}
            except Exception as exc:
                logger.log(
                    "WARNING",
                    "shariah_compliance",
                    f"Could not fetch info for {symbol}: {exc}",
                )

            sector = info.get("sector")
            industry = info.get("industry")
            description = info.get("longBusinessSummary", "")
            name = info.get("longName", symbol)

            # Precedence (NS12): Curated KNOWN_HALAL_STOCKS bypass generic static sector/industry rejection
            # (e.g. Al Rajhi Bank 1120 which is in Banks—Regional / Financial Services),
            # but are still subject to AAOIFI financial ratio screening.
            is_known_halal, halal_reason = check_halal_list(symbol)

            if is_known_halal:
                financial_data = fetch_financial_data(symbol)
                if financial_data is None:
                    result = ClassificationResult(
                        symbol=symbol,
                        status="halal",
                        confidence=Decimal("75.0"),
                        classification_method="known_halal_bypass",
                        reason=(
                            f"Financial data unavailable but asset is on known-halal list: "
                            f"{halal_reason}. Approved with moderate confidence."
                        ),
                        shariah_source="Known Halal List (data bypass)",
                    )
                else:
                    filter_result = check_financial_ratios(
                        financial_data, effective_asset_type
                    )
                    financial_ratios = None
                    if filter_result.debt_to_equity is not None:
                        financial_ratios = FinancialRatios(
                            debt_to_equity=filter_result.debt_to_equity,
                            interest_income_pct=filter_result.interest_income_pct,
                            cash_receivables_pct=filter_result.cash_receivables_pct,
                        )

                    if filter_result.is_haram:
                        result = ClassificationResult(
                            symbol=symbol,
                            status="haram",
                            confidence=Decimal("98.0"),
                            classification_method="financial_filter",
                            reason=filter_result.reason
                            or "Failed financial ratio screening",
                            shariah_source="AAOIFI Standard 21",
                            financial_ratios=financial_ratios,
                        )
                    else:
                        result = self._run_ai_classification(
                            symbol=symbol,
                            name=name,
                            sector=sector,
                            industry=industry,
                            description=description,
                            financial_ratios=financial_ratios,
                            known_halal_hint=halal_reason,
                        )
            else:
                is_haram_sector, sector_reason = check_haram_sector(sector, industry)
                if is_haram_sector:
                    result = ClassificationResult(
                        symbol=symbol,
                        status="haram",
                        confidence=Decimal("99.0"),
                        classification_method="static_list",
                        reason=f"Asset operates in a restricted sector: {sector_reason}",
                        shariah_source="Static Restriction List",
                    )
                else:
                    financial_data = fetch_financial_data(symbol)
                    if financial_data is None:
                        result = ClassificationResult(
                            symbol=symbol,
                            status="unclassified",
                            confidence=Decimal("0.0"),
                            classification_method="data_unavailable",
                            reason=(
                                "Financial data unavailable - cannot verify compliance. "
                                "Asset blocked until manually reviewed."
                            ),
                        )
                    else:
                        filter_result = check_financial_ratios(
                            financial_data, effective_asset_type
                        )
                        financial_ratios = None
                        if filter_result.debt_to_equity is not None:
                            financial_ratios = FinancialRatios(
                                debt_to_equity=filter_result.debt_to_equity,
                                interest_income_pct=filter_result.interest_income_pct,
                                cash_receivables_pct=filter_result.cash_receivables_pct,
                            )

                        if filter_result.is_haram:
                            result = ClassificationResult(
                                symbol=symbol,
                                status="haram",
                                confidence=Decimal("98.0"),
                                classification_method="financial_filter",
                                reason=filter_result.reason
                                or "Failed financial ratio screening",
                                shariah_source="AAOIFI Standard 21",
                                financial_ratios=financial_ratios,
                            )
                        else:
                            result = self._run_ai_classification(
                                symbol=symbol,
                                name=name,
                                sector=sector,
                                industry=industry,
                                description=description,
                                financial_ratios=financial_ratios,
                                known_halal_hint=None,
                            )

        if not result:
            result = ClassificationResult(
                symbol=symbol,
                status="unclassified",
                confidence=Decimal("0.0"),
                classification_method="default",
                reason="Classification pipeline failed to reach a conclusion.",
            )

        if result.status == "unclassified":
            result.reason = f"[BLOCKED] {result.reason}"

        # Only persist halal/haram to long-term cache; unclassified should retry next scan
        if result.status != "unclassified":
            self._persist_classification(result, asset_type=effective_asset_type)
        result.classified_at = datetime.now(tz=UTC).isoformat()
        result.valid_until = (datetime.now(tz=UTC) + timedelta(days=30)).isoformat()

        logger.log(
            "INFO",
            "shariah_compliance",
            f"Classification complete for {symbol}. Status: {result.status}",
        )
        return result

    def _get_valid_classification(self, symbol: str) -> ClassificationResult | None:
        """Check the database for a valid classification (< 30 days old)."""
        try:
            thirty_days_ago = (datetime.now(tz=UTC) - timedelta(days=30)).isoformat()
            res = (
                self.supabase.table("shariah_classifications")
                .select("*")
                .eq("symbol", symbol)
                .gt("created_at", thirty_days_ago)
                .order("created_at", desc=True)
                .limit(1)
                .execute()
            )

            if res.data and len(res.data) > 0:
                record = res.data[0]

                ratios_data = record.get("financial_ratios")
                ratios = None
                if ratios_data and isinstance(ratios_data, dict):
                    ratios = FinancialRatios(
                        debt_to_equity=Decimal(
                            str(ratios_data.get("debt_to_equity", 0))
                        ),
                        interest_income_pct=Decimal(
                            str(ratios_data.get("interest_income_pct", 0))
                        ),
                        cash_receivables_pct=Decimal(
                            str(ratios_data.get("cash_receivables_pct", 0))
                        ),
                    )

                created_at_dt = datetime.fromisoformat(
                    record["created_at"].replace("Z", "+00:00")
                )
                valid_until_dt = created_at_dt + timedelta(days=30)

                return ClassificationResult(
                    symbol=record["symbol"],
                    status=record["status"],
                    confidence=Decimal(str(record["confidence"])),
                    classification_method=record["classification_method"],
                    reason=record["reason"],
                    shariah_source=record.get("shariah_source"),
                    financial_ratios=ratios,
                    is_cached=True,
                    classified_at=record["created_at"],
                    valid_until=valid_until_dt.isoformat(),
                )
        except Exception as exc:
            logger.log(
                "WARNING",
                "shariah_compliance",
                f"Failed to fetch cached classification for {symbol}: {exc}",
            )

        return None

    def _run_ai_classification(
        self,
        symbol: str,
        name: str,
        sector: str | None,
        industry: str | None,
        description: str,
        financial_ratios: FinancialRatios | None,
        known_halal_hint: str | None = None,
    ) -> ClassificationResult:
        """Use Gemini to classify ambiguous assets, checking cache first."""
        cache_key = f"shariah:{symbol}"

        cached_ai_resp = ai_cache.get_cached_response(cache_key)
        if cached_ai_resp:
            logger.log("INFO", "shariah_compliance", f"AI cache hit for {symbol}")
            parsed = cached_ai_resp
        else:
            prompt = f"""You are a Shariah compliance expert. Analyze the following company for Islamic finance compliance.

Company: {name} ({symbol})
Sector: {sector or "Unknown"}
Industry: {industry or "Unknown"}
Description: {description or "Unknown"}
Known halal list note: {known_halal_hint or "None"}

Evaluate whether this company's primary business activities are permissible (halal) under Islamic finance principles. Consider:
1. Whether the core business involves any prohibited activities (alcohol, gambling, tobacco, conventional interest-based finance, weapons, pork, adult entertainment).
2. Whether the company derives significant revenue from prohibited activities.

Respond EXACTLY in the following JSON format:
{{
  "status": "halal" | "haram" | "unclassified",
  "confidence": <0-100>,
  "reason": "<detailed explanation>",
  "concerns": ["<list of specific concerns if any>"]
}}
"""
            logger.log(
                "INFO", "shariah_compliance", f"Calling AI for {symbol} classification"
            )
            try:
                response_text = self.ai_client.generate_content(prompt)

                if response_text.startswith("```json"):
                    response_text = response_text[7:]
                if response_text.endswith("```"):
                    response_text = response_text[:-3]

                parsed = json.loads(response_text)
                ai_cache.cache_response(cache_key, parsed, ttl_hours=1)
            except Exception as exc:
                logger.log(
                    "ERROR",
                    "shariah_compliance",
                    f"AI classification failed for {symbol}: {exc}",
                )
                return ClassificationResult(
                    symbol=symbol,
                    status="unclassified",
                    confidence=Decimal("0.0"),
                    classification_method="ai_classified",
                    reason=f"AI evaluation failed: {exc!s}",
                    financial_ratios=financial_ratios,
                )

        status = str(parsed.get("status", "unclassified")).lower()
        if status not in ("halal", "haram", "unclassified"):
            status = "unclassified"

        reason = parsed.get("reason", "No reason provided.")
        concerns = parsed.get("concerns", [])
        if concerns:
            reason += " Concerns: " + "; ".join(concerns)

        # Parse AI confidence safely (NS13) — defend against out-of-range or malformed values
        raw_conf = parsed.get("confidence", 0.0)
        try:
            conf_str = str(raw_conf).replace("%", "").strip()
            ai_confidence = Decimal(conf_str)
            if (
                ai_confidence < Decimal("0")
                or ai_confidence > Decimal("100")
                or not ai_confidence.is_finite()
            ):
                logger.log(
                    "ERROR",
                    "shariah_compliance",
                    f"Invalid AI confidence '{raw_conf}' for {symbol}: out of range [0, 100]. Falling back to unclassified.",
                )
                return ClassificationResult(
                    symbol=symbol,
                    status="unclassified",
                    confidence=Decimal("0.0"),
                    classification_method="ai_classified",
                    reason=f"AI evaluation returned out-of-bounds confidence ({raw_conf}). Blocked for safety.",
                    shariah_source="AI Evaluation",
                    financial_ratios=financial_ratios,
                )
        except Exception as exc:
            logger.log(
                "ERROR",
                "shariah_compliance",
                f"Failed to parse AI confidence '{raw_conf}' for {symbol}: {exc}. Falling back to unclassified.",
            )
            return ClassificationResult(
                symbol=symbol,
                status="unclassified",
                confidence=Decimal("0.0"),
                classification_method="ai_classified",
                reason=f"AI evaluation returned malformed confidence ({raw_conf}). Blocked for safety.",
                shariah_source="AI Evaluation",
                financial_ratios=financial_ratios,
            )

        return ClassificationResult(
            symbol=symbol,
            status=status,  # type: ignore[arg-type]
            confidence=ai_confidence,
            classification_method="ai_classified",
            reason=reason,
            shariah_source="AI Evaluation",
            financial_ratios=financial_ratios,
        )

    def _persist_classification(
        self, result: ClassificationResult, asset_type: str | None = None
    ) -> None:
        """Save classification to shariah_classifications and update asset."""
        try:
            resolved_asset_type = resolve_asset_type(result.symbol, asset_type)
            if resolved_asset_type not in ("crypto", "gulf_stock"):
                resolved_asset_type = "us_stock"

            try:
                asset = (
                    self.supabase.table("assets")
                    .select("id")
                    .eq("symbol", result.symbol)
                    .execute()
                )
                if not asset.data:
                    asset_row = {
                        "symbol": result.symbol,
                        "name": result.symbol,
                        "asset_type": resolved_asset_type,
                        "is_active": True,
                        "shariah_status": result.status,
                        "shariah_last_checked": datetime.now(tz=UTC).isoformat(),
                    }
                    asset_id = (
                        self.supabase.table("assets")
                        .insert(asset_row)
                        .execute()
                        .data[0]["id"]
                    )
                else:
                    asset_id = asset.data[0]["id"]
                    update_row = {
                        "shariah_status": result.status,
                        "shariah_last_checked": datetime.now(tz=UTC).isoformat(),
                    }
                    self.supabase.table("assets").update(update_row).eq(
                        "id", asset_id
                    ).execute()
            except Exception as exc:
                logger.log(
                    "WARNING",
                    "shariah_compliance",
                    f"Failed to sync asset {result.symbol}: {exc}",
                )
                # Cannot insert shariah_classifications with a random UUID
                # that doesn't exist in assets (FK violation).  Skip persisting
                # the classification — the result is still returned to the caller.
                return

            ratios_json = None
            if result.financial_ratios:
                ratios_json = {
                    "debt_to_equity": (
                        float(result.financial_ratios.debt_to_equity)
                        if result.financial_ratios.debt_to_equity is not None
                        else None
                    ),
                    "interest_income_pct": (
                        float(result.financial_ratios.interest_income_pct)
                        if result.financial_ratios.interest_income_pct is not None
                        else None
                    ),
                    "cash_receivables_pct": (
                        float(result.financial_ratios.cash_receivables_pct)
                        if result.financial_ratios.cash_receivables_pct is not None
                        else None
                    ),
                }

            row = {
                "asset_id": asset_id,
                "symbol": result.symbol,
                "status": result.status,
                "classification_method": result.classification_method,
                "confidence": float(result.confidence),
                "reason": result.reason,
                "shariah_source": result.shariah_source,
                "financial_ratios": ratios_json,
                "classified_by": "system",
            }
            self.supabase.table("shariah_classifications").insert(row).execute()
        except Exception as exc:
            logger.log(
                "ERROR",
                "shariah_compliance",
                f"Failed to persist classification for {result.symbol}: {exc}",
            )
