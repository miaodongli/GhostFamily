# 离线参考数据 1.0.0

`ghostxps reference` 列出已覆盖的元素与材料。支持按元素、轨道、材料、化学态、BE / KE 区间、单点和容差、记录 ID 查询。详细模式给出来源、同类能量 ±1 eV 内的邻近条目与可用的双峰能差。未知元素、材料或状态标记 not_covered。已收录范围中没有符合组合条件的条目标记 no_match。未独立核实校正条件的条目，calibration 为 null，conditions 说明需要回查原文。

| 类别 | 数量 | 使用限制 |
|---|---:|---|
| 元素吸收边 | 1317 | Li 至 Cf 共 96 个元素，≥10 eV，包括实验光源未必能激发的高能边。用于近似检索，不能当作 XPS 价态峰位 |
| 化学环境与多重终态 | 29 | 所列材料与谱线的文献实例，保留同一轨道的多个候选 |
| 俄歇动能 | 6 | Cu LMM，能量类型 KE |
| 卫星结构提示 | 1 | CuO，只供核对干扰 |
| 公开测量的派生峰顶 | 3 | 硝酸铈六水合物，名义结合能，未额外校正 |

全谱按能量容差列候选，文献与实谱参考优先，吸收边排在后面。图上只给有 XPS 参考条目的峰加候选元素问号。无其他证据的吸收边匹配在回执中保留供排查。仅凭峰位容易误判，尤其是荷电、俄歇峰、损失结构、重叠和其他元素的次要谱线。未收录的状态不等于不存在。没有内置通用 RSF 或化学态分峰方案。

## 出处与使用

- [XrayDB](https://github.com/xraypy/XrayDB) 4.6.2 的 Elam 边，按 [上游许可说明](https://github.com/xraypy/XrayDB/blob/master/LICENSE) 在无例外处采用 CC0。以 tools/reference_data.py 生成元素边表。运行时不需要该数据库程序。
- [Biesinger 2017](https://www.surfacesciencewestern.com/wp-content/uploads/sia17_biesinger.pdf) 给出 Cu、Cu₂O、CuO、Cu(OH)₂、CuCl、CuCl₂ 的主峰和 LMM 实例。主峰接近时需要核查俄歇或卫星证据。Ce₂O₃、CeO₂ 的多重终态实例来自 [Ceria 光电子谱分析](https://doi.org/10.1002/sia.7254)。
- C 1s 和 O 1s 条目分别参考 [PET](https://doi.org/10.3390/nano16100615)、[PHB](https://doi.org/10.3390/polym14194197) 和[氧化物 O 1s](https://doi.org/10.1002/sia.70036)。另有 [Ca 2p](https://www.thermofisher.com/us/en/home/materials-science/learning-center/periodic-table/alkaline-earth-metal/calcium.html) 与[酰胺氮](https://application.wiley-vch.de/contents/jc_2002/2007/z603618_s.pdf#page=18)数字资料。
- [Mark Isaacs / HarwellXPS](https://spectroscopyhub.com/measurements/cfb5dfbf-e4bc-46d9-a2db-ecf01c67ca0f) 的 Ce、O、N 三个高分辨块，按平台 CC BY 条件引用。以 σ=2 个采样点平滑后取峰顶，用文件标称光子能量减动能。用于展示实测名义峰位的条件差异，不用于独立盲测。

文献条目是独立摘记的物理量与解释，不含整表、原谱或可执行拟合配置。没有打包商业 Avantage 数据库或 NIST SRD 20。当前为本地验收数据范围，尚未逐条确认公开再分发条件。未覆盖的谱种应另行查证。
