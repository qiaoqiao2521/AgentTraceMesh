# 主旨守护：宿主钩子、真实改动与独立审阅

本入口补足 [task-anchor](task-anchor.md)，继续复用 v1 契约，不另建数据库、不自动扫描会话、不改写用户的原始提示。宿主拥有执行权，TraceMesh 提供选择性校准和证据。适用于 Linux/WSL 下明确的单任务 Git worktree；其他宿主先走显式 CLI，不伪造通用钩子。

需要未决问题、决策理由、实际启动/完成检查或二进制资产恢复时，使用显式 [continuity 扩展](task-continuity.md)。旧锚点、observe/review/check 和未选择扩展的宿主行为保留；扩展可将 Git 忽略资产纳入版本绑定与逐路径审阅，不改变历史读取的只读边界。

## 1. 激活一项任务

沿用 task-anchor.md 的 seal 创建契约；请用无预存改动的专用工作树，确认原始用户需求与验收项。以下在操作者 shell 执行（不是项目全局设置）：

```sh
export TRACEMESH_TASK_ROOT=/absolute/project
export TRACEMESH_TASK_CONTRACT=/absolute/private/anchor.json
export TRACEMESH_TASK_BASE="$(git -C "$TRACEMESH_TASK_ROOT" rev-parse HEAD)"
export TRACEMESH_TASK_SESSION=actual-native-session-id
# 可选：在独立审阅后指向审阅 JSON（不是 review packet）
export TRACEMESH_TASK_REVIEW=/absolute/private/review-result.json
```

先核实 worktree clean，完整 baseline 不可在中途滚动更新。不要选择多个账号或会话共用的环境变量或契约。契约、审阅包放私有项目外目录；不要放密码、令牌、真实个人资料。没有确切 session ID 时先使用 CLI；已有会话使用对应宿主的原生 resume，并保证上述变量由 hook 进程继承。新任务重新选择；结束后退出专用进程或 unset。不要默默复用旧契约。

显式纠正：沿用 contract amend，保留原话，核对新契约后由操作者原子替换当前选择的契约文件或重新启动绑定新文件的宿主。旧 step、旧审阅随 digest 失效。宿主下一次钩子读取最新选择；新用户指令优先，不能把锚点当作拒绝用户纠正的依据。不会自动猜测用户是否改变了范围。

## 2. 原生宿主（可选）

在 TraceMesh 检出目录生成配置片段：

```sh
python3 -m history_core task-guard hooks --host codex
python3 -m history_core task-guard hooks --host claude
```

将生成的 hooks 项人工合并至目标项目 .codex/hooks.json 或 .claude/settings.local.json，保留已有钩子，核对实际绝对解释器和脚本路径。先测试再信任/启用；不自动修改任何宿主或账号配置。Codex 文档：https://developers.openai.com/codex/hooks ；Claude Code 文档：https://code.claude.com/docs/en/hooks 。实际安装版本的事件、信任与 timeout 支持为准。

- SessionStart(startup/resume/compact)：读取显式契约并注入脱敏主旨；压缩后再次注入；fork/clear 不主动注入。
- UserPromptSubmit：提醒最新用户要求优先，改变主旨时修订契约。不会记录 prompt 或 transcript_path，不生成隐式任务。
- PreToolUse：仅处理 Write/Edit/MultiEdit/apply_patch 明确路径；检查越界、符号链接、补丁重命名的两端，拒绝不可解析的指定写工具。其他工具（Bash、MCP、子进程、外部服务）不是强制门禁。
- Stop：按任务起始 commit 检查当前真实 Git 净变化，确实越界或无法观测时每个 turn 最多请求一次纠偏，不自动回滚或删除用户文件；没有证据如实说明。Stop 也可重算显式审阅包绑定，报告审阅过期；不强制无休止验证。

四个绑定均必需，session 或 cwd 不匹配时不输出契约。生成脚本没有写权限授予、安装、执行模型或上传逻辑；注入文本会进入已选择的宿主上下文。脱敏不是完整匿名化；超过 10,000 字符报告不可用而非截断目标。宿主超时/未信任 hook 可能跳过它，不能称强制安全沙箱。

## 3. 真实观测与审阅

```sh
# 在 TraceMesh 根目录，使用上面选择的路径
python3 -m history_core task-guard observe --root "$TRACEMESH_TASK_ROOT" --baseline "$TRACEMESH_TASK_BASE" --contract "$TRACEMESH_TASK_CONTRACT"
python3 -m history_core task-guard review --root "$TRACEMESH_TASK_ROOT" --baseline "$TRACEMESH_TASK_BASE" --contract "$TRACEMESH_TASK_CONTRACT" > /absolute/private/review-packet.json
# 将 review_template 交给独立审阅者，核对当前源码/测试后填入 review-result.json
python3 -m history_core task-guard check --root "$TRACEMESH_TASK_ROOT" --baseline "$TRACEMESH_TASK_BASE" --contract "$TRACEMESH_TASK_CONTRACT" --input /absolute/private/review-result.json
```

观察包括基线之后提交、当前工作树与暂存区的差异，非忽略未跟踪文件，删除、改名两端。只对范围内候选文件计算内容摘要，范围外列路径不读内容。路径超量（512）/内容超量（16 MiB）/子模块目录/文件并发改变时不宣称通过。基线须为完整 commit ID 且为当前 HEAD 祖先。返回 scope_observed 不是验收；忽略文件、外部写入、写入后还原、特殊 Git 索引设置、并发变化不是完整覆盖。本地可信工作区的净差异观测，不是防篡改审计。

审阅包含原始请求、最新纠正、实际路径、审阅模板。独立审阅者（人或另一 Agent）必须阅读真实 diff、代码和实际测试结果：逐路径标明 direct / prerequisite / unrelated / unknown，必要前置项说明阻塞了哪个验收项；逐条检查约束、所有纠正及验收项。模板起始全 unknown，不预填 pass。被拒绝路线不能借历史召回恢复；同范围内的无关重构也不能因路径合规通过。

check 重新观测工作树，要求每个实际路径和所有约束、纠正、验收项均覆盖，有理由及证据定位。原契约 digest 或工作树指纹变化即拒绝旧审阅。review_ready 只表示申报完整并绑定当前观察，不验证证据真伪或审阅者身份。真正的独立证据仍由已有 Mesh review / 实际检查和人工验收负责；不自动调用付费模型，不把字符串当作测试证据。

## 4. 真实任务评估（不把测试夹具当生产）

选一项正在交付的长任务，保存明确原话、约束、基线、相同初始资产与任务预算。用隔离工作树和等价宿主进行三组：A 原生 Agent，B 原生 + TraceMesh 历史召回，C B + 任务锚点 / 宿主注入 / Git 观测 / 独立审阅。每组在相同关键节点输入相同用户纠正，主动触发一次 compact、一次 resume；禁止互读其他组的答案。由未参与执行的审阅者对相同原始验收表盲审，记录实际通过项/总项、误改路径、被否定路线复现次数、纠正后任务收敛、失败/重复执行次数、耗时、输入输出 Token（宿主未提供则 unknown），并保留原始日志与提交。没有实际证据不填结果，不因任务简单而强加审查。先试一个真实任务，重复多次后才比较性能和成本；不报告未测得的提升率。

## 5. 验证状态

本轮新增 9 个回归用例，覆盖真实临时 Git 仓库的提交、暂存、未跟踪差异、同路径代码变化、语义审阅申报、修订失效、会话隔离、写入/重命名/符号链接门禁及停止纠偏不循环。在隔离 Python 夹具中使用字节一致的原 task_anchor.py（Git blob e133aa37ddc531cfb6cfe3527cf61bce2c3cfe86）、复制的 read_packet 实现和替身 redactor，9 项均通过；不是整仓集成、不是原生宿主真实事件。完整源码测试入口：`python3 -m unittest discover -s tests -p test_task_guard.py`，现有 CI 会收集该文件。真实 Codex/Claude 手动 compact、resume 和工具拦截、AGY 对应机制、实际任务 A/B/C 对照及全部仓库回归待验。AGY 暂用 observe/review/check 显式入口。
