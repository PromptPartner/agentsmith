"""Prices in whole cents."""


def with_discount(cents: int, percent: int) -> int:
    """The price after a discount, rounded down to a whole cent."""
    return int(cents) * (100 - int(percent)) // 100


def label(cents: int, currency: str) -> str:
    return f"{int(cents) / 100:.2f} {currency}"
