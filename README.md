# AgentTraceMesh · Mesh

**让 Agent 找回做过的事，而不是重新解释一遍。**

上一轮为什么失败？用户最初要求什么？哪些功能真正验收了？换一个模型或打开新会话时，AgentTraceMesh 从本地 Agent 历史找出原始需求、纠正和证据，帮助你定位问题、复用经验、交接下一轮工作。

Local-first history search, evidence recovery, reusable problem cases and cross-agent handoff.

**Python 3.11+ 标准库 · 核心无需 Node.js · 零向量数据库 · 无需模型 API · MIT License**

浏览器无需前端构建；可选 TypeScript AST、独立宿主插件及联网 AI 审计分别有额外条件，不是核心阅读器的依赖。

[立即体验](#快速开始) · [核心能力](#核心能力) · [项目理解](docs/mesh-integration.md) · [Agent 接入](#agent-接入) · [文档](#文档)

## 20 秒实际操作

![AgentTraceMesh 合成数据演示：检索需求、选择证据、生成验收交接预览](docs/demo-walkthrough.gif)

在原生浏览器界面搜索 `local-first log viewer`，展开原始需求，选择三条历史证据并生成验收交接包。动画由真实运行的 7 张截图串联（20 秒、仅仓库自带合成数据），没有读取私人历史，也没有调用模型。[复现步骤与验收边界](docs/demo-walkthrough.md)。交接包尚未验证当前代码，不能当作验收通过。

## 快速开始

**先运行演示，不读取任何私人会话。** 需要 Python 3.11+ 和现代浏览器。

```bash
git clone https://github.com/qiaoqiao2521/AgentTraceMesh.git
cd AgentTraceMesh
python3 app.py --demo --data-dir ./demo/.data
```

打开 [http://127.0.0.1:8787](http://127.0.0.1:8787)。

演示模式使用仓库自带的合成会话与隔离缓存，不扫描私人历史。关闭演示进程后，使用真实本地历史：

```bash
python3 app.py --data-dir ~/.cache/agenttracemesh
```

Web 界面提供按项目阅读、搜索、日简报、证据选择与交接预览。[项目资产视图](docs/project-assets.md)（本地 `/assets`）提供跨来源文件树、星图、Agent 归因及 Token 覆盖。Linux 下还可通过 `/studio` 进入跨来源、跨槽位工作台（依赖本地可用的历史与派生缓存）。

<details>
<summary>启动配置与桌面入口</summary>

```bash
python3 app.py --help
bash scripts/start-cchv.sh
bash scripts/install-linux-desktop-entry.sh
```

Windows 可使用 [PowerShell 启动脚本](scripts/start-cchv.ps1)，WSL 可使用 Linux 脚本。Linux 是已验证的稳定发行目标；Windows/WSL 保留兼容实现，不代表同等发布验收。

原 `cchv` 命令、旧目录别名及偏好设置继续兼容。查看 [本地缓存](docs/local-cache.md) 和 [来源路径配置](docs/local-cli-sources.md)。

历史阅读界面（既有公开截图，非上方本轮演示）：[Codex CLI](docs/codex.png) · [Claude Code](docs/claudecode.png)

</details>

## 核心能力

| 能力 | 能解决什么问题 |
| --- | --- |
| **历史检索** | 按项目、日期、关键词定位跨 Agent 会话、消息及工具记录，按需展开原文。 |
| **证据追溯** | 找回用户原始要求、后续纠正、命令结果、文件变更线索及历史失败，保留来源和读取修订。 |
| **问题压缩与召回** | 把一段排查过程整理成可编辑的问题案例，记录尝试、卡点、方法、适用条件和未知项；遇到类似问题时优先召回。 |
| **按需上下文恢复** | 只有当前动作缺少依据时才找回上下文；区分该查项目、工具还是历史，复用未变化的查询回执。 |
| **跨模型验收交接** | 将原始需求、后续修订和所选证据交给另一个模型，在当前代码上独立核验，而不是相信上一个模型的完成报告。 |
| **活动复盘与素材整理** | 按日期回顾成果、阻塞与决策；查看可用的 Token 统计、跨槽位检索、工具使用记录，并导出所选素材。 |

另有独立安装的 [DSH 个人记忆插件](docs/memory-plugin.md)，用于维护可编辑的个人记忆、偏好与承诺。它不是历史阅读器的运行依赖。

## 一个典型工作流

```mermaid
flowchart LR
    A["当前任务"] --> B{"缺少历史依据？"}
    B -->|否| F["继续当前工作"]
    B -->|是| C["召回案例或检索历史"]
    C --> D["核对原始需求、纠正与证据"]
    D --> E["整理材料 / 验收交接"]
    E --> F
    F --> G["独立验证当前代码"]
    G --> H["沉淀可复用问题案例"]
```

例如，一般模型先实现功能，高级模型负责验收。通过 AgentTraceMesh 找回原始要求和后续纠正，选取相关证据生成验收包，再由接手模型阅读当前代码、差异和测试结果，逐项判断是否满足需求。

[跨模型验收完整步骤 →](docs/model-review-handoff.md)

> SpecMesh 与 AgentTraceMesh 正在统一为同一项目。现有工作台与 CLI 保持兼容。源码级统一入口：[项目理解与历史证据](docs/mesh-integration.md)。

## 项目理解：当前源码 + 历史证据

```sh
python3 -B mesh.py --root /absolute/project --output /tmp/project-mesh
# 明确需要已有本机历史时，在新目录生成关联报告
python3 -B mesh.py --root /absolute/project --output /tmp/project-mesh-history --with-history
```

打开生成的 `index.html`，浏览当前架构、修订、检查与文件历史证据；`flows.html` 提供 Python/JS/TS 静态调用、输入/赋值/返回形态与跨语言 HTTP 路径候选。TypeScript AST 使用显式安装的可信解析器（可选；未安装时清楚显示缺口）。完整 SpecMesh 规范及工具在 [`specmesh/`](specmesh/)。无历史的仓库仍可生成结构报告；历史与当前验收严格分离。

人工审阅回写：[`mesh_review.py`](mesh_review.py) 可生成源码绑定的文档 diff 或现有格式案例草案，显式确认后写入，支持复用已有验证结果；详见 [合仓契约](docs/mesh-integration.md)。

## 支持的历史来源

- **Codex CLI、Claude Code、CodeBuddy / cbc、Gemini CLI**
- **pi、Prime Agent、GitHub Copilot、MiniMax Code / mcode**
- **AGY CLI、Antigravity、ZCode、OpenCode**
- **OpenClaw、Hermes**

不同来源的存储格式与可用能力不同。浏览、检索、工具审计、完整消息导出及原生会话恢复并非对所有来源等价支持；未覆盖或部分覆盖的能力有明确返回状态。

[各来源的发现路径、配置和能力边界](docs/local-cli-sources.md)

## Agent 接入

Agent 可直接使用无头 CLI 或 Python 接口，不必启动网页，也不需要通过 CM 中转。

### 1. 检索并定位证据

以下以已有本地 Codex 记录为例。先建立或更新派生索引，再搜索：

```bash
python3 -m history_core --source codex \
  --source-path ~/.codex/sessions \
  --data-dir ~/.cache/agenttracemesh/reader refresh

python3 -m history_core --source codex \
  --source-path ~/.codex/sessions \
  --data-dir ~/.cache/agenttracemesh/reader search --query "关键词" --brief
```

根据返回的会话 ID、消息序号与索引修订按需展开，不必把全部历史塞进模型上下文。

### 2. 把一次排查沉淀为经验

`compress` 提取问题草稿；Agent 或用户补充判断、适用条件及证据；`recall` 从当前问题出发，优先查已保存的案例，必要时回退到指定历史来源。

[压缩与召回命令](docs/problem-compression.md) · [问题案例的数据与编辑方式](docs/problem-cases.md)

### 3. 仅在需要时恢复上下文

```bash
python3 -m history_core context --request demo/context-gap-request.json
```

这是不读取私人历史的路由演示。实际任务通过显式来源与 `--retrieve` 检索，并传递回执抑制重复查询。

[上下文恢复契约](docs/context-gap.md) · [程序集成](docs/CODEKIT-INTEGRATION.md)

### 4. 全源搜索与 Studio 产品工作台

`python3 -m history_core omni {stores,search,radar,messages,vault}` 与浏览器 `http://127.0.0.1:8787/studio` 自动穿透多账号槽位，支持 `|` 或查询与零关键词成事雷达，并内建每日三篇公众号选题与个人经验弹药库。详见 [Omni Studio](docs/omni-studio.md)。

### 5. 把一条对话接到 OpenCode 或 Codex（Linux，实验性）

在仓库根目录运行 `python3 -m history_core resume --help`。要从原项目目录选会话，可先在仓库里记下启动器路径 `TM="$PWD/scripts/tm"`，再切换到原项目目录。以下命令按需选一条。

```bash
"$TM" resume agy-ide --list
"$TM" resume agy-ide --to opencode --open
"$TM" resume agy-ide --to codex --open
"$TM" resume "codex:$CODEX_ID" --to opencode --prepare
"$TM" resume "opencode:$OPENCODE_ID" --to codex --prepare
```

- 支持 `agy:ID`、`agy-ide:ID`、`codex:ID`、`opencode:ID`。传入 `handoff:文件路径` 只接续 TraceMesh 摘要。AGY 的列表和选择器限当前项目。
- 指定来源 ID 默认只预检。跨端加 `--prepare` 才在目标客户端导入并回读，`--open` 再进入当前终端。同端使用原生会话。原文更新后用 `--new-branch` 另开分支，旧分支保留。
- 请先停下源会话的生成。只复制可见对话文字，不带附件、工具事件、登录或授权。目标端会保存这些文字，后续提问可能将其发送给所用模型。遮盖常见密钥仍不能保证清除所有隐私。`--context` 会将文字输出到终端。
- 可用 `"$TM" resume --to codex --demo` 或 `--to opencode --demo` 运行临时样例。适配 Codex CLI 0.171.0 与 OpenCode 2.5.1，后者需要本地端口监听权限。回读成功只证明历史存在。

### 职责边界

- **AgentTraceMesh**：历史轨迹、问题案例、证据定位、上下文恢复和交接。
- **[SpecMesh](https://github.com/qiaoqiao2521/specmesh)**：当前仓库的项目规范、已确认事实与渐进索引。
- **Agent / 宿主**：当前任务状态、执行权限、代码修改和实际验证。

历史证据不是当前项目事实；交接不是执行授权；案例命中也不等于方法已在当前环境验证。TraceMesh 不自动执行原生 Agent 会话或替代验收。

## 文档

| 使用目标 | 入口 |
| --- | --- |
| 查询、阅读与复盘 | [来源配置](docs/local-cli-sources.md) · [检索语义](docs/search-semantics.md) · [按日活动](docs/daily-activity.md) · [Omni Studio](docs/omni-studio.md) |
| 经验复用与上下文 | [问题案例](docs/problem-cases.md) · [压缩与召回](docs/problem-compression.md) · [上下文恢复](docs/context-gap.md) |
| 交接与证据导出 | [模型验收](docs/model-review-handoff.md) · [活跃会话与纯素材](docs/active-read-snapshots.md) · [成果素材](docs/materials.md) · [原生会话引用](docs/native-session-contract.md) |
| 插件与工程集成 | [个人记忆插件](docs/memory-plugin.md) · [插件安装](plugins/dsh-companion-memory/README.md) · [Skill](SKILL.md) · [集成接口](docs/CODEKIT-INTEGRATION.md) |
| 开发与维护 | [项目定位](PROJECT.md) · [架构](docs/ARCHITECTURE.md) · [设计决策](docs/DECISIONS.md) · [任务计划](plans/) · [发行验证](docs/release-v1.2.0.md) |

## 隐私与运行边界

原始会话和第三方原生数据库作为只读来源，索引保存在本地 SQLite 中。默认绑定 `127.0.0.1`，默认不上传会话、不调用外部模型。可选的联网 AI 审计需要显式配置。

历史记录可能包含密钥、私人路径和源代码。分享前检查导出内容；常见秘密脱敏不等于完全匿名。不要在没有访问控制的网络上公开历史界面。

## 版本与许可

- 当前主线：`1.3.0-rc.3` 候选版本及其后续源码增量。源码功能与已安装版本需要分别确认。
- 已验证的稳定发行：[`v1.2.0` Linux](docs/release-v1.2.0.md)。
- 查看本地版本：`python3 app.py --version`。

原名 Codex & Claude History Viewer。与 OpsPAI/TraceMesh 无关，亦非 OpenAI、Anthropic 或其他来源厂商的官方产品。

[MIT License](LICENSE)
