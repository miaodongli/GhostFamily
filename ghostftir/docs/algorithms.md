# GhostFTIR 科学处理、峰指标与配对

下面描述 0.2.0 的本地 Python 计算接口，末尾保留旧版回归结果。它不依赖工作区、文件路径或 SPS 的任务字段。样品间差谱由 comparison 模块负责，[用户指定分峰拟合](fitting.md)单独处理。

## 从哪条曲线开始

`processing.process(spectrum, steps)` 按给定列表顺序执行。空列表返回输入光谱，不会自动校正。应用入口请求常规寻峰或定量时，默认先换算到吸光度，再做自动宽带保护基线。若数据已校正，显式给空步骤列表可以保留已有强度值。

每步生成新曲线。`stages` 按顺序保存成功的中间结果，`spectrum` 为其中最后一条或原谱，`baselines` 单独保存每次拟合的基线。处理记录包括方法、参数、输入输出强度含义及相应数值库版本。失败异常的 `step_index` 从 0 开始，`partial` 保留此前成功的曲线。应用选择阶段时用 0 指原谱、1 指第一步结果。

| op | 操作与参数 | 使用条件 |
| --- | --- | --- |
| `absorbance` | 吸光度原值保留，比例透过率转为 −log₁₀(T)，百分数转为 2−log₁₀(%T) | 只按声明类型换算。非正 T 阻断，超过 100% 仍保留负吸光度并给出警告 |
| `baseline` | 默认 `method="auto"`，可传保护区，另有显式 AsLS、分段直线、PCHIP 和 Rubberband | [参数、适用范围和诊断](baselines.md) |
| `asls` | 0.1 兼容入口，默认 lam=1000000，p=0.01，diff_order=2，max_iter=50，tol=0.001 | 需要等距吸光度谱。返回基线和校正吸光度 |
| `smooth` | Savitzky–Golay，默认 window=5，polyorder=2 | 等距采样，奇数窗口，窗口须大于多项式阶数且不超过谱长 |
| `derivative` | 同上，order 为 1 或 2，按波数实际步长求导 | 从吸光度或归一化曲线求导。阶数不能超过 polyorder |
| `normalize` | method 为 minmax、l2、area 或 reference | 对吸光度或归一化谱形成新曲线。与堆叠显示的偏移无关 |
| `resample` | 指定 step，可指定 region 的两个端点 | 等间隔线性插值，保留原谱，不外推。若步长不能整除区间，保留最后一个未越界的网格点，记录实际区间。上限一百万点 |

例如，希望在二阶导数上找肩峰，同时在校正吸光度上测量，设置 `steps` 为以下列表，并选 `detect_stage=3`、`measure_stage=2`。

```json
[
  {"op":"absorbance"},
  {"op":"baseline"},
  {"op":"derivative","window":9,"polyorder":3,"order":2}
]
```

**等距假设。** 计算步长取首尾波数差除以间隔数。各步距对均值用相对容差 10⁻⁵ 和绝对容差 10⁻¹⁰ 倍步长检查。明显不等距时，AsLS 和 SG 要求先显式重采样。直接区间积分和原谱显示可保留非等距坐标。重采样不会修复仪器分辨率差异。

**兼容基线与导数。** [AsLS](https://pybaselines.readthedocs.io/en/stable/algorithms/whittaker.html#asls-asymmetric-least-squares) 的二阶差分惩罚作用于采样索引，故同一 λ 不能假定适用于不同间距。逐次记录权重变化、末次容差、最终权重和收敛状态。超过容差时停止需要该基线的后续运算。接近完美直线的输入也可能因权重反复切换而不收敛。[SG](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.savgol_filter.html) 在按波数升序的副本上使用实际步长，边缘采用 interp 模式的多项式延拓计算。高波数在左仅为显示规则。为避免病态参数悄悄抹掉信号，先用归一化单项式检查中心滤波系数的矩，绝对误差超过 10⁻⁶ 时拒绝运算。窗口长度乘以（多项式阶数加一）的平方超过一千万时先拒绝分配求解矩阵。一阶与二阶导数单位分别是输入纵轴单位除以 cm⁻¹ 和 (cm⁻¹)²。

**四种归一化。** Min–Max 先减全谱最小值再除以极差，L2 除以全谱强度向量的欧氏范数。area 除以 region 内的有符号积分，未指定则使用全谱。reference 必须指定一个独立内点峰所在的 region，除以该峰在所选曲线上的强度，可设置非负的最小参照峰高 min_reference。无法确定唯一峰、峰高未超过阈值或归一化分母非正时停止该分支。

## 寻峰与显示

任务默认使用 [0.2 自动寻峰](detection.md)，无需提供目标峰位。直接在基线后寻峰时，系统会提供校正前曲线来检查背景拟合引入的弱起伏。重新筛选不能绕过噪声和形状排除项。希望复现 0.1 的校正和寻峰时，用 `"steps":[{"op":"absorbance"},{"op":"asls"}],"peaks":{"method":"legacy"}`。以下为兼容入口的规则。

`peaks.detect_peaks(spectrum, **options)` 在完整有效区间调用 [SciPy find_peaks](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.find_peaks.html)，保留所有局部峰及其突出度、采样索引、波数、实测曲线值和筛选状态。谱端点不作为候选。自动方向在透过率谱和二阶导数谱取极小值，其他曲线取极大值。可用 polarity 显式指定 positive 或 negative。一阶导数极值只表示斜率特征，不能直接当作吸收峰顶。

- 吸光度默认突出度阈值为 max(0.02, 0.05 × 全谱极差)，其他曲线为 0.05 × 全谱极差。该值只是起步筛选参数。显式给出 prominence=0 可保留全部候选供检查。
- 先找峰再标出历史波数分区。可用 region 限制入选峰的波数范围。突出度依据全谱计算，放大预览不改变任何计算。
- min_spacing 单位为 cm⁻¹，默认为 0。只排除实际距离小于该值的邻峰。limit 可设全局入选数量上限，默认无上限。按突出度、所选方向的极值强度降序，波数、索引升序确定优先级，最后按波数从高到低输出。
- `select_peaks` 可对候选重新筛选，不改旧记录。省略 prominence 时沿用表中阈值，其他筛选按本次传参执行。筛除项保留原因，包含区域外、突出度不足、距离过近和超出峰数上限。图上的标签数独立设置。

## 峰值、面积和配对

`peaks.measure(spectrum, region, reference=..., min_reference=...)` 从指定的吸光度或归一化曲线计算。区间方向任意，端点不得超出覆盖范围。任务内优先使用同一阶段的入选正峰，避免筛除的噪声又被当作测量峰。检测与测量阶段不同时，测量曲线单独按默认选项产生 `measurement_peaks` 表，`bands.peak_source` 记录所用来源。仅直接调用 `measure` 且未提供候选表时，沿用旧版全部局部极大值。峰高取区间内唯一有效峰的纵坐标。突出度另列，绝不以图上堆叠偏移或求导后的纵值充当峰高。

需要局部直线背景时，显式使用未扣基线的吸光度阶段，如 `"steps":[{"op":"absorbance"}]`，在每个测量项中给出 `{"region":[3100,3600],"baseline_windows":[[3010,3050],[3700,3750]]}`。这只是配置示例，窗口需要根据谱形选择。每个窗口至少三个点，分别取波数与吸光度的中位数，连接成直线。测量时在入选峰位置减去相应背景，积分减去同区间的直线积分，保留窗口和锚点。局部直线不改变寻峰曲线或峰位。若同时计算比值，参照带也要给出 `reference_windows`。禁止在已扣基线的阶段再次扣除。

直接面积按递增实际波数做有符号梯形积分。两个边界若不在采样网上，按相邻点线性插入。对多峰或无独立峰顶的区间，仍可报告区间积分，单峰高度及比值留空，记录待复核原因。区间积分不等同于分峰得到的模型组分全峰面积。

指定 reference 时，在每条谱内分别以目标峰高、面积除以该谱参照峰高、面积。保留参照区间、数值和质量状态。参照缺失、含多个局部峰或未超过 min_reference 时不返回比值。参照积分非正时不能算面积比。min_reference 默认 0，无噪声检出限校准，实测数据应依据实验方法指定阈值。

`peaks.compare_peaks(target, reference, tolerance=5, comparable=...)` 按目标减参照计算。仅在波数容差范围内且互为唯一最近邻时配对。等距或竞争同一对应峰时保留备选并标为 ambiguous，找不到候选时标为 unmatched。缺失不填零。应用入口默认不认定强度可比，需确认采集条件、单位和处理方式可比后才算各项强度差。比值之差使用两条谱各自的谱内比值，参照样品与参照峰分别记录。

## 旧版 15 项合成回归

[旧清单及 SHA-256](https://github.com/miaodongli/WarmWinter-Foveliem/blob/82fe0983211d8c1f8482111bf709b13ff5bac874/Domains/Research/Products/ResearchOS/tests/fixtures/ftir_gold_set/manifest.json)来自 ww_ftir_gold_set_v1。测试按原合成公式和八位小数序列化，逐项比对 14 个不同输入的摘要，第 15 项复用单峰输入。无需下载样品。测试显式设置最小间距 50 cm⁻¹，以便对照旧规则。波数单位均为 cm⁻¹，指定峰位原容差 ±10。下表取自开发环境回放。

| 旧场景 | 旧判据 | 本次结果及变更 |
| --- | --- | --- |
| clean-single-peak | 至少一个，须有 1650 | 1650 |
| multiple-peaks | 至少三个 | 2920、1650、1100 |
| baseline-drift | 至少一个 | 1650 |
| adjacent-peaks-physical-spacing | 至多一个 | 1610。另测 49 和 50 的严格距离边界 |
| irregular-sampling | 至少一个 | 新版先阻止非等距 AsLS。显式线性插值至步长 10 后检出 1650 |
| flat-spectrum | 零峰，提供警告 | flat_spectrum |
| no-peak-spectrum | 零峰，提供警告 | no_peaks_detected。保留一条阈下候选 |
| invalid-axis | 拒绝乱序波数 | 从 nonmonotonic_axis 统一为 invalid_axis，仍拒绝 |
| absorbance-input | 至少一个 | 1650 |
| transmittance-fraction-input | 至少一个 | 1650 |
| transmittance-percent-input | 至少一个 | 1650 |
| low-dynamic-range-transmittance-percent | 至少一个，须有 1650 | 1650 |
| region-boundaries | 须有 1550、2050、3050 | 三者齐全。新增恰在分区边界的真峰测试 |
| equal-prominence-tie | 至少两个，重复输出一致 | 1700、1600，完整峰表一致 |
| knowledge-unavailable-core-unchanged | 知识故障不改变计算指纹、峰表 | 首版无该增强入口，改测阻止知识模块导入后，光谱、处理记录和峰表仍逐项一致 |

### 与旧 AsLS 调用逐点对照

`tests/test_legacy_gold.py` 按 [82fe098 的强度换算](https://github.com/miaodongli/WarmWinter-Foveliem/blob/82fe0983211d8c1f8482111bf709b13ff5bac874/Domains/Research/Products/ResearchOS/modules/ftir/intensity.py#L70-L86)及[同一提交的基线求解参数](https://github.com/miaodongli/WarmWinter-Foveliem/blob/82fe0983211d8c1f8482111bf709b13ff5bac874/Domains/Research/Products/ResearchOS/modules/ftir/baseline.py#L121-L152)，直接调用 pybaselines 1.2.1 生成对照。参考分支不调用 GhostFTIR 转换、基线或处理函数。两边均从同一份合成输入的八位小数文本开始，显式使用旧版配置与原波数轴。此项检查的是程序移植一致性，独立数学真值另见五点测试。

14 份不同输入中，乱序谱应被拒绝，非等距谱需要主动重采样。这两份由前表单独验收。其余 **12 条等距谱，共 3712 个采样点** 逐点对照。下表列出本次在 Ubuntu、Python 3.11.15、NumPy 2.4.6、SciPy 1.17.1 下的最大绝对偏差。各项相对容差均取 0。

| 项目 | 绝对容差 | 本次最大绝对偏差 |
| --- | --- | --- |
| 波数和点序 | 严格相同 | 0 |
| 吸光度 | 10⁻¹² | 2.22 × 10⁻¹⁶ |
| 整条基线 | 10⁻¹⁰ | 2.12 × 10⁻¹⁴ |
| 校正后吸光度 | 10⁻¹⁰ | 2.13 × 10⁻¹⁴ |
| 每次迭代的容差和末次容差 | 10⁻¹² | 0 |
| 最终权重、迭代次数及收敛状态 | 严格相同 | 全部相同，12 条均收敛 |

两份百分透过率输入存在浮点舍入差异。对照分支按旧公式先除以 100 再取负对数，GhostFTIR 采用等价的 2−log₁₀(%T)，以避免极小正数除以 100 时下溢。其余十份输入的三条纵轴数组均逐点相等。

## 独立验收证据

- 等距五点 [7, 0, 23, 0, 7] 配 λ=0.75、p=0.25，二阶差分。将 [4, 4, 5, 4, 4] 代入加权正规方程逐项成立。测试要求基线最大绝对误差 ≤10⁻⁹。另对照 pybaselines 1.2.1 默认配置的结果、容差历史和未收敛阻断。
- 600 到 2200 的线性漂移叠加两个三角峰和交替 ±0.0002 扰动。预设峰位 900、1700，峰高 0.4、0.1，面积 4、3。容差分别为 1 cm⁻¹、5%、10%。实测软件回归结果依次为 900、1700，0.399624、0.099472，3.988654、2.960134。
- 步长 2 的二次多项式解析导数、四种归一化和三角峰区间积分由确定公式独立验算。含边界插值的局部面积期望 4.5。数值回归绝对容差 10⁻¹⁰。
- 配对分别检查邻峰相对强弱反转、等距歧义、同一参照被竞争、不可比条件和反向差值。目标减参照的双三角峰判据为峰移 +3，峰高差 +0.2，面积差 +2，峰高比差和面积比差均为 0。

在工作区运行 `.venv/bin/python -m pytest -q tests/test_processing.py tests/test_peaks.py tests/test_legacy_gold.py`。上述项目验证软件计算与历史行为。实际检出限、峰位和面积精度、不同材料与仪器的适用性尚待独立实测校准。
