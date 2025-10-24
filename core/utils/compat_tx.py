# core/utils/compat_tx.py
from typing import Any, Dict, Iterable, Optional
from django.db.models import QuerySet, Sum


def has_field(ModelOrObj: Any, name: str) -> bool:
    try:
        Model = ModelOrObj if isinstance(ModelOrObj, type) else ModelOrObj.__class__
        return any(f.name == name for f in Model._meta.get_fields())
    except Exception:
        return False


def ticker_field(ModelOrObj: Any) -> str:
    return "ticker" if has_field(ModelOrObj, "ticker") else "coin"


def created_field(ModelOrObj: Any) -> Optional[str]:
    for c in ("created_at", "created", "timestamp"):
        if has_field(ModelOrObj, c):
            return c
    return None


def set_tx_type(obj: Any, value: str) -> None:
    if has_field(obj, "tx_type"):
        setattr(obj, "tx_type", value)
    elif has_field(obj, "type"):
        setattr(obj, "type", value)


def filter_tx_type(qs: QuerySet, value: str) -> QuerySet:
    Model = qs.model
    if has_field(Model, "tx_type"):
        return qs.filter(tx_type__iexact=value)
    if has_field(Model, "type"):
        return qs.filter(type__iexact=value)
    return qs


def set_ticker(obj: Any, value: str) -> None:
    if has_field(obj, "ticker"):
        setattr(obj, "ticker", value)
    elif has_field(obj, "coin"):
        setattr(obj, "coin", value)


def link_userish(kwargs: Dict[str, Any], wallet: Any) -> None:
    """Populate tx kwargs for relations that may or may not exist."""
    if has_field(wallet, "user"):
        # prefer direct user mapping if the tx model exposes a 'user' FK
        kwargs["user"] = wallet.user
    # preferred direct fields on the tx model:
    Tx = kwargs.get("_tx_model")
    if Tx:
        if has_field(Tx, "wallet"):
            kwargs["wallet"] = wallet
        if has_field(Tx, "sender"):
            kwargs["sender"] = wallet.user


def review_defaults(kwargs: Dict[str, Any], note: str = "") -> None:
    Tx = kwargs.get("_tx_model")
    if Tx:
        if has_field(Tx, "review_status"):
            kwargs["review_status"] = "approved"
        if has_field(Tx, "review_note") and note:
            kwargs["review_note"] = note


def order_by_created(qs: QuerySet) -> QuerySet:
    field = created_field(qs.model)
    return qs.order_by(f"-{field}" if field else "-pk")


def values_by_ticker_network(qs: QuerySet, amount_field: str = "amount") -> Iterable[Dict[str, Any]]:
    tfield = ticker_field(qs.model)
    return qs.values(tfield, "network").annotate(total=Sum(amount_field))
