"""Stock levels."""


def reorder(level: int, minimum: int) -> bool:
    return int(level) < int(minimum)
