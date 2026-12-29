"""Local scientific data. Arrays never form part of a public JSON receipt."""

from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np


class XPSError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class Spectrum:
    x: np.ndarray
    y: np.ndarray
    label: str
    energy: str
    unit: str
    meta: dict[str, Any] = field(default_factory=dict)
    id: str = ""
    shift: float = 0.0

    def __post_init__(self):
        if isinstance(self.shift, bool) or not np.isfinite(self.shift):
            raise XPSError("reference", "偏移必须是有限数")
        x, y = (np.array(a, dtype=float, copy=True) for a in (self.x, self.y))
        if (
            x.ndim != 1
            or len(x) < 2
            or y.shape != x.shape
            or not np.isfinite(x).all()
            or not np.isfinite(y).all()
            or not (np.all(np.diff(x) > 0) or np.all(np.diff(x) < 0))
        ):
            raise XPSError("invalid_spectrum", "需要等长、有限的一维信号和严格单调的能量轴")
        if self.energy not in ("BE", "KE") or self.unit not in ("counts", "cps", "a.u."):
            raise XPSError("units", "能量或强度单位不明")
        x.setflags(write=False)
        y.setflags(write=False)
        object.__setattr__(self, "x", x)
        object.__setattr__(self, "y", y)

    @property
    def axis(self):
        return self.x + self.shift

    def calibrate(self, *, offset=None, observed=None, target=None):
        """Total offset in original coordinates. A zero offset undoes calibration."""
        if offset is None and observed is not None and target is not None:
            if not self.x.min() <= observed <= self.x.max():
                raise XPSError("reference_range", "参照峰超出原谱范围")
            offset = target - observed
        elif offset is None or observed is not None or target is not None:
            raise XPSError("reference", "请指定一个总偏移或原轴参照峰与目标值")
        if (
            isinstance(offset, bool)
            or not isinstance(offset, (int, float))
            or not np.isfinite(offset)
        ):
            raise XPSError("reference", "偏移必须是有限数")
        return replace(self, shift=float(offset))
