"""读取器共享的来源记录及单位检查。"""

from dataclasses import dataclass
import re
import unicodedata

from ghostftir.core import AnalysisError, Spectrum

MAX_POINTS = 1_000_000


@dataclass(frozen=True)
class Source:
    stem: str
    format: str
    digest: str
    location: str

    def spectrum(self, x, y, kind, *, name=None, **origin):
        if len(x) > MAX_POINTS:
            raise AnalysisError("input_limit", "单谱采样点超出上限。")
        meta = {"source_sha256": self.digest, "source_id": self.location,
                "format": self.format, "axis_unit": "cm^-1", **origin}
        return Spectrum(x, y, kind=kind, name=name or self.stem, meta=meta)


def resolve_kind(declared, requested):
    """不把单独的 T 或 transmittance 猜成百分数或比例。"""
    explicit = requested if requested != "unknown" else None
    if declared == "T":
        if explicit == "absorbance":
            raise AnalysisError("unit_conflict", "透过率标记与指定强度类型冲突。")
        declared = None
    if declared and explicit and declared != explicit:
        raise AnalysisError("unit_conflict", "文件标记与指定强度类型冲突，请核对单位。")
    kind = declared or explicit
    if not kind:
        raise AnalysisError("intensity_kind_required", "请指定吸光度、百分比透过率或比例透过率。")
    return kind


def normalized(text):
    s = unicodedata.normalize("NFKC", str(text)).strip().casefold().replace("−", "-")
    return re.sub(r"[\s_()\[\]^]+", "", s)


def intensity_label(text):
    s = normalized(text)
    if s in {"absorbance", "abs", "吸光度", "吸光度a", "absorbanceau", "absorbancea.u."}:
        return "absorbance"
    if s in {"%t", "t%", "%transmittance", "transmittance%", "透过率%", "%透过率",
             "%透射率", "透射率%", "透射比%", "透过率%t", "transmittance%t", "%transmission",
             "transmittancepercent", "percenttransmittance", "percent", "transmission%"}:
        return "percent"
    if s in {"transmittancefraction", "fractiontransmittance", "透过率比例", "t0-1"}:
        return "transmittance"
    if s in {"transmittance", "transmission", "t", "透过率", "透射率", "透射比"}:
        return "T"
    return None


def check_axis(label):
    s = normalized(label)
    if s not in {"1/cm", "cm-1", "cm**-1", "/cm", "wavenumber", "wavenumbers", "波数", "wn"}:
        raise AnalysisError("unsupported_axis", "需要以 cm⁻¹ 为单位的波数轴。")
