# GhostFTIR 0.1.0 依赖与许可核对

下文为 0.1.0 的历史记录，保留当时的构建条件。现行依赖由[独立 uv 锁](../uv.lock)确定，原有的混合清单已分组，参见[开发说明](../../docs/development/README.md)。

当时核对环境为 Ubuntu 26.04 LTS（WSL 2，x86_64，glibc 2.43）、CPython 3.11.15。按[项目声明](../pyproject.toml)和当前环境的 `Requires-Dist` 归类。除 GhostFTIR 自身外，`.venv` 的 26 个发行包和当时锁文件的名称、版本逐项一致。项目声明 Python ≥ 3.11，这份锁只记录本机版本，没有制品哈希，未验证其他解释器或平台。

以下优先列出已安装 `*.dist-info/METADATA` 的 `License-Expression`，缺失时参考 `License`、分类和随包 `LICENSE*`、`LICENCE*` 原文。简写仅描述主包。此次未发布，清单只记录查到的材料与待核项。

## 运行时 16 包

| 包与版本 | 许可标识与依据 |
| --- | --- |
| numpy 2.4.6 | `BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0`，另见 `licenses/LICENSE.txt` 和子目录 |
| scipy 1.17.1 | BSD-3-Clause，`LICENSE.txt` 另列二进制组件 |
| pybaselines 1.2.1 | BSD-3-Clause，`licenses/LICENSES_bundled.txt` 另列 BSD-2-Clause、BSD-3-Clause |
| matplotlib 3.11.2 | Matplotlib 自有许可，`LICENSE` 另列字体、配色和第三方库 |
| openpyxl 3.1.5 | MIT，见 `LICENCE.rst` |
| xlrd 2.0.2 | 元数据为 BSD，`LICENSE` 包含主体三条款及早期代码的独立四条款文本 |
| contourpy 1.3.3、cycler 0.12.1、kiwisolver 1.5.1、python-dateutil 4.0.0 | BSD-3-Clause |
| et_xmlfile 2.0.0、fonttools 4.69.1、pyparsing 3.3.4 | MIT，前两者还附 `LICENCE.python`、`licenses/LICENSE.external` |
| packaging 26.4 | `Apache-2.0 OR BSD-2-Clause`，测试和构建也使用 |
| pillow 13.0.0 | MIT-CMU，`licenses/LICENSE` 另列图像库等组件 |
| tzdata 2026.6 | Apache-2.0 |

## 测试和构建额外 10 包

| 用途 | 包与版本 | 许可标识 |
| --- | --- | --- |
| 测试 | pytest 9.2.0、iniconfig 2.3.1、pluggy 1.7.0 | MIT |
| 测试 | Pygments 2.21.1 | BSD-2-Clause |
| 生成合成 XLS | xlwt 1.3.0 | 元数据为 BSD，安装记录中未找到独立许可文件 |
| 构建后端 | setuptools 79.0.1 | MIT，见 `licenses/LICENSE`，另含自带依赖 |
| 本机安装和构建工具 | pip 24.0、build 1.6.1、pyproject_hooks 1.3.3、wheel 0.48.0 | MIT |

`[build-system]` 只声明 `setuptools>=68`。隔离构建实际选用的后端版本可能变化。`pytest` 和 `xlwt` 属于 `test` 可选组。

## 分发前复核

1. 按目标平台和最终产物重新列出实际携带的组件、哈希和对应声明。区分只发布项目 wheel、附带离线依赖和打包解释器三种情况。当前 `pyproject.toml` 未填写 GhostFTIR 自身许可。
2. 本机 NumPy 和 SciPy 的 `.libs` 目录包含 OpenBLAS、GCC 运行库和 libquadmath。随包说明列出 OpenBLAS 的 BSD-3-Clause、LAPACK 的 BSD-3-Clause-Open-MPI、`GPL-3.0-or-later WITH GCC-exception-3.1` 和 `LGPL-2.1-or-later`。若携带这些库，逐项核对实际文件、运行库例外、源码提供方式与再链接安排。
3. 核对 xlrd 早期条款中的署名及广告说明，检查 Matplotlib 字体、Pillow 编解码器与其他随包组件的声明。若分发测试工具，补查 xlwt 同版本源包的许可原文。
