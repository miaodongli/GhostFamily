# GhostXPS 0.1 的背景与分峰计算

研究者先给出能区、背景、组分及约束。软件分别报告手动参数的计算结果和自动优化的结果。数值收敛只说明满足停止条件，组分归属与分组依据需要研究者复核。

## 在一次分析里比较手调和优化

下面使用人为构造的双峰测试面积联动。能量单位为 eV。两次调用共享同一组输入，听从各自的 `mode`。示例没有指认元素或价态。

```python
import numpy as np
from ghostxps import fit

x = np.linspace(190, 210, 401)
y = 7 + 90 * 2 ** (-4 * ((x - 198.1) / 1.1)**2)
y += 45 * 2 ** (-4 * ((x - 201.1) / 1.1)**2)
peaks = [
    dict(id="A", shape="gaussian", center=198, fwhm=1, height=80,
         bounds={"center": [197, 199], "fwhm": [.5, 2]}),
    dict(id="B", shape="gaussian", links={
        "center": {"to": "A", "offset": 3},
        "fwhm": {"to": "A"},
        "area": {"to": "A", "ratio": .5},
    }),
]
manual = fit(x, y, region=[190, 210], peaks=peaks, mode="fixed")
optimized = fit(x, y, region=[190, 210], peaks=peaks, mode="optimize")
print(optimized["status"], optimized["peaks"][0]["center"])
```

结果中 A 的初始中心为 198，优化后应接近 198.1。B 的中心始终比 A 高 3 eV，半高宽与 A 相同，全峰面积始终是 A 的一半。调用不会改写传入的参数。

## 背景

`baseline(x, y, method="linear", window=1, tol=1e-8, max_iter=200, axis="binding")` 在给定的采样点上求背景。分峰使用相同参数，将 `method` 改名为 `background`。结合能可写 `binding` 或 `BE`，动能可写 `kinetic` 或 `KE`。升序、降序和非等距轴都按输入点序返回。

- `window` 是每端平均的采样点数，两段不能重叠。将均值放在对应的终端采样点上。
- `linear` 在两个端点之间按能量做直线插值。
- `shirley` 在动能从高到低的方向，取沿此方向递增的坐标 $s$。从线性初值开始，在每次迭代按实测间隔做累积梯形积分 $A_n(s)=\int_0^s (I-B_n)\,ds$。保留有符号残差。背景更新为 $B_{n+1}(s)=B_{左}+(B_{右}-B_{左})A_n(s)/A_n(s_{末})$。相邻两轮背景的最大绝对变化除以端点强度差不超过 `tol` 时停止。
- 低动能端强度不高于高动能端、积分退化或迭代超限时，分别报告 `shirley_endpoints`、`shirley_area` 或 `shirley_limit`。研究者可以调整区间或明确选择线性背景。引擎不会自动改用线性后报告 Shirley 成功。
- 结果的 `background_info` 给出方法、轴类型、点序、窗口、两端平均强度。Shirley 另有收敛设置、迭代次数与停止条件。分峰时先计算这条背景，在随后参数优化中保持不变。

## 峰型与面积

令峰位为 $c$，峰高为 $h$，半高全宽为 $w$，$t=[2(E-c)/w]^2$，混合参数 $m=$ `mix` $/100$。高斯和洛伦兹用相同峰高归一化。$w$ 直接对应实际 FWHM。

| `shape` | 相对峰高 | `mix` |
|---|---|---|
| `gaussian` | $G=2^{-t}$ | 不填写 |
| `lorentzian` | $L=(1+t)^{-1}$ | 不填写 |
| `gl_sum` | $(1-m)G+mL$ | 0 到 100 |
| `gl_product` | $2^{-(1-m)qt}/(1+mqt)$ | 0 到 100 |

乘积式的 $q$ 取 $(1-m)q\ln 2+\ln(1+mq)=\ln 2$ 的正解，使两侧半高点恰在 $c\pm w/2$。两种混合形式的 0% 和 100% 分别对应纯高斯与纯洛伦兹。相同的百分数在二者中会产生不同的峰翼。混合参数不能当成价态占比。

- `area` 是解析全峰面积，包含测量区间外的模型尾部。单位为信号单位乘 eV。令 $K_G=\sqrt{\pi/\ln2}/2$、$K_L=\pi/2$。两种纯峰分别取 $hw K_G$ 和 $hw K_L$。加和峰按混合权重相加。乘积峰在 $0<m<1$ 时取 $hw\pi\,\mathrm{erfcx}(\sqrt{(1-m)\ln 2/m})/(2\sqrt{mq})$。
- `area_window` 是组分曲线在实际入选采样点上的梯形积分，按物理能量从小到大计面积，不插入虚拟端点。
- `fraction` 是组分全峰面积除以所列全部组分的全峰面积之和。每个组分给一个非空的 `group` 名称后，`group_fractions` 才给出各组的面积占比。数值范围 0 到 1，未分组或总面积为零时不给出组占比。这些数值不能作为元素原子百分比。

## 参数与优化

`region` 是两端能量，端点顺序不限。能区超出原始范围半个端点步长以上时拒绝，取区间内原有的采样点，至少三个。各组分需具有唯一 `id`、`shape`、`center`、非负 `height` 和正 `fwhm`。只有两种混合峰需要 `mix`。以下约束逐峰设置。

- `fixed` 是固定字段名列表，如 `["center", "mix"]`。固定计算直接评价所有参数。优化时仅更改可调的独立参数。如果没有自由参数，请直接选择 `fixed` 模式。
- `bounds` 将字段映射到有序上下限。初值须满足全部约束。中心限制在拟合区间内。
- `links` 用目标峰同名字段的值乘 `ratio` 再加 `offset`，默认值分别为 1 和 0。比例必须为正。关联字段的上下界同步限制其独立来源。循环、冲突、缺失引用均会报错。
- `links.area` 用目标峰的全峰面积乘 `ratio`，每次迭代根据当前峰型和宽度反算高度。面积联动与对同一组分的高度约束互斥。联动参数的初值建议省略。若给出，必须符合联动结果。

优化采用 SciPy 有界最小二乘法 `trf`。目标为各采样点等权的残差平方和。`max_nfev` 默认 2000。检查 `status` 及 `optimizer` 内的停止原因、求值次数和自由参数标识。达到上限时返回 `not_converged`，最后参数仅供排查。固定计算返回 `fixed`，优化收敛返回 `converged`。

`components` 是各峰的净曲线，`envelope` 包含一次背景，`residual` 等于实测信号减去包络。含实测点的完整返回对象仅在本机使用。对外提供获准的谱图或衍生摘要。

## 复核提示与适用范围

`warnings` 中的判据用于提示人工复查。半高宽小于两个中位采样间隔、半高点出界、两峰中心距离小于较窄峰半高宽的一半、峰高不超过残差差分估计噪声的三倍等情况会给出提示。另有残差相邻相关、参数触边和归一化雅可比矩阵病态提示。这些经验判据不判定化学态。对复杂谱，需要独立改变初值和端点，复核分组占比及局部残差。

峰型名称与方向参考 [Avantage 数据分析手册](https://imf.ucmerced.edu/sites/g/files/ufvvjh1081/f/documents/xps_avantage_data_analysis_manual_1.pdf#page=67) 和 [CasaXPS 对加和与乘积峰的说明](https://casaxps.com/pdfs/CasaXPSCookbook2026.pdf#page=63)。上述公式、宽度校正和积分口径是本版本明确定义的计算约定。与商业软件做逐点等价判断还需同一组设定及可复核的厂商导出。
