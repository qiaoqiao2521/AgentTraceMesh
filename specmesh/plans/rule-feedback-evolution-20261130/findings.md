# Findings

## Repositories and exact baselines

本次只读检查的远端 main：

- SpecMesh: `27461fe40b2d9390bcef78ca113e16a1c0eef103`
- AgentTraceMesh: `8492494b4b43b89bbc122d3ce3272ea70caf0da1`
- ControlMesh: `667f24607d0b64743cfe82e990a9ede7713545e2`

实现前必须重新 fetch；这些 SHA 仅固定本次规划依据。

## SpecMesh findings

1. `SPEC.md` 已有足够的职责边界：§3 按需补齐上下文，要求当前项目文件优先、历史查询限定范围、失败/过时/冲突/覆盖不完整分开处理；§7 已有变化到文档的更新映射；§8 规定任务规划与收尾；故障诊断条款要求保留原症状并用证据区分可证伪假设；Hook 只承担事件输入能确定的轻量检查。
2. 当前规范明确不自动把历史摘要晋升为当前事实。新的反馈链必须保留这条约束，而不是用自动学习覆盖它。
3. `scripts/retrieve_evidence.py` 和 `docs/RETRIEVAL-CONTRACT.md` 已支持显式、只读、精确绑定的历史材料消费。其结果是定位，不是项目事实或当前执行成功；TraceMesh context receipt 不能冒充 native materials。
4. Map v0 已区分 derived code facts 与 reviewed/asserted memory；Area Overlay 对 ambiguous/unresolved/rebind 状态有门禁。规则定位应复用这些地址和门禁，不另造第二张图。
5. `specmesh_port.service.check()`（当前约第 136 行起）检查请求 Git HEAD、选定文件、工作区变化、快照稳定性和关闭材料；它不是通用语义规则质量检测器。
6. `project_state()` 提供有来源的有限项目状态抽取；它不能把 TraceMesh 的历史候选提升为事实。
7. `propose_update()`（当前约第 339 行起）已按 base SHA 生成 unified diff，明确不应用补丁。这是最小安全提议接口的优先复用点。
8. SpecMesh 规范版本为 v1.1.0，独立运行时为 v1.3.0；二者不同。初期应把反馈能力放在可选源码工作流，不混淆或覆盖已发布运行时身份。

## AgentTraceMesh findings

1. `history_core/trace_markers.py` 目前识别：
   - 原生 Skill 工具调用：`invocation_requested`；
   - Agent 显式独立声明：`agent_declared`，可带 path/version/content_hash；
   - Antigravity 规划步骤中的 Skill 文件读取请求：`skill_file_read`；
   - 已知 Learning 指令注入：`context_injected`。
2. 这些事件的文档已明确限制证据含义：请求/声明/文件读取请求不能直接证明 Skill 成功加载或对结果有效；marker 查询也明确 `effect_assessment=not_performed`。
3. 原生 Skill 调用当前通常只有 Skill 名称，缺少当时读取内容的 path/hash。不能用当前磁盘文件补成历史版本。
4. `history_core/problem_compression.py` 已经通过明确匹配的 call ID 提取工具 attempts；同一压缩问题段内，同一可见工具输入出现至少两次结构化失败时会产生 `repeated-failure` context candidate。
5. 该重复失败候选只指出缺少原因/修正证据，不自动重试，也不证明完整命令或根因相同。
6. 关键断点：问题压缩通过 `messages._display_metadata()` 读取索引元数据；当前该白名单只保留 `tool_call_id` 与截断状态，没有把已有 `trace_markers` 传入压缩案例。因此 Skill 使用事件与失败案例尚不能在该层直接关联。
7. 当前压缩器按公开消息窗口与用户消息边界生成候选，保留 index_revision、message_index、text_offset、source capture/coverage 和 partial 原因；它不读取原始记录、不调用模型、不判定任务完成。
8. `history_core/problem_cases.py::save_generated_cases()` 已有重要保护：只更新未编辑的生成草稿，保护人工编辑案例、来源身份变化和更窄证据窗口。反馈候选应复用它，不新建数据库。
9. `omni_markers.py` 与 `marker_review.py` 已能对部分来源做 Skill 触发/漏调观察，但路由规则是固定候选，统计的是观察事件，不评价 Skill 效果。
10. `docs/problem-compression.md` 明确压缩不是常驻监听器，不安装全局 Hook、不启动后台模型；由调用 Agent 在排查、纠正或阶段暂停时显式调用。
11. `docs/memory-plugin.md` 将个人记忆与项目事实、历史压缩/召回分开。不得把规则反馈塞进 DSH Companion Memory。

## ControlMesh findings

ControlMesh README、PROJECT 和架构文档均已明确 T3 Code 为默认产品主体，拥有会话、Agent、工作区、Git、远程访问和恢复；CM 保留透明入口与独立验收。TraceMesh 直接维护历史记忆能力，SpecMesh 保持项目规范。此计划不在 CM 增加调度、记忆代理或回执转发。

## Cursor plugin research: adopt / adapt / reject

- **Adapt — continual-learning**：只借鉴增量处理、减少重复读取和保留稳定用户/工作区知识的意识。拒绝其无证据 bullet 直接写入 AGENTS.md 的晋级方式，以及默认 10 turns/120 minutes 的周期触发作为规范。
- **Adapt — advisor**：借鉴相同错误两次后要求改变调查思路；转化为 TraceMesh 的重复失败候选，不要求固定咨询另一个模型或固定四次调用。
- **Adapt — agent-compatibility**：借鉴启动、验证、文档可靠性分开检查；不引入评分来替代真实验收。
- **Adapt — cli-for-agent**：借鉴非交互、结构化输出、清晰退出码、幂等和 dry-run；按实际命令副作用选择，不把所有 CLI 特性写成强制清单。
- **Reject — orchestrate**：依赖 Cursor SDK/Cloud Agents 的并行执行体系与现有 T3 主体重复。
- **Reject — thermos as a framework**：可以参考正确性/安全性/可维护性审查维度，不搬入固定多 Agent 审查编排。

## Main design gap

现有系统分别有“规则使用记录”和“失败问题案例”，但没有把它们绑定到**当时的规则版本**，也没有从多个独立案例生成可供 SpecMesh 核对的来源绑定修订候选。真正缺的是证据关联和受控晋级，不是另一个记忆库、调度器或周期性总结 Hook。

## Risks that must remain visible

- marker 采集覆盖不完整；没有事件不能证明没有使用。
- Skill 调用、Agent 声明和文件读取请求的证据等级不同。
- 同一工具输入的重复失败可能由环境/权限/网络导致，而非规则问题。
- 相同会话的多份录制、分叉副本、分页和索引修订变化可能虚增或污染统计。
- 脱敏/截断可能改变 call ID；不完整身份不得配对。
- 当前文件哈希不能代表历史时刻的文件哈希。
- 测试通过只证明被执行的场景；未运行的视觉、部署或真实用户工作流仍是 unknown。
