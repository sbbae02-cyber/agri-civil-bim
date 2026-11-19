from __future__ import annotations

from dataclasses import dataclass, asdict
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path
from typing import Any


def decimal_value(value: Any, name: str, *, nonnegative: bool = True) -> Decimal:
    """Parse a base-10 value without passing through binary floating point."""
    if isinstance(value, float):
        raise TypeError(f"{name}: float is not accepted; pass a string or Decimal")
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{name}: invalid decimal value {value!r}") from exc
    if not parsed.is_finite():
        raise ValueError(f"{name}: value must be finite")
    if nonnegative and parsed < 0:
        raise ValueError(f"{name}: value must be nonnegative")
    return parsed


def file_sha256(path: str | Path) -> str:
    digest = sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass(frozen=True)
class Quantity:
    value: Decimal
    unit: str
    rule: str
    inputs: dict[str, str]
    assumptions: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["value"] = format(self.value, "f")
        result["assumptions"] = list(self.assumptions)
        return result
