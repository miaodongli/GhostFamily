# GhostXPS 0.1.0

支持 Linux x64、Windows x64 和 macOS Apple Silicon 的本地 XPS 科学计算工具。独立命令行和 Python 接口 v1 无需 SPS、图形桌面、网络或 Avantage。先检查样品、能量轴和单位，再决定参照、背景、组分及约束。数值收敛无法确认化学态。

## 图形界面与 SPS

将[预发布离线包](https://github.com/miaodongli/GhostFamily/releases/tag/ghostxps-v0.1.0-rc.1)完整解压到专用目录。Linux 或 macOS 执行 `./ghostxps-gui`，原生 Windows 执行 `.\ghostxps-gui.cmd`。在本机浏览器打开终端显示的临时回环网址。保存工程后在终端按 Ctrl+C 退出。独立 GUI 和 SPS 共用科学引擎，见[插件入口](sps-plugin/README.md)。BAM 结合能验收仍未通过，不能推定与厂商软件的定量或拟合等效。

## 从一个文件开始

在项目根目录用 `.venv-uv/bin/ghostxps`。使用独立包时，在解压目录内将示例命令开头替换为 `./ghostxps`，原生 Windows 用 `.\ghostxps.cmd`。开发环境的准备方法见[开发说明](../docs/development/README.md)。安装 wheel 的用户可用 `ghostxps`。

```sh
.venv-uv/bin/ghostxps help
.venv-uv/bin/ghostxps help fit
.venv-uv/bin/ghostxps help fit mix
.venv-uv/bin/ghostxps reference --params '{"element":"Cu","line":"2p","detail":true}'
.venv-uv/bin/ghostxps reference --params '{"energy":"BE","ev":932.6,"tolerance":1}'
```

以下为 Avantage 教学样品示例。执行命令前在 Ubuntu 设置本次会话的样品目录。

```sh
pet="$AUTHORIZED_SAMPLE_DIR/PET1407.DATA"
.venv-uv/bin/ghostxps inspect "$pet/../PET1407.vgp"
.venv-uv/bin/ghostxps inspect "$pet/C1s.VGD"
.venv-uv/bin/ghostxps survey "$pet/survey.VGD" --offset 4.8 --plot survey.png
```

这里把这份教学谱原轴的 280.0 eV 指向 284.8 eV，用于演示人工确认校正。其他样品要独立选择参照。省略偏移保留原轴，给 0 撤销偏移。也可传 `--params '{"calibration":{"observed":280,"target":284.8}}'`。多文件各自指定 `offsets` 数组。总偏移相对于原轴，单位 eV。

## 研究者指定分峰

以下三峰示例使用 PET1407 采集的未平移结合能和 counts。不要直接套到其他谱。用标准输入传本次参数，程序不会保存模板。

```sh
.venv-uv/bin/ghostxps fit "$pet/C1s.VGD" --params - <<'JSON'
{
  "region":[276,289], "mode":"both", "background":"shirley", "window":5,
  "peaks":[
    {"id":"A","center":280,"height":14500,"fwhm":1.2,"shape":"gl_sum","mix":25,"fixed":["mix"],"bounds":{"center":[279.45,280.55],"fwhm":[0.72,1.92]}},
    {"id":"B","center":281.6,"height":4200,"fwhm":1.2,"shape":"gl_sum","mix":25,"fixed":["mix"],"bounds":{"center":[281.05,282.15],"fwhm":[0.72,1.92]}},
    {"id":"C","center":284.1,"height":4000,"fwhm":1.2,"shape":"gl_sum","mix":25,"fixed":["mix"],"bounds":{"center":[283.55,284.65],"fwhm":[0.72,1.92]}}
  ]
}
JSON
```

- 先看草稿用 `preview`，直接按参数算用 `fixed`，自动优化用 `optimize`。上面的 `both` 会以同样初值分别计算，差值为优化减固定。详见 [峰型、背景与联动](docs/fitting.md)。
- 输入可接多个文件。VGP 或 VAMAS 用 `--spectrum 1` 选择第一个可读采集，重复参数选多个，序号以 inspect 为准。每份谱单独计算。选择适用的其他同类谱后可共用本次初值。每份谱按自身能量轴和强度单位解释参数，批量前请先核对单位。跨样品比较时拒绝不兼容的单位。
- 设 `compare:true` 表示已核对样品、采集条件及峰对应，分别与首个有效结果比较。查看每组的归属与诊断。固定版可在优化失败时独立保留。不可比、未收敛和单项错误在 `errors` 中列出。部分失败也返回非零。
- 需要留存时加 `--output result.json` 或 `--plot preview.png`。多份结果指定已有目录。程序不覆盖已有文件。JSON 是带单位、方法、参数、来源指纹和诊断的数值结果，图供分析复查。终端不输出原始点列。命令结束后不保留工程。
- 图中线性或 Shirley 为所选区间背景。组分绘图包含背景，数值面积为净面积。组分占比按全峰面积归一。它与全谱原子百分比是两种量。

## 全谱定量

先 `survey`，再人工检查遗漏与干扰。候选只是能量匹配，不会直接参与定量。按选定的能量轴给定积分范围。下面的操作没有提供适用灵敏度因子，只输出净面积。

```sh
.venv-uv/bin/ghostxps quantify "$pet/survey.VGD" --offset 4.8 --params '{"window":2,"lines":[{"q":true,"element":"C","line":"1s","region":[278,294]},{"q":true,"element":"O","line":"1s","region":[525,540]}]}'
```

研究者可增删行、改元素及谱线或给排除项设 `q:false`。每元素选一个不重叠定量区。对所有 Q 项指定正数 `rsf`，顶层提供 `rsf_source`，说明适用于此次采集和信号的有效灵敏度因子与校正条件。使用者负责核实仪器透过率等修正已经计入。核对后用同样输入和参数加 `--confirm 上次结果中的confirmation`，才计算 100 × (净面积 / RSF) / Σ(净面积 / RSF)。程序核对本次内容，无法验证操作者身份。缺少条件一律不报原子百分比。

## Python 科学接口

```python
from ghostxps import Analysis, analyze, read, lookup
print(lookup(element="Ce", line="3d", detail=True))
spec = read("C1s.VGD")[0]
print(analyze("inspect", ["C1s.VGD"]))
with Analysis() as task:
    row = task.calculate(spec, "inspect")
    print(task.result(row["result_id"]))
```

`analyze(operation, files, **params)` 与 CLI 同义，可传 `select=[1]`。本地接口 `read`、`fit`、`baseline`、`survey`、`quantify` 提供分析所需的原生数组和数值。原始测量与原始数组仅限本机。以 `Analysis.calculate(spec,"fit",**params)` 逐次提交固定版和优化版，得到不可互相覆盖的内容编号。用 `task.compare(id1,id2)` 及 `task.export(id,path,plot=True)` 查差异和导图。不同样品比较需要显式 `confirmed=True`。退出上下文清空任务持有的结果。

## 边界

- 输入只接受已核实的一维 VGD、配套文件完整的 VGP、XPS VAMAS 的 .vms 和 .npl。普通表格、文本和伪装扩展名拒绝。VGP 只解析对应采集。未知多维、混合技术或未验证的仪器更正不做自动转换。
- 对按动能记录的谱，拟合区间、校正和峰位按当前动能轴输入。全谱可用文件声明的光子能量给出另一能量类型的候选。不会自动套用文件注释里的荷电偏移。
- [参考覆盖与出处](docs/reference.md)列明非化学态吸收边与实测资料的区别。查阅不会改变样品，数据库不带分峰模型。
- 独立离线包自带 CPython 3.11.15、Node.js 和锁定的科学依赖。平台条件及合成谱结果见[验证报告](../docs/validation/2026-12-29-p0-p6.md)。
