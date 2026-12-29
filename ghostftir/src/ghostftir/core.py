"""Local, immutable numerical coordinates. Input direction survives normalization."""
from __future__ import annotations

from dataclasses import dataclass, field
from copy import deepcopy
from typing import Any

import numpy as np


class AnalysisError(ValueError):
    """A stable local reason and a displayable message, without input values."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, eq=False)
class Spectrum:
    """One sampled spectrum, cm⁻¹. Arrays are owned in increasing x order."""

    x: np.ndarray
    y: np.ndarray
    kind: str = "absorbance"
    name: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    history: tuple[dict, ...] = ()

    def __post_init__(self):
        try:
            x, y = (np.asarray(values, dtype=np.float64) for values in (self.x, self.y))
        except (ValueError, TypeError, OverflowError) as exc:
            raise AnalysisError("invalid_data", "波数或强度无法转换为实数") from exc
        if x.ndim != 1 or y.ndim != 1 or x.size != y.size or not x.size:
            raise AnalysisError("invalid_shape", "波数、强度必须是一维、非空且长度相同")
        if not np.isfinite(x).all() or not np.isfinite(y).all():
            raise AnalysisError("nonfinite_value", "波数或强度含缺失值或非有限值")
        if not isinstance(self.kind, str) or not self.kind:
            raise AnalysisError("invalid_kind", "请指定强度类型")
        if not isinstance(self.name, str):
            raise AnalysisError("invalid_name", "光谱名必须是文字")
        delta = np.diff(x)
        reverse = x.size > 1 and np.all(delta < 0)
        if not reverse and not np.all(delta > 0):
            raise AnalysisError("invalid_axis", "波数必须严格单调，不能重复或乱序")
        meta = deepcopy(self.meta)
        meta.setdefault("original_direction", "descending" if reverse else "ascending")
        for key, values in (("x", x), ("y", y)):
            # Immutable backing so accidental writes cannot alter a stored result.
            array = np.frombuffer((values[::-1] if reverse else values).tobytes(), dtype=np.float64)
            object.__setattr__(self, key, array)
        object.__setattr__(self, "meta", meta)
        object.__setattr__(self, "history", tuple(deepcopy(self.history)))

    def derive(self, y, *, op: str, params: dict, kind: str | None = None, x=None) -> Spectrum:
        record = {"op": op, "params": params, "input_kind": self.kind,
                  "output_kind": kind or self.kind}
        return Spectrum(self.x if x is None else x, y, kind or self.kind,
                        self.name, self.meta, self.history + (record,))
