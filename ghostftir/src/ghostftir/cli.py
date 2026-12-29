"""Local CLI adapter. No RPC or SPS protocol dependencies."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import secrets
import signal
import sys
import warnings

from . import __version__, tasks, AnalysisError
from .application import run_job
from .export import export, TABLES
from .preview import VIEWS, render


def _options(cmd, *, preview=False):
    if not preview:
        cmd.add_argument("-o", "--output", help="指定保留的新文件 .png / .csv / .xlsx")
        cmd.add_argument("--table", choices=TABLES, help="数值导出内容")
    cmd.add_argument("--view", choices=VIEWS, help="预览图类型")
    cmd.add_argument("--sample", action="append", help="只显示或导出此样品，可重复")
    cmd.add_argument("--range", dest="region", nargs=2, type=float, help="仅缩放显示区间")
    cmd.add_argument("--step", type=int, help="原谱为 0，处理步骤从 1 开始")
    cmd.add_argument("--max-labels", type=int, default=8)


def parser():
    cli = argparse.ArgumentParser(prog="ghostftir", description="本机红外光谱处理与分析预览")
    cli.add_argument("--version", action="version", version=__version__)
    subs = cli.add_subparsers(dest="command", required=True)
    subs.add_parser("start", help="新建一项临时分析，返回任务编号")
    for name, desc in (("end", "结束并清理本次临时结果"), ("cancel", "取消并清理本次临时结果")):
        p = subs.add_parser(name, help=desc)
        p.add_argument("task")
    p = subs.add_parser("plot", help="直接画原谱，输入文件默认整份获准读取")
    p.add_argument("paths", nargs="+")
    p.add_argument("--label", action="append", help="按文件顺序指定样品编号，可重复")
    p.add_argument("--kind", choices=["absorbance", "percent", "transmittance"])
    p.add_argument("--task", help="加入已有分析任务")
    _options(p)
    p = subs.add_parser("run", help="执行本地 JSON 方案，用 - 从标准输入读取")
    p.add_argument("job")
    p.add_argument("--task")
    _options(p)
    for name, desc in (("preview", "查看已有版本的临时图"), ("export", "保存指定图或表"),
                       ("status", "仅查看本地任务状态和质量码")):
        p = subs.add_parser(name, help=desc)
        p.add_argument("task")
        p.add_argument("--version", type=int)
        if name != "status":
            _options(p, preview=name == "preview")
    return cli


def _request(args):
    if args.command == "plot":
        labels = args.label or [f"S{i+1}" for i in range(len(args.paths))]
        if len(labels) != len(args.paths):
            raise AnalysisError("invalid_labels", "请为每个输入文件指定一个编号")
        return {"inputs": [{"id": label, "path": name, "read": {"kind": args.kind}}
                           for label, name in zip(labels, args.paths)], "steps": []}, Path.cwd()
    if args.job == "-":
        return json.load(sys.stdin), Path.cwd()
    path = Path(args.job)
    return json.loads(path.read_text(encoding="utf-8-sig")), path.resolve().parent


def _summary(out):
    # Local caller gets status, never raw signal, filenames, or scientific rows.
    codes = {item["code"] for item in out["errors"]}
    alerts = {code for row in out["samples"].values() for code in row["warnings"]}
    if any(m["status"] == "ambiguous" for m in out["comparisons"]):
        alerts.add("ambiguous_matches")
    if any(m["conditions"] == "unconfirmed" for m in out["comparisons"]):
        alerts.add("comparability_unconfirmed")
    alerts.update(d.meta["warning"] for d in out["differences"] if "warning" in d.meta)
    if any(d.meta.get("comparability") == "unconfirmed" for d in out["differences"]):
        alerts.add("comparability_unconfirmed")
    return {"status": "partial" if codes else "ok", "version": out.get("version", 1),
            "errors": sorted(codes), "warnings": sorted(alerts)}


def invoke(args):
    command = args.command
    if command == "start":
        return {"status": "started", "task": tasks.start()}
    if command == "cancel":
        tasks.cancel(args.task)
        return {"status": "cancelled"}
    with tasks.open_task(args.task, watch=command != "end") if args.task else nullcontext() as task:
        if command == "end":
            task.close()
            return {"status": "ended"}
        if command in ("plot", "run"):
            job, base = _request(args)
            out = run_job(job, base=base, prior=task.read if task else None)
            if task:
                task.save(out)
        else:
            out = task.read(args.version)
        reply = _summary(out)
        if command == "status":
            return reply
        view = args.view or ("raw" if command == "plot" else "spectrum")
        options = dict(view=view, samples=args.sample, region=args.region,
                       step=args.step, max_labels=args.max_labels)
        if command == "preview" or (command == "plot" and task and not args.output):
            dest = task.path / f"preview-{secrets.token_hex(12)}.png"
            render(out, dest, **options)
            reply["local_preview"] = str(dest)
        elif args.output:
            if args.table and (args.view or args.region):
                raise AnalysisError("display_only", "显示范围仅对图有效，表格导出请指定计算区间")
            export(out, args.output, table=args.table, **options)
            reply["saved"] = True
        elif command in ("export", "plot") or args.table or args.view or args.region or args.sample:
            raise AnalysisError("missing_output", "请指定输出文件或在任务内使用 preview")
        return reply


def _interrupt(*_):
    raise KeyboardInterrupt


def main():
    if sys.platform == "win32":
        # 重定向管道的本地代码页可能无法表示样品名和中文提示。
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure") and not stream.isatty():
                stream.reconfigure(encoding="utf-8")
    args = parser().parse_args()
    signal.signal(signal.SIGTERM, _interrupt)
    try:
        with warnings.catch_warnings(record=True) as caught:
            reply = invoke(args)
        if caught:
            reply.setdefault("warnings", []).extend(sorted({w.category.__name__ for w in caught}))
        print(json.dumps(reply, ensure_ascii=False))
        return 3 if reply["status"] == "partial" else 0
    except KeyboardInterrupt:
        print('{"status":"cancelled"}', file=sys.stderr)
        return 130
    except (AnalysisError, OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
        if isinstance(exc, AnalysisError):
            code, message = exc.code, exc.message
        elif isinstance(exc, OSError):
            code, message = "io_error", "本地文件无法读写，请检查文件位置或权限"
        else:
            code, message = "invalid_request", "请核对本地参数结构、类型和必填项"
        print(json.dumps({"status": "failed", "code": code, "message": message},
                         ensure_ascii=False), file=sys.stderr)
        return 2
    except Exception:
        # The local library retains the traceback for developers. Never echo input
        # lines, absolute file paths or native reader exceptions through the CLI.
        print('{"status":"failed","code":"internal_error"}', file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
