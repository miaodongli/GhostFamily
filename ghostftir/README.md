# GhostFTIR 0.2.0

支持 Linux x64、Windows x64 和 macOS Apple Silicon。在本机读取红外光谱，画原谱、做基线校正和寻峰、比较多条谱、按指定条件分峰。预览图用于看差异和检查计算。当前命令行独立运行，无需 SPS、图形桌面或云端服务。

将[预发布离线包](https://github.com/miaodongli/GhostFamily/releases/tag/ghostftir-v1.0.1-rc.1)完整解压到专用目录。Linux 或 macOS 执行 `./ghostftir --version`，原生 Windows 执行 `.\ghostftir.cmd --version`。图形界面由 SPS 承载。下面示例使用插件目录内的开发环境，普通用户可直接用包内命令处理自己的任务。

## 这版怎样看宽带

请求自动寻峰时，对新导入的原谱给出 `"peaks":{}` 并省略 `steps`，即可使用吸光度换算、宽带保护基线和多尺度寻峰。先用 `preview TASK --view baseline --sample A` 核对背景，再用 `--view peaks` 检查峰顶。两者都能用 `--range 3800 3000` 放大。用 `--table baseline_qc` 查保护区、桥接和残差风险，用 `--table candidates` 查落选原因。

这版适合预览、候选峰和初步比较。强噪声、中等宽度的吸收带和谱端峰仍需检查。独立合成保留组有三项未达预设要求。详见[合成验收记录](docs/validation02.md)。

## 直接看原谱

以下示例在已安装开发依赖的项目目录使用 Bash。Windows 原生入口见[开发说明](../docs/development/README.md)。只传入已获整份读取授权的文件。请按实际强度单位填写，`percent` 指百分比透过率，`transmittance` 指比例透过率，`absorbance` 指吸光度。

```bash
cli="$PWD/.venv-uv/bin/ghostftir"
"$cli" --version
"$cli" plot a.csv b.csv --label A --label B --kind percent --view stack -o preview.png
```

上例明确保留一张新 PNG。只在本次任务里看图时，用下面的命令。打开返回的 `local_preview` 后再结束任务。原谱不做换算、平滑、归一化或基线校正。堆叠只改变显示位置。

```bash
task=$("$cli" start | .venv-uv/bin/python -c 'import json,sys; print(json.load(sys.stdin)["task"])')
"$cli" plot a.csv b.csv --kind percent --task "$task"
"$cli" preview "$task" --view stack --range 1800 1500
"$cli" end "$task"
```

## 用合成数据跑一次完整分析

[五条合成谱](examples/five_spectra.py)在指定的新目录中创建 A 到 E 及一份可编辑的 `job.json`。示例显式保留模拟输入和一张结果表。用 A 作参照形成四条差谱，对 C、D 分别拟合三个高斯峰。结束后两张预览随任务清理。

```bash
work=$(mktemp -d)
.venv-uv/bin/python examples/five_spectra.py "$work/demo"
task=$("$cli" start | .venv-uv/bin/python -c 'import json,sys; print(json.load(sys.stdin)["task"])')
"$cli" run "$work/demo/job.json" --task "$task"
"$cli" preview "$task" --view difference --range 1800 1500
"$cli" preview "$task" --view fit --sample C
"$cli" export "$task" --version 1 --table areas --sample C --sample D -o "$work/areas.xlsx"
"$cli" end "$task"
echo "$work/areas.xlsx"
```

## 配置自己的分析

`run job.json` 按方案所在目录解析相对输入路径。`run -` 从标准输入读取 JSON，使用当前目录。相对输出路径始终基于调用目录。下面是两条已知为吸光度的谱。仅在确认采集方式、分辨率和处理条件可比后才设置 `comparable` 为真。

```json
{
  "inputs": [
    {"id": "A", "path": "a.csv", "read": {"kind": "absorbance"}},
    {"id": "B", "path": "b.csv", "read": {"kind": "absorbance"}}
  ],
  "steps": [{"op": "baseline"}],
  "peaks": {"min_spacing": 10},
  "bands": [{"region": [1690, 1740], "reference": [1580, 1630]}],
  "compare": {
    "mode": "reference", "reference": "A", "comparable": false,
    "tolerance": 5, "difference": {"k": 1.25, "region": [1500, 1800]}
  }
}
```

- **输入**可选 TXT、CSV、XLS、XLSX、JCAMP-DX、部分 SPA、OPUS、SPC 成品谱。多条谱按导入顺序编号，如 `A.1` 和 `A.2`。选表、列、行和数据块是整份获准后的选择条件。只有局部权限时，传 `"restricted":true` 给 `read` 会在打开前拒绝。详见[格式与限制](docs/formats.md)。
- **处理**按 `steps` 顺序执行，单个输入也能单独指定步骤。对新读入的原谱请求寻峰、测量、比较或拟合时，省略步骤默认先转吸光度再做[自动基线校正](docs/baselines.md)。[自动寻峰](docs/detection.md)默认检查局部噪声、物理宽度和跨尺度稳定性。已有校正谱可显式写 `"steps":[]`。`detect_stage` 选寻峰曲线，`measure_stage` 选积分、差谱和拟合曲线。0 是本轮输入，第 1 步从 1 开始。详见[算法与旧版回归](docs/algorithms.md)。
- **波段**中 `region` 规定目标范围，`reference` 指同一条谱的参照带。分别测量峰高、区间面积、峰高比和面积比。自动寻峰的数量与拟合组分数独立。分峰条件见[单谱和批量独立拟合](docs/fitting.md)。
- **样品关系**支持固定参照 `reference`、按输入相邻顺序 `sequential`、两两 `all` 和自定义 `custom`。自定义使用 `"pairs":[["C","A"],["D","B"]]`，每对依次写目标、参照。中间样品缺失不会另找替代参照。`tolerance` 是峰匹配的波数容差，单位 cm⁻¹。强度可比性未确认时保留提示，不能据此判断增强或减弱。
- **差谱**写 `"difference":{}` 计算目标减参照，`k` 只乘参照。网格不同需要在 `difference` 下明确选择 `"interpolate":true`，只在共同覆盖范围内向目标网格线性插值。不会自动平移谱峰或外推。
- **复用**可在同一任务的后续方案中用 `{"id":"B","from":{"version":1,"sample":"B","stage":2},"steps":[]}` 替代一项文件输入。不指定 `stage` 时引用原版本的测量曲线。`raw` 仍能取到最初导入的原谱。只传要重算或参与本轮比较的样品。

## 预览、保存和结束

| 用途 | 选项 |
| --- | --- |
| `preview TASK --view` | `raw` 原谱、`spectrum` 当前曲线、`stack` 堆叠、`baseline` 校正对照、`candidates` 全部候选及筛选状态、`peaks` 入选峰、`difference` 差谱、`fit` 分峰及残差 |
| `export TASK --view … -o 图.png` | 用 `--range` 放大，`--max-labels` 限制标注，`--sample` 可重复。基线和拟合图各选一条有结果的谱 |
| `export TASK --table … -o 表.xlsx` | 同样支持 CSV。每次指定一张表。`raw`、`curves`、`baseline`、`baseline_qc`、`difference`、`peaks`、`candidates`、`measurement_peaks`、`bands`、`comparisons`、`fit`、`areas`、`components`、`template`、`qc` |
| `status TASK --version 1` | 查指定版本的状态、错误和提示码。预览与导出也可选版本，缺省使用最新版本 |

`--step` 可选 `spectrum`、`stack` 和 `curves` 使用的本轮处理步骤。差谱和配对表筛选样品时要同时选中目标与参照。保存要求区别于原件的全新文件名，父目录须存在。Unix 用同目录硬链接发布新文件，Windows 用拒绝覆盖的重命名。预览范围不改变表格导出的数据范围。

不传任务编号的 `run` 只在本次进程中计算，可同时指定输出。`start` 开启跨命令的本地临时任务。**调用方负责在分析结束时执行 `end TASK`，中途放弃时执行 `cancel TASK`**。计算被强杀后，下次启动检查失效标记和锁。等待下一轮操作的空闲任务会一直等待显式结束，关闭终端不会通知它。不要向云端或模型转发本机任务编号、预览、表格或测量值。

退出码 0 表示命令成功，仍需检查 `warnings`。3 表示部分失败，可导出 `qc` 核对。2 表示参数、输入或文件操作失败，130 表示被中断，1 表示未分类内部错误。

## 开发与验收

见[独立构建说明](../docs/development/README.md)和[插件入口](sps-plugin/README.md)。[验证报告](../docs/validation/2026-12-29-p0-p6.md)列出了测试条件和当前限制。
