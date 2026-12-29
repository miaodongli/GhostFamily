# GhostFamily

GhostFamily 是一组在本机运行的光谱分析工具，也是 Specelys（SPS）的官方科研插件集合。你可以只安装需要的工具，通过命令行或 Python API 独立完成分析。

| 工具 | 输入 | 常用分析 |
| --- | --- | --- |
| [GhostFTIR](ghostftir/README.md)<br>傅里叶变换红外光谱 | 吸光度谱或透过率谱，支持 [CSV、Excel、JCAMP-DX 等格式](ghostftir/docs/formats.md) | 校正基线、寻峰、计算差谱、分峰并导出面积表 |
| [GhostXPS](ghostxps/README.md)<br>X 射线光电子能谱 | 一维 VGD、VGP 关联的采集谱（需配套 `.DATA` 目录）、XPS VAMAS（`.vms`、`.npl`） | 查谱线、全谱寻峰、拟合窄谱、查看残差、定量分析 |

GhostXPS 支持在本机浏览器里手动调峰。GhostFTIR 的图形界面由 SPS 承载。

> 在 [GitHub Releases](https://github.com/miaodongli/GhostFamily/releases) 查看独立离线包。支持 Windows x64、Linux x64 和 Apple Silicon Mac。下方源码示例可单独运行。

## 用合成光谱试跑

用 Git 克隆仓库后，任选一个例子。两个例子都不需要 SPS 或实验文件。请先[安装 uv](https://docs.astral.sh/uv/getting-started/installation/)，首次运行时它会按需下载 Python 和依赖。

```sh
git clone https://github.com/miaodongli/GhostFamily.git
cd GhostFamily
```

### FTIR · 比较两份样品的分峰面积

[示例脚本](ghostftir/examples/five_spectra.py)生成 A 到 E 五条红外光谱和一份 `job.json`。这份方案以 A 为参照计算差谱，再对 C 和 D 分别拟合三个高斯峰。

```sh
cd ghostftir
uv run --locked --isolated python examples/five_spectra.py dist/demo
uv run --locked --isolated ghostftir run dist/demo/job.json --table areas -o dist/demo/areas.csv
uv run --locked --isolated ghostftir run dist/demo/job.json --view fit --sample C -o dist/demo/fit-C.png
cd ..
```

打开 `ghostftir/dist/demo/fit-C.png` 查看样品 C 的拟合曲线和残差。同目录下的 `areas.csv` 每行记录一个组分峰。对照 `area` 列可以看到，样品 D 的 p1 峰面积比 C 小，p2 和 p3 的峰面积则更大。

| 样品 | p1 面积 | p2 面积 | p3 面积 |
| --- | ---: | ---: | ---: |
| C | 4.515 | 6.173 | 7.282 |
| D | 3.697 | 7.384 | 8.439 |

面积单位为吸光度·cm⁻¹，表中保留三位小数。可以修改 `job.json` 中的初值，换一个输出文件名再做拟合。重新生成输入时请使用新目录。

### XPS · 拟合 C 1s 双峰

从仓库根目录运行[样例脚本](ghostxps/sps-plugin/tests/synthetic.py)。它会生成含 481 个采样点的 `C1s.vms`，并把两个峰的初始位置 284.5 和 287.0 eV 写进 `fit.json`。

```sh
cd ghostxps
uv run --locked --isolated python sps-plugin/tests/synthetic.py
cd sps-plugin/dist/verification/synthetic
```

按终端选择一条命令。`--params -` 让程序从标准输入读取拟合参数。

**Linux 和 macOS**

```sh
uv run --locked --isolated ghostxps fit C1s.vms --params - --plot fit.png < fit.json
```

**Windows PowerShell**

```powershell
Get-Content -LiteralPath fit.json -Raw |
    uv run --locked --isolated ghostxps fit C1s.vms --params - --plot fit.png
```

拟合成功时，终端输出中的 `status` 为 `converged`，两个 `center` 约为 **284.75 eV** 和 **286.85 eV**。打开 `fit.png` 查看两个组分峰和拟合残差。

<details>
<summary>用 GhostXPS 独立界面手动调峰</summary>

独立界面还需要 Node.js，构建测试使用 24.16.0。在新克隆的仓库根目录打开终端，以下命令会创建 `ghostxps/.venv`。已有开发环境时请先看[环境说明](docs/development/README.md)。

```sh
uv sync --project ghostxps --locked --no-default-groups
node ghostxps/sps-plugin/build.mjs
node ghostxps/sps-plugin/local-gui.mjs
```

在本机浏览器打开终端显示的临时网址，导入上面生成的 `C1s.vms`。可以拖动峰位、调整半高宽，也可以固定某个峰的位置再拟合。保存工程后回到终端按 `Ctrl+C` 退出。

</details>

## 分析实验数据前

- 在 **GhostFTIR** 单独留出的合成谱上，峰位误差、面积误差和谱端风险提示三项仍未达标。请对照原谱和基线检查宽带与谱端峰。[查看判据和误差](ghostftir/docs/validation02.md#保留组记录)
- **GhostXPS** 读取原生谱文件，不接受普通 CSV。BAM 结合能对照仍未通过。拟合收敛不能确认化学态，请核对[谱线来源](ghostxps/docs/reference.md)、能量校正和[定量条件](ghostxps/README.md#全谱定量)。

## 验证与开发

[GhostFTIR](https://github.com/miaodongli/GhostFamily/actions/runs/52494477326) 和 [GhostXPS](https://github.com/miaodongli/GhostFamily/actions/runs/52494518265) 的三平台测试覆盖独立运行包、命令行、图形界面和合成光谱计算。SPS v1 插件包目前面向 Linux x64，尚未在真实宿主中联合验收。[查看完整测试记录](docs/validation/2026-12-29-p0-p6.md)

GhostFTIR 和 GhostXPS 共用构建工具，各自维护计算引擎、测试和 `uv.lock`。示例中的 `--locked` 使用各自锁定的依赖版本，`--isolated` 让命令在临时环境中运行。

报告问题时请附上系统、工具版本和最小合成样例，避免把实验原件、测量值或截图贴到公开仓库。

[开发与新增插件](docs/development/README.md) · [架构与平台边界](docs/architecture/README.md)

自有代码采用 [MIT 许可](LICENSE)。SDK、依赖库、字体和参考资料沿用[各自的许可](THIRD_PARTY.md)。
