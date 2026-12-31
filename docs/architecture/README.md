# 插件和平台的边界

共享代码仓库、构建工具和缓存。每个插件可以在其他插件源码缺席时独立测试、构建和运行。公共工具只处理通用文件与构建规则，不做科学判定。

```mermaid
flowchart LR
    CLI[独立命令] --> APP[本插件的应用层]
    GUI[界面和 Agent] --> W[本插件的 worker]
    W --> APP
    APP --> SCI[本插件的科学计算]
    CLI --> OS[本插件的平台适配]
    APP --> IO[文件与导出]
    IO --> OS
    TOOL[有版本的构建工具] --> ART[平台候选包]
    LOCK[本插件的锁与裁剪配置] --> ART
```

Python API、命令行和插件的科学回归使用同一组解析真值。先验证原生科学引擎，再验证离线包，最后才是目标系统上的 SPS 联合验收。Windows 上的 WSL 验证只代表 Linux。

## 版本与安装边界

插件 ID 和三段版本来自各自的 sps.json。引擎版本来自各科学包，与界面版本分开。公共构建工具有独立版本。合并 main 不会自动发布任何插件。各工具单独使用 `ghostftir-vX.Y.Z` 或 `ghostxps-vX.Y.Z` 形式的标签。预发布标签带 `-rc.N` 后缀，包内的插件和引擎各自保留三段版本号。

独立离线包通过 GitHub Releases 分发，由用户选择下载和切换版本。宿主将来需要保护运行中的任务、独立工作台和所有项目的未保存工程，默认保留上一个可离线回退的版本。回退必须检查工程兼容性并换发安装代次。

产物可按目标平台、ABI、相对路径、内容和权限识别相同集合。复用以不可变组件为单位，每个插件仍独立选择完整组合。组件清单仅用于构建分析，现有 SPS 协议、安装逻辑和本机存储保持不变。

## 从仓库到运行

```text
GhostFamily/
├── .github/workflows/platform-check.yml
├── ghostftir/                   单独选择 Python、前端和引擎版本
│   ├── pyproject.toml  uv.lock  .python-version
│   ├── src/ghostftir/  tests/  docs/
│   ├── sps-plugin/              GUI、SDK 副本、worker、界面测试
│   └── release/build.toml
├── ghostxps/                    相同边界，各有实现和参考资源
├── tools/
│   ├── launcher/                可单独锁定的 CPython 嵌入启动器
│   ├── packaging/               独立 uv 项目，按声明选择版本化构建器
│   └── verification/            单插件验证、隔离实验和审计
├── licenses/  LICENSE  THIRD_PARTY.md
└── docs/                        架构、开发与验证报告
```

```mermaid
flowchart TD
    A[已审计的单插件提交] --> B[按插件检出源码和构建工具]
    B --> C[独立 uv 锁与原生环境]
    C --> D[合成计算与 CLI]
    B --> E[本插件 GUI 与 SDK]
    D --> F[版本化打包器]
    E --> F
    I[按目标校验的 CPython 与 wheel] --> F
    F --> G[完整独立包]
    B --> T[锁定的原生启动器源码]
    T --> F
    F --> H[各平台的 SPS v1 完整包]
    G --> J[本机 CLI 和现有独立 GUI]
    H --> K[原生入口、GUI 消息和独立作业测试]
    F --> L[构建记录和内容清单]
    L --> M[原生验收与重建摘要核对]
    G --> M
    H --> M
    M -->|按工具单独发布| R[GitHub Releases 独立包]
    K -. 未来接入 .-> N[官方插件目录]
    N -. 用户选版本后 .-> O[SPS 暂存校验和切换]
    O -.-> P[同一宿主处理 GUI 与 Agent 请求]
```

实线表示现有流程，虚线表示待接入的宿主分发流程。Actions 手动触发，只做构建与验证。发布时按工具选择通过验证的三个独立包，并为它们单独生成 `SHA256SUMS`。SPS 包不随这批独立包发布。

## SPS 计算入口

以 [SPS 协议快照 a338e87](https://github.com/miaodongli/Specelys/blob/a338e87678354be8b083b9045bb1c75371b47fd2/docs/architecture/protocol-v1.md) 为基线。两个插件各自在 `release/build.toml` 固定打包器和启动器版本。构建时取各自锁定的 CPython 头文件编译 [C 入口](../../tools/launcher/v1_0_0/main.c)。每份 SPS 归档都带自己的入口、CPython 动态库、标准库、专业依赖、引擎、资源、许可和内联 GUI。

| 系统 | 包根的 `run` | 运行时如何定位 |
| --- | --- | --- |
| Linux x64 | ELF64 | 从 `AT_EXECFN` 解析自身位置。最小挂载布局中也能找到包内 `libpython3.11.so.1.0`。 |
| Windows x64 | PE32+ AMD64 | 在一次性副本内改名为 `run.exe`。从模块路径定位 `python311.dll`，为扩展模块添加私有 DLL 目录。 |
| macOS arm64 | ARM64 Mach-O | 从可执行文件路径定位 `libpython3.11.dylib`。启动后无需再执行另一个解释器。 |

每次计算只有一个入口进程。启动器用 [CPython 隔离配置](https://docs.python.org/3.11/c-api/init_config.html#isolated-configuration)显式指定模块路径，关闭用户站点、自动站点初始化和字节码写入。[作业初始化](../../tools/launcher/v1_0_0/bootstrap.py) 将缓存和临时目录放在当前作业内，然后执行插件自己的 `runner.py`。它只接收宿主交付的 `request.json` 与 `input-N`，结果写入 `response.json`。进程退出后由调用方回收私有目录。Python 审计钩子拦截意外联网和调用外部程序，原生扩展的系统权限仍由宿主沙箱控制。

FTIR 在自己的作业进程里清空 `mimetypes.knownfiles`，避免加载 XLSX 读写库时扫描包外系统配置。SPS 的 PNG、CSV 和 XLSX 导出通过内存传回内容，独立命令行继续在目标目录准备临时文件，写入成功后再提交。两种路径共用绘图和表格序列化逻辑。

SPS 通过消息通道连接自包含的 `index.html`。独立包保留各自的命令行，XPS 独立界面另附本地服务。SPS 归档不携带这些启动脚本、Node 服务、第二个 Python 可执行文件或开发环境。两种产物的验收结果分别记录。

### 谁负责什么

| 入口 | 实际职责 |
| --- | --- |
| FTIR 的 tasks、host、_posix、_windows | 处理任务生命周期。Unix 用文件锁与定时信号，Windows 校验目录安全描述符，使用命名互斥量，取消时中断主线程和同步 I/O。导出在目标目录内准备临时文件，竞争创建时保留先到达的文件。 |
| XPS 的 local-gui、worker-host | 独立界面只绑定回环地址。每次请求启动独立子进程，成功、错误、取消或超时均等进程关闭后回收临时目录。VGP 中的 Windows 路径仍作为仪器格式解析。 |
| 各自的 release/build.toml | 确定解释器构建号、目标、模块清单、资源、入口、许可和专属裁剪。工具做通用归档处理。公共工具的破坏性变化增加版本目录，保留已验证的旧实现。重建旧版还要锁定当时的仓库提交、工具锁和输入摘要。 |
| uv | 仅开发、CI、构建机用。下载缓存允许共享。各插件单独同步，彼此不用对方的环境。缓存丢失最多影响下次构建的下载。 |
| SPS | 继续按现有协议管理授权、沙箱和任务。专业输入、参数、拟合和科学判据由插件实现。独立 GUI 仅供本机使用，不具备 SPS 的宿主隔离能力。 |

### 三类元数据

- **市场目录** 将来按官方插件、用户选择的版本与平台返回可获取的资产。每个平台的本机目录只需 ID、名称、版本、描述、可选作者、大小和归档摘要。构建产生的 catalog.json 只供本地核对。
- **构建与依赖清单** 位于包外。以 FTIR 为例，构建记录同时描述插件 1.0.2、引擎 0.2.0、linux-x64、cp311、锁、输入来源、工具与裁剪版本、内容清单和归档摘要。文件清单包含相对路径、类型、模式、大小和内容摘要。验收回执引用同一提交和归档摘要。正式分发前还须约定可信签名和验证策略。摘要本身不能证明发布者身份。
- **包内 sps.json** 保持严格 v1 清单。宿主只需按协议查到界面和 worker。本轮没有加入 Python、wheel 或组件仓库专用字段。

### 避免一处升级影响其他插件

FTIR 与 XPS 当前分别锁定 NumPy、SciPy 和 Matplotlib。已有科学流程可以长期使用经验证的版本。处理安全、兼容性或精度问题时，单独建候选环境，按冻结判据复验后再决定该插件是否采用。新功能本身不触发数值库升级。

独立完整包是离线交付单位。将来若增加在线差量，只有目标、架构、Python 构建、ABI、输入制品摘要以及目录树内容和权限都一致时才复用组件。整套运行时要求全部一致，容易受裁剪差异影响。逐文件方案能利用更多交集，但验证、挂载、索引和回收都更复杂。本轮仅实测组件级只读恢复，保留完整包作为独立对照。

例如 FTIR 先装，XPS 和未来 XRD 各自描述所需的 SciPy。如果组件完全匹配可以引用同一不可变对象。版本号相同但裁剪不同就分别保留。XPS 单独更新后产生自己的新清单，FTIR 和 XRD 仍引用旧内容。运行中的任务继续使用原来的文件视图。用户确认切换前检查未保存工程，暂存失败保持旧版本。卸载只解除该插件的引用。当前版本、保留的旧版本、运行任务或暂存事务仍引用的组件均不可回收。这些事务和回收规则留给未来宿主，本轮未在用户端实施。

[uv 工作区](https://docs.astral.sh/uv/concepts/projects/workspaces/)共用锁，与这里的独立版本选择冲突。可对照 [uv 缓存](https://docs.astral.sh/uv/concepts/cache/)、[锁定和同步](https://docs.astral.sh/uv/concepts/projects/sync/)及[解析规则](https://docs.astral.sh/uv/concepts/resolution/)理解开发环境与可分发内容的区别。
