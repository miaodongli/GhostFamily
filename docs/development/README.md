# 独立开发、验证与新增插件

## 先选插件

从 main 建短期任务分支。在目标系统自己的文件系统里检出，Windows 和 WSL 分别创建虚拟环境和前端依赖。根目录没有 pyproject.toml。工具版本可从[原生验收工作流](../../.github/workflows/platform-check.yml)复核，本轮为 uv 0.12.0、Node.js 24.16.0。打包还需 Git 和 curl。Linux x64 与 Windows x64 使用打包工具锁内的 Zig 0.14.1 编译 C 入口。macOS arm64 使用 Xcode 命令行工具中的 Clang 和系统 `codesign` 验证可执行文件。编译器只在构建机使用。

每个插件从自己的 `.python-version` 选择开发解释器。新检出可直接在插件下执行 `uv sync --locked` 使用独立的 `.venv`。**迁移中的原工作区保留旧环境**，以下命令在单独目录 `.venv-uv` 上工作，避免覆盖旧环境。选一种做法即可。普通开发可用默认的可编辑安装，验收使用 `--no-editable` 并在源码更新后重新同步。不要设置全局环境变量。

### 在 Linux 或 macOS 上验证 FTIR

从仓库根目录开始。XPS 的命令相同，只替换目录和可执行文件名，XPS 当前页面没有外部 npm 运行依赖，构建只用 Node 内置模块。

```bash
(
  cd ghostftir
  export UV_PROJECT_ENVIRONMENT=.venv-uv
  uv sync --locked --no-editable
  uv pip check --python .venv-uv/bin/python
  .venv-uv/bin/ghostftir --version
  .venv-uv/bin/python -I -B -m pytest -p no:cacheprovider -q tests
  cd sps-plugin
  if [ -f package-lock.json ]; then npm ci --no-audit --no-fund; fi
  npm run build
  ../.venv-uv/bin/python -I -B -X utf8 tests/native.py
)
```

FTIR 的科学判据另跑。在 ghostftir 下依次执行 `.venv-uv/bin/python -I -B tests/test_validation02.py` 及同命令加 `--holdout`。后者当前返回 1，详见[冻结记录](../../ghostftir/docs/validation02.md)。历史发布差分只针对当时那两份包。跨版本界面对照用环境变量 `GHOSTFTIR_BASELINE` 显式指定本地旧页面，云端不上传历史页面。

### 在原生 Windows 上验证 XPS

以下在 PowerShell 7.4 或更新版本的项目副本根目录执行。FTIR 换成相应目录和程序名。独立 GUI 开发入口为 `node local-gui.mjs`，只在希望启动界面时从 ghostxps/sps-plugin 运行。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$previous = $env:UV_PROJECT_ENVIRONMENT
Push-Location -LiteralPath .\ghostxps
try {
    $env:UV_PROJECT_ENVIRONMENT = '.venv-uv'
    uv sync --locked --no-editable
    uv pip check --python .\.venv-uv\Scripts\python.exe
    .\.venv-uv\Scripts\ghostxps.exe --version
    .\.venv-uv\Scripts\python.exe -I -B -m pytest -p no:cacheprovider -q tests
    Set-Location -LiteralPath .\sps-plugin
    if (Test-Path -LiteralPath .\package-lock.json) { npm.cmd ci --no-audit --no-fund }
    npm.cmd run build
    ..\.venv-uv\Scripts\python.exe -I -B -X utf8 tests\native.py
} finally {
    Pop-Location
    $env:UV_PROJECT_ENVIRONMENT = $previous
}
```

## 变更依赖

每个项目单独维护 `pyproject.toml` 和 `uv.lock`。默认开发同步包含 test 组，构建 Python wheel 可加 `--group build`。XPS 的 dev 和 reference 另选，成品不需要参考表生成工具。升级时只在目标项目改约束、执行 `uv lock`，审查变动包及三个目标的 wheel。回到根目录，以 Python 3.11 或更新的工具解释器运行以下检查。

```bash
python3 -I -B tools/verification/locks.py ghostftir --write
python3 -I -B tools/verification/locks.py ghostftir
python3 -I -B tools/verification/boundaries.py ghostftir
python3 -I -B -m unittest discover -s tools/verification
uv run --locked --directory tools/packaging python -B test_packages.py
```

`--write` 只在有意更新时使用。`requirements-ubuntu-py311.lock` 为生产组兼容输出，`requirements-dev.lock` 为所有组的兼容输出。实际归档只信任锁中的版本、wheel 地址与 SHA-256。开发时共享下载缓存，禁止共享可写的 site-packages。更改数值库要对照峰位、积分、拟合、失败状态和资源消耗，保留未达标项。

## 从干净检出到离线候选

1. 检出一个插件和仓库根文件、tools、licenses。确认 `git status --short` 干净，未激活其他虚拟环境。原生验收会拒绝已有 .venv。安装用于隔离自动化测试的 Chrome，或用 `TEST_CHROME` 指定测试用 Chromium。脚本单独启动无头进程，使用合成输入。
2. 在根目录执行 `node tools/verification/native.mjs ghostftir ubuntu-24.04`。Windows x64 用 `windows-2025`，macOS ARM64 用 `macos-15`，它们也用作本机平台选择标记。命令先按插件声明选择解释器，再检查 CPU、锁和边界，安装后跑 Python 测试、构建页面、验证 worker 和 GUI。可单独改为 ghostxps。
3. 在根目录执行下面的打包命令。`--fetch` 只在构建机从允许的来源补齐缺少的输入，之后可去掉。`--verify` 仅在本机原生目标启用，`--gui` 复用上一步准备好的测试驱动和合成样例。Linux 有可用的 bubblewrap 时可加 `--sandbox` 对照只读挂载和离线运算。归档外的验证记录区分了隔离方式。
4. `artifacts/<提交前12位>/<插件>/<目标>/` 内的 `standalone` 为独立包，`sps` 为同平台 SPS v1 候选。两者各有 `SHA256SUMS`、`build.json`、`files.json`，验证后还有 `verification.json`。打包器拒绝覆盖已有输出。复测可选新的绝对路径 `--dest`，或直接把现有候选目录交给 `verify.py`。首次下载后的离线重建还需准备对应工具、uv 和 npm 的构建输入。用户运行不需要这些缓存。

```bash
uv run --locked --directory tools/packaging python -B candidates.py ../../ghostftir --variant both --fetch --verify --gui
```

准备好前端依赖后，可在各自的 `sps-plugin` 下执行 `npm run pack:standalone -- --fetch --verify` 或 `npm run pack:plugin -- --fetch --verify`。打包器读取本插件的 `release/build.toml`。新 SPS 入口必须原生编译。`--variant both` 总会执行两种包的原生验收，任一缺失或失败都会中止。`--gui` 增加浏览器检查。`--revision` 仅供已核准的 git archive 独立副本传递来源，日常构建让 Git 自动取值。

### SPS 协议和并发测试

用 [SPS v1 契约](../../tools/packaging/sps_contract.py) 检查清单、入口类型、归档权限和页面。然后从完整包解出 `run`，在私有目录中完成科研和 GUI 验证。故障测试会在一次性副本中用探针替换 `runner.py`，检查 Python 导入位置、实际版本、缺失运行库、超时和退出码。正式合成计算使用原始入口与原始引擎。测试隔离范围见[架构说明](../architecture/README.md#sps-计算入口)。

需要并发复测时，对每个插件分别在上面的构建命令末尾加 `--pair-fixture`。它将代码生成的合成导入请求保存在归档外的 `test-only/import.json`。将两个已通过独立验收的同平台目录作为输入。在 Linux 上可以这样运行。

```bash
rev=$(git rev-parse --short=12 HEAD)
a="$PWD/artifacts/$rev/ghostftir/linux-x64"
b="$PWD/artifacts/$rev/ghostxps/linux-x64"
uv run --locked --directory tools/packaging python -B pair.py "$a" "$b" --sandbox
uv run --locked --directory tools/packaging python -B local_catalog.py "$a/sps" "$b/sps" --output "$PWD/artifacts/$rev/catalog-linux-x64"
```

`local_catalog.py` 接受一个或多个显式的候选目录，只向**新目录**复制同平台的完整包，改名为 `<id>-<version>.tar.gz`，并重验摘要、生成 `catalog.json`。同一目录不能出现重复 ID。此操作不访问 SPS 的安装目录，也不会安装插件。

### Actions

手动触发 Native plugin verification。选择一个插件跑三个平台，选择 all 共六项。每个任务仅检出所选插件及公共工具，独立生成两份完整归档并验证。只有 all 会在独立产物封存后把同平台的两份 SPS 成品交给并发测试。测试在每个插件固定的私有路径内重建空作业，逐字节比较单独运行和并发运行的响应。这样保留了随输入路径变化的来源标识。

每份 `verification-*.zip` 保存一天，含两份候选包、构建记录、清单、摘要和验收回执。all 另附合成请求及独立的 `concurrency-*.zip`。先用 GitHub 提供的摘要核对外层 ZIP，再核对归档和回执。已备好同一提交的完整本地候选时，可运行 `tools/packaging/.venv/bin/python -B tools/packaging/compare_ci.py artifacts/<提交前12位> <报告目录> --record` 检查重建结果，保留已有本机报告。工作流无发布步骤。

## 独立性和提交

下列命令在 Linux 仓库根目录执行。先完成两个插件对应版本的构建和验收。依赖实验在临时副本改变一个测试库，可能需要缓存里已有 iniconfig 2.3.0。旧的组件挂载实验依赖 P6 独立 Python 可执行文件。要重放该实验，请在 [P6 构建提交](https://github.com/miaodongli/GhostFamily/tree/270d32854450dceea98569afbb3e3c026703af64) 的干净副本使用该批候选和 `experiment.py`。

```bash
rev=$(git rev-parse --short=12 HEAD)
pack=tools/packaging/.venv/bin/python
"$pack" -I -B tools/verification/independence.py "artifacts/$rev" --control ghostftir --change ghostxps
git diff --cached --check
python3 -I -B tools/verification/audit.py
```

只有文档发生变化时，rev 要换成生产该批候选包的源码提交。暂存前人工核对每个文件及来源，推送前再对每个新提交运行 `python3 -I -B tools/verification/audit.py --tree <提交>`。审计脚本不能替代对内容和版权的检查。不要上传个人记录、真实测量、截图、调试日志、历史产物或环境。敏感日志和原始专项验收留在本机。

## 加一个新插件

1. 从 main 起短期分支，例如 `feat/xrd-initial-engine`。新目录独立维护科学代码、解析器、校验、参考资料、许可、工程兼容、版本、.python-version、pyproject.toml、uv.lock 及合成测试。
2. 建自己的 `sps-plugin`。按需提供 CLI、GUI 和 worker。让各入口调用本插件应用层。前端若需要第三方包，提交自己的 package-lock.json。只打入审查过的 SDK 和资源。
3. 在 `release/build.toml` 声明自己的构建器、启动器、目标、入口、模块、SPS 专属排除项、裁剪和候选组件。用本插件的 `tests/native.py`、`tests/candidate.py` 和界面测试验证实际能力。新 ABI 先为它提供有独立版本和验证的构建器。
4. 给工作流和文档增加注册项。在不提供任何兄弟插件的副本上完成依赖、计算、界面和归档回归。原有插件的算法和锁无需改动。
5. 合回 main，结束短期分支。日后针对单插件建立版本标签，从对应标签或已验证提交修复旧版本。不要回退整仓，也不要自动发布。
