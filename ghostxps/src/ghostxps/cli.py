"""Directory-style help is intentionally independent of NumPy and readers."""

import argparse
import json
import sys

from . import API_VERSION, __version__

TOPICS = {
    "inspect": ("列出谱区、能量轴和单位", {}, "inspect PET1407.vgp"),
    "reference": (
        "离线参考查询与反查",
        {
            "element": "元素符号，例如 Cu",
            "line": "轨道，例如 2p 或 2p3/2",
            "state": "化学态或键，如 Cu(II)",
            "material": "材料，如 PET",
            "energy": "反查必选 BE 或 KE",
            "region": "能量区间 [lo,hi] eV，含端点",
            "ev": "反查能量 eV",
            "tolerance": "与 ev 配对的允许误差 eV",
            "detail": "true 返回来源、条件、1 eV 邻近线及可用的分裂数据",
            "id": "按条目编号取完整记录。无参数列出覆盖范围。",
        },
        'reference --params \'{"element":"Cu","line":"2p","detail":true}\'',
    ),
    "survey": (
        "全谱寻峰与候选元素",
        {
            "prominence": "最小突出度，原强度单位，默认按噪声与动态范围估算",
            "distance": "最小间距 eV，默认 3",
            "smooth": "寻峰专用高斯平滑标准差 eV，默认 0.65，不等距轴用 0",
            "tolerance": "候选参考值容差 eV，默认 2，结果仅用于提示",
        },
        "survey survey.VGD --offset 4.8",
    ),
    "quantify": (
        "选 Q、确认后定量",
        {
            "lines": "列表，每项含 element、line、region、q 和适用的有效 rsf。q 为布尔值，排除项不进分母",
            "rsf_source": "有效灵敏度因子的来源和适用条件，缺失时只算面积",
            "confirm": "核对本次面积和 Q 后传回 confirmation。数据或参数变化后须重新确认",
        },
        'quantify survey.VGD --params \'{"lines":[{"element":"C","line":"1s","region":[275,290],"q":true}]}\'',
    ),
    "fit": (
        "手调预览、固定计算与独立优化",
        {
            "region": "[lo,hi] eV，指定校正后的能区，必填",
            "peaks": "研究者给出的组分列表。每项 id,shape,center,height,fwhm；混合峰还需 mix。多个文件共用初值、逐谱独立拟合",
            "mode": "preview 仅草稿，fixed 默认固定，optimize 自动优化，both 同一初值分别计算并比较",
            "shape": "gaussian, lorentzian, gl_product, gl_sum",
            "center": "峰中心 eV",
            "height": "背景之上的峰高，沿用当前强度单位",
            "fwhm": "实际半高全宽 eV，正数",
            "mix": "L/G Mix 0 到 100，0 纯高斯，100 纯洛伦兹，非面积权重",
            "group": "研究者的组分分组，全部指定后按全峰面积汇总，比例范围 0–1",
            "fixed": '锁定字段名列表，如 ["center","mix"]',
            "bounds": '参数上下界，如 {"center":[283,286]}',
            "links": '关联另一组分，如 {"center":{"to":"A","offset":1.2},"area":{"to":"A","ratio":0.5}}，省略被关联的中心和峰高',
            "max_nfev": "优化最多求值次数，默认 2000。未收敛的末轮参数仅供诊断",
            "compare": "true 表示已核对同批采集条件、峰身份与归属，按第一份计算差值",
        },
        'fit C1s.VGD --params \'{"mode":"both","region":[276,289],"peaks":[{"id":"A","shape":"gl_sum","mix":25,"center":280,"height":10000,"fwhm":1.3}]}\'',
    ),
}
BACKGROUND = {
    "background": "linear（默认）或 shirley，不自动回退",
    "window": "每端平均采样点数，默认 1",
    "tol": "Shirley 相对收敛阈值，默认 1e-8",
    "max_iter": "Shirley 迭代上限，默认 200",
}
COMMON = {
    "select": "每个文件取哪些采集，编号从 1 开始。默认全部",
    "calibration": '总偏移 {"offset":4.8} 或原轴参照 {"observed":280,"target":284.8}，eV。零偏移撤销',
    "offsets": "每个文件独立总偏移列表，与 calibration 互斥",
    "output": "显式保存衍生结果 .json，多项给已有目录；禁止覆盖",
    "plot": "显式保存预览 .png，多项给已有目录",
}
RETURNS = {
    "inspect": "标识、范围、单位、版本与采集条件",
    "survey": "候选峰、突出度和参考编号",
    "reference": "条目与来源，或覆盖范围",
    "quantify": "净面积，确认且 RSF 有效后才有 atomic_percent",
    "fit": "固定或优化状态、峰表、全峰及区间面积、残差 RMSE 与诊断；草稿无面积",
}


def fields(op):
    return {
        **TOPICS[op][1],
        **(BACKGROUND if op in ("fit", "quantify") else {}),
        **(COMMON if op != "reference" else {}),
    }


def help_data(words):
    if not words:
        return {
            "engine": __version__,
            "api": API_VERSION,
            "usage": "ghostxps help 操作 [字段] | ghostxps 操作 [文件 ...] --params JSON或-",
            "operations": {k: v[0] for k, v in TOPICS.items()},
        }
    op = words[0]
    if op not in TOPICS or len(words) > 2:
        raise ValueError("未知帮助主题")
    mapping = fields(op)
    if op == "fit":
        mapping.update(
            {
                "gaussian": "以峰高归一，G=exp(-ln(2)·t)，t=[2(E-center)/fwhm]²",
                "lorentzian": "以峰高归一，L=1/(1+t)，t=[2(E-center)/fwhm]²",
                "gl_sum": "m=mix/100，(1-m)G+mL，等峰高等半高宽加和",
                "gl_product": "m=mix/100，exp(-ln(2)·(1-m)·q·t)/(1+m·q·t)，q 确保实际半高宽为 fwhm",
            }
        )
    if len(words) == 2:
        key = words[1].removeprefix("peaks.")
        if key not in mapping:
            raise ValueError("未知字段")
        mapping = {key: mapping[key]}
    return {
        "operation": op,
        "description": TOPICS[op][0],
        "fields": mapping,
        "example": "ghostxps " + TOPICS[op][2],
        "returns": RETURNS[op],
        "errors": "退出码 0 成功，1 部分或全部计算失败，2 参数不合法。输出 JSON，逐项查看 errors",
    }


def _print(payload):
    print(json.dumps(payload, ensure_ascii=False, allow_nan=False))


def _parse(argv):
    parser = argparse.ArgumentParser(prog="ghostxps", add_help=False, allow_abbrev=False)
    parser.add_argument("operation", choices=list(TOPICS))
    parser.add_argument("files", nargs="*")
    parser.add_argument("--params", default="{}")
    parser.add_argument("--spectrum", action="append", type=int, dest="select")
    parser.add_argument("--offset", type=float)
    parser.add_argument("--plot")
    parser.add_argument("--output")
    parser.add_argument("--confirm")
    args = parser.parse_intermixed_args(argv)
    params = json.loads(sys.stdin.read() if args.params == "-" else args.params)
    if not isinstance(params, dict):
        raise TypeError("--params 需要 JSON 对象")
    flags = {
        "select": args.select,
        "plot": args.plot,
        "output": args.output,
        "confirm": args.confirm,
    }
    if args.offset is not None:
        flags["calibration"] = {"offset": args.offset}
    for k, v in flags.items():
        if v is not None:
            if k in params:
                raise ValueError(f"重复参数 {k}")
            params[k] = v
    if set(params) - set(fields(args.operation)):
        raise ValueError("未知参数，请使用 ghostxps help " + args.operation)
    return args.operation, args.files, params


def main(argv=None):
    if argv is None and sys.platform == "win32":
        # 重定向管道的本地代码页可能无法表示样品名和中文提示。
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure") and not stream.isatty():
                stream.reconfigure(encoding="utf-8")
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        if args == ["--version"]:
            print(__version__)
            return 0
        if not args or args[0] == "help" or "--help" in args or "-h" in args:
            _print(help_data([v for v in args if v not in ("help", "-h", "--help", "--json")]))
            return 0
        op, files, params = _parse(args)
        from .api import analyze

        response = analyze(op, files, **params)
        _print(response)
        return 0 if response.get("ok", True) else 1
    except (TypeError, ValueError, OSError, KeyError, OverflowError) as e:
        _print({"ok": False, "code": getattr(e, "code", "parameters"), "message": str(e)})
        return 2
    except KeyboardInterrupt:
        _print({"ok": False, "code": "cancelled"})
        return 130
