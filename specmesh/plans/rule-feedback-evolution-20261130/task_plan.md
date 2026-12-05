# Evidence-driven Rule Evolution

## Goal

建立一条从真实工程反馈到规范修订的可审计路径：把执行时实际使用的规则/Skill 版本，与工具失败、用户纠正和回归结果建立有边界的关联；对重复问题生成带原始证据的修订候选；由 SpecMesh 核对规则来源与当前版本，并产出可审阅补丁。只有经过针对性验证和明确审查，修订才进入对应源文件。

本计划首先补齐 AgentTraceMesh 与 SpecMesh 之间缺失的证据连接，不新建第四个 Mesh，也不把历史摘要直接晋升为项目事实。

## Baseline

本计划调查时读取的远端基线：

- SpecMesh `main`: `27461fe40b2d9390bcef78ca113e16a1c0eef103`；规范 v1.1.0，独立运行时 v1.3.0。
- AgentTraceMesh `main`: `8492494b4b43b89bbc122d3ce3272ea70caf0da1`。
- ControlMesh `main`: `667f24607d0b64743cfe82e990a9ede7713545e2`；默认执行主体为 T3 Code。

本轮实际实施头（2026-11-30；不是验收结论）：

- AgentTraceMesh `main`: `5d3229fd0fbba9ef6c1449fa9898ca8eb2e28cfc`.
- SpecMesh `main`: `11c365bc7a0b36388888a8165a20e59bb3c2212a`.
- ControlMesh 未修改。

开始实现前必须重新读取三个仓库的当前 main 和相关文件，不得把以上基线当成未来实现时的最新版本。

## Responsibility boundaries

- **AgentTraceMesh**：保存本机历史记录的只读证据、Skill/规则使用标记、问题案例和失败关联候选。它负责回答“当时观察到了什么”，不决定当前项目事实。
- **SpecMesh**：维护当前项目规范与规则的权威来源、代码/文档索引、来源绑定、候选审查和补丁提议。它负责回答“当前规则是什么、候选是否仍对应当前文件”。
- **T3 / 其他宿主**：拥有当前任务状态、执行权限、工具调用和真实运行结果。宿主可以显式调用现有能力，但不因本计划增加第二套会话、调度或运行时。
- **DSH Companion Memory**：继续保存个人记忆，不承接项目规则、Skill 质量评估或工程失败案例。

三者通过有版本、有来源的文件/CLI 合同协作；不要求联合发行、相互导入私人数据或在 SpecMesh 运行时中安装 TraceMesh。

## Rule sources and identity

首批只考虑明确承担 Agent 行为约束的文件：

1. 项目级 `AGENTS.md`、`CLAUDE.md`；
2. 被实际调用或读取的 `SKILL.md`；
3. 项目内明确引用的工作流、验证说明和规范文档；
4. SpecMesh 自身的 `SPEC.md` 仅作为最高审查级别的候选目标，不允许由普通项目案例自动修改。

不扫描任意 Markdown，不把生成缓存、构建产物、vendor、历史副本或未确认的软链接当作规则源。

一个规则引用至少绑定：

- 仓库身份（owner/repo）与相对路径；
- 发生时的完整 Git revision；
- 当时实际观察到的文件 blob/content SHA-256；
- 可选的 heading、行区间或现有 Map 地址（`code://`、`spec://`、`mem://`、`area:`）。

路径相同不代表版本相同。若历史事件没有记录当时的哈希，只能标记版本未知；严禁读取当前文件哈希并倒填成历史版本。

## Evidence model

必须区分以下证据，不允许合并成一个“Skill 已生效”状态：

- **mention**：文本提到 Skill/规则；不证明使用。
- **invocation_requested**：原生调用请求；不证明加载成功或执行结果。
- **skill_file_read**：记录了文件读取请求；若没有配对回执，不证明读取成功。
- **agent_declared**：Agent 声明采用某 Skill；是声明证据，不是执行证明。
- **tool_attempt/result**：只有明确匹配的调用 ID 才能配对；保留结构化退出状态和原始定位。
- **user_correction**：用户纠正、否定或补充要求；证明发生了纠正，不自动证明规则有错。
- **regression_result**：在明确版本、环境和输入下实际执行的回归结果。

每项证据保留 source、store、session、index_revision、message/step locator、call ID、时间与覆盖状态。部分采集、缺失、截断、脱敏导致的身份不确定、过时修订和分叉副本必须显式保留为 unknown/partial/stale/conflicting，不得补猜。

“同一时间附近出现 Skill 调用和失败”只构成关联候选，不构成因果证明。因果判断需要用户明确归因、可复现对照或针对性回归支持。

## Candidate policy

- 默认至少需要两个独立任务/session 中、同一已确认规则版本上的相似问题，才生成“重复问题”候选。
- 单次事件若包含明确用户纠正且能够通过受控回归复现，也可生成单事件候选；它仍然只是待审查候选。
- 规则版本未知、历史覆盖不完整、会话副本分叉或工具调用无法配对时，不得宣称“同一规则反复导致失败”。可保留普通问题案例，并标注缺少的证据。
- 先区分规则问题、实现问题、环境/权限问题、输入不完整和用户需求变化。无法判定根因时保持 hypothesis/unknown。
- 重复阈值只用于减少噪声，不是自动定罪规则；候选必须能展开原始证据。

初步候选状态：`candidate`、`needs_review`、`validated`、`accepted`、`rejected`、`stale`。状态是证据/审查进度，不授予执行或写入权限。

## Feedback artifact

优先扩展 AgentTraceMesh 已有 problem-case 及其生成保护机制，不另建数据库或永久索引。候选至少包含：

- 规则目标及精确版本身份；
- 独立 incident 列表和每项原始证据定位；
- 观察到的行为、用户纠正、工具输入/返回及采集覆盖；
- “观察事实”与“根因假设”分开的字段；
- 建议修订及其适用边界；
- 目标回归命令/场景、预期结果、实际结果和执行版本；
- 审查状态、拒绝原因或 stale 原因。

压缩器只做确定性证据整理，不调用模型、不读取当前文件来伪造历史版本，也不自动把推断写成事实。语义归因和修订文本由调用 Agent/人工完成，并引用上述证据。

## SpecMesh responsibilities

SpecMesh 侧优先复用现有实现：

- Map v0 与 Area Overlay：定位当前代码、已审查记忆和规范锚点，保持 derived/asserted 与 current-area 门禁。
- `DocumentSnapshot`、`SpecMeshService.check()`：在同一受限快照内检查目标文件、Git 基线、路径和内容稳定性。
- `project_state()`：提供现有任务/项目声明状态，不把历史候选当作当前事实。
- `SpecMeshService.propose_update()`：基于精确 base SHA 生成统一 diff；继续保持 `applied=false`。

新增的候选校验必须至少拒绝：路径越界/软链接逃逸、目标文件不存在、基线或内容哈希不匹配、目标为生成/缓存文件、规则锚点失效或歧义、证据来源与候选声明不一致。对无法判定的候选返回明确的 unknown/blocked/stale，不以空结果表示通过。

第一阶段只提供可选源码工具/文档合同；不扩展已发行运行时、不增加强制安装步骤。若现有 API 不足，先证明具体缺口，再提出最小的可选接口，不预先重写 machine port。

## Promotion and versioning

- 修订写回规则真正所属的仓库和文件，不把所有经验汇总到 `AGENTS.md`。
- 仅项目局部行为进入该项目的 AGENTS/CLAUDE/SKILL/工作流文件。
- 只有能跨项目成立、经过足够证据和明确审查的原则，才考虑修改 SpecMesh `SPEC.md`；同步对应模板、决定记录和更新映射。
- `SPEC.md` 语义变化时重新评估规范版本；不得把源码修改冒充已发布 v1.3.0 运行时变更，也不得覆盖既有发行身份。
- 接受修订前必须运行目标失败场景的回归，并核对新旧行为、适用条件及未覆盖范围。通过测试不等于自动合并或自动发布。

## Phases

### Phase 0 — Baseline and contract (planning)

- [x] 阅读 SpecMesh 规范、当前检索合同、Map/Area 与机器端口边界。
- [x] 阅读 TraceMesh marker、problem compression、case store 和 memory plugin 边界。
- [x] 阅读 ControlMesh 当前 T3 主体定位及 Cursor 插件实现，形成 adopt/adapt/reject 结论。
- [x] 固定最小候选数据合同、证据等级和负向场景；实现前复核三个仓库的最新 main。

### Phase 1 — TraceMesh evidence linkage

- [x] 让问题压缩结果保留必要的 trace marker 白名单字段和原生定位，不泄露原始私密上下文。
- [x] 将 Skill/规则使用事件与同一问题段中的工具调用、失败结果、用户纠正建立可追溯关联；不把时间邻近提升为因果。
- [x] 记录当时可观察到的规则路径、revision/hash；缺失时保持 unknown，身份声明仍标记为 unverified。
- [x] 复用现有 problem-case 保存/保护机制，输出可展开的 rule-feedback candidate。
- [x] 为不同规则版本、缺失 call ID、部分采集、重复录制和分叉副本增加负向测试（测试已写，尚未执行）。

### Phase 2 — Cross-session recurrence

- [x] 复用现有本地 problem-case 文件，按 repository/path/revision/content hash 聚合独立 incident。
- [x] 只生成 `needs_review` 候选，不自动判定根因；相似度为确定性词元/中文 bigram 启发式。
- [x] 输出证据覆盖、重复计数、未知项和候选触发理由；部分源包会阻止后续审查。
- [x] 合并同一 session/request anchor 的重复录制（含跨 provider 副本），冲突副本整体排除。

### Phase 3 — SpecMesh source-bound review

- [x] 定义 `history.rule-feedback.v1` 到 SpecMesh source-review 的可版本化映射。
- [x] 基于现有 Map/area、Git plumbing 和 DocumentSnapshot 校验仓库、路径、历史 revision、SHA-256 和规则锚点。
- [x] 对 stale/unbound/ambiguous/partial、未跟踪、软链接、生成文件和身份冲突 fail-closed。
- [x] 基于现有 `SpecMeshService.propose_update()` 生成 review-only diff；不自动应用补丁。
- [x] 新增可选 `scripts/review_rule_feedback.py`；未修改已发行 runtime API。

### Phase 4 — Regression and reviewed promotion

- [ ] 用合成历史验证“同一规则版本 → 独立重复问题 → 用户纠正 → 候选补丁”的完整证据链。
- [ ] 对候选补丁运行原失败路径回归及必要的相邻负向回归。
- [ ] 明确区分 observed、hypothesis、validated、accepted；人工审查后才写入目标源文件。
- [ ] 若修改通用规范，同步模板、SPEC 版本评估、DECISIONS 与计划索引；否则只修改目标项目自己的文件。
- [ ] 独立审查职责边界、隐私、来源新鲜度和未覆盖场景。

### Deferred — Optional host triggers

仅当 Phase 1–4 证明显式调用无法覆盖一个真实、重复的工作流缺口时，再单独评估宿主 Hook。Hook 只处理可由事件输入确定的轻量提醒/采集；语义归因、修订决策和知识晋级仍由 Agent/人工完成。不得照搬强制 Stop Hook、周期性模型调用或全局后台服务。

## Implementation status note

Phase 0–3 的勾选表示源码、合同和合成测试已写入仓库，不代表测试或 CI 已通过。Phase 4 的完整回归、审查与晋级仍未验收；所有候选仍禁止自动写回。

## Acceptance criteria

1. **Evidence correctness**：合成样例能保留 Skill 事件、版本身份、匹配的工具调用/返回、用户纠正及原始定位；任何缺失字段均明确标 unknown/partial。
2. **No false causality**：仅有提及、声明、读取请求、时间邻近或同一命令失败，不会生成“规则导致失败”的确认结论。
3. **Version correctness**：不同 hash/revision 不会被聚合成同一规则版本；历史未知版本不会用当前文件哈希补写。
4. **Independent recurrence**：同一录制副本、重复索引或同一 session 分页不会虚增独立 incident；跨 session 统计可回到每个原始案例。
5. **Safe source review**：SpecMesh 对过期 hash、错误仓库、路径越界、软链接、失效/歧义锚点和生成文件拒绝晋级。
6. **Patch safety**：补丁基于当前 base SHA，明确为 proposal，生成过程不修改目标文件或工作区。
7. **Regression**：至少一个正向合成端到端案例和覆盖上述负向场景的回归通过；原有 SpecMesh 与 TraceMesh 回归不降低标准、不屏蔽失败。
8. **Boundary**：不新增必需服务、数据库、Agent runtime、全局 Hook 或联合发行依赖；ControlMesh 继续以 T3 为执行主体。
9. **Honest delivery**：源代码、测试、远端 main、CI、用户机器安装和真实历史效果分别汇报，不互相替代。

## Non-goals

- 不复制 Cursor continual-learning、advisor、orchestrate 或 thermos 插件。
- 不安装 Cursor 插件，不要求 Cursor 作为唯一宿主。
- 不新增第四个 Mesh、通用 Harness、任务调度器、常驻 daemon、向量数据库或模型服务。
- 不全量扫描历史、不上传私人 transcript、不在解析器中调用模型。
- 不自动改写/覆盖 `SPEC.md`、`AGENTS.md`、`CLAUDE.md`、`SKILL.md`，不自动合并或发布。
- 不把 DSH 个人记忆、TraceMesh 历史案例和 SpecMesh 当前项目事实混为一类。
- 不修改或重打包 SpecMesh v1.3.0 发行内容；若后续确需规范/运行时变更，另行说明版本和验收影响。

## Stop conditions

若实现必须引入第二套记忆库、常驻服务、强制 Hook、全量 transcript 上传，或无法在不伪造历史版本/因果关系的前提下建立证据链，则停止该分支并回到接口设计，不用“闭环完整”作为继续扩张的理由。

本计划获准建立不等于获准立即执行所有跨仓代码改动；各仓实现仍须遵守其自身当前授权和验收边界。
