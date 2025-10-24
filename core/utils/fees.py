# core/utils/fees.py
from decimal import Decimal, ROUND_HALF_UP
from core.models import TransferCharge

def q2(x: Decimal) -> Decimal:
    """Quantize to 2dp using HALF_UP."""
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

def calc_total_fee(amount: Decimal, country: str, method: str) -> Decimal:
    """
    Platform charge calculator.
    Reads flat + percentage from TransferCharge in DB.
    """
    try:
        charge = TransferCharge.objects.get(country_code=country.upper(), method=method)
    except TransferCharge.DoesNotExist:
        return Decimal("0.00")

    flat = Decimal(str(charge.flat_fee or 0))
    pct  = Decimal(str(charge.percentage_fee or 0))
    pct_fee = (amount * (pct / Decimal("100"))) if pct > 0 else Decimal("0")
    total = q2(flat + pct_fee)
    return total
