from __future__ import annotations

from decimal import Decimal, ROUND_DOWN
from typing import Optional

from django.apps import apps

from core.utils.currency import convert_amount


def _get_fee_percent() -> Decimal:
    """
    Read fee % from ConversionSettings.fee_percentage if present, else 0.00.
    Uses apps.get_model to avoid import cycles / type checker issues.
    """
    try:
        ConversionSettings = apps.get_model("core", "ConversionSettings")
        cfg = ConversionSettings.objects.only("fee_percentage").first()
        if cfg and getattr(cfg, "fee_percentage", None) is not None:
            return Decimal(str(cfg.fee_percentage))
    except Exception:
        pass
    return Decimal("0.00")


def _q2(v: Decimal) -> Decimal:
    """Quantize to 2 decimal places, ROUND_DOWN for predictable debits."""
    return v.quantize(Decimal("0.01"), rounding=ROUND_DOWN)


def convert_for_wallet_action(
    from_currency: str,
    to_currency: str,
    amount: Decimal,
    usd_card_only: bool = False,
    *,
    fee_percent: Optional[Decimal] = None,
) -> tuple[Decimal, Decimal, Decimal]:
    """
    Handles currency conversion & fee calculation for wallet, card, and crypto actions.

    Args:
        from_currency (str): Currency being deducted (source).
        to_currency (str): Currency being credited (destination).
        amount (Decimal): Amount to transfer (before fee) in source currency.
        usd_card_only (bool): If True, enforces that either source or destination is USD.
        fee_percent (Decimal|None): Percentage fee to apply on the source amount.
                                   If None, pulls from ConversionSettings.fee_percentage; defaults to 0.00.

    Returns:
        tuple: (converted_amount, fee, total_deduction)
            - converted_amount (Decimal): Amount *credited* in destination currency (2dp, ROUND_DOWN)
            - fee (Decimal): Fee charged in source currency (2dp, ROUND_DOWN)
            - total_deduction (Decimal): Source deduction = amount + fee (2dp, ROUND_DOWN)

    Raises:
        ValueError: on invalid amount or when usd_card_only rule is violated.
    """
    if amount is None:
        raise ValueError("Amount is required.")
    if not isinstance(amount, Decimal):
        amount = Decimal(str(amount))

    from_currency = (from_currency or "").upper()
    to_currency = (to_currency or "").upper()
    if not from_currency or not to_currency:
        raise ValueError("Both from_currency and to_currency are required.")

    # Validate amount
    if amount <= 0:
        raise ValueError("Amount must be greater than zero.")

    # USD-only card transaction enforcement (at least one leg must be USD)
    if usd_card_only and "USD" not in {from_currency, to_currency}:
        raise ValueError("Card transactions must involve USD.")

    # Resolve fee percentage
    if fee_percent is None:
        fee_percent = _get_fee_percent()
    try:
        fee_percent = Decimal(str(fee_percent or "0"))
    except Exception:
        fee_percent = Decimal("0.00")
    if fee_percent < 0:
        fee_percent = Decimal("0.00")

    # Same-currency transfer: no FX, fee applies on source amount
    if from_currency == to_currency:
        fee = _q2(amount * fee_percent / Decimal("100"))
        converted_amount = _q2(amount)
        total_deduction = _q2(amount + fee)
        return converted_amount, fee, total_deduction

    # Cross-currency conversion
    try:
        converted_amount = convert_amount(from_currency, to_currency, amount)
    except Exception as e:
        # Normalize any provider/helper error for the calling layer
        raise ValueError(f"Conversion failed: {e}")

    fee = _q2(amount * fee_percent / Decimal("100"))  # fee charged in source currency
    converted_amount = _q2(Decimal(converted_amount))
    total_deduction = _q2(amount + fee)

    return converted_amount, fee, total_deduction
