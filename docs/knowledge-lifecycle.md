# 知识生命周期与实际复用统计

## 目的与边界

借鉴 Orbital 对稳定记忆条目、可见归档和知识资产管理的设计思想，独立实现 TraceMesh 的工程问题案例生命周期。保持 MIT，不复制 Orbital GPL 代码。不是对 DSH 私人记忆文件或 SpecMesh 项目事实的自动改写。当前任务仍由宿主维护。

## 生命周期

沿用已有 problem-cases/<ID>.json。新保存案例记录创建时间；旧案例没有创建依据时显示未知。首次维护时写入元数据，不需要批量迁移。已有案例 ID、正文及证据引用保留。

- 活跃：可正常召回；置顶仅作为匹配程度相同时的排序优先项，不强行注入上下文。
- 置顶：阻止自动草稿覆盖，必须先取消置顶才可归档或替代。
- 归档：保留原 JSON 和证据，默认召回排除，可手动恢复。
- 替代：显式指向当前活跃的本地后继案例，旧条目不删除。后继关系是作者判断，不是自动语义合并。
- 不按时间、Token、低召回率自动删除或归档；人工编写说明和原有草稿保护继续生效。普通保存保留系统维护的生命周期与复用记录；已归档案例需先恢复才能修改正文。元数据异常时显式报错，不静默清空。

内容修订为规范化公开案例内容的 SHA-256，不包含生命周期计数；维护或计数不改变内容修订。当前文件修订保护页面上的并发变更，沿用现有文件写入前检查和原子替换，不宣称对外部不配合写入者实现文件系统 CAS。此机制不是历史正文版本库，旧内容修订用于识别，正文修订保存仍使用用户现有版本管理/备份。

入口为工作台、项目资产 → 知识生命周期（/knowledge）。亦可执行：

    python3 -m history_core knowledge lifecycle CASE_ID pin --reason '人工确认保护'
    python3 -m history_core knowledge lifecycle CASE_ID unpin --reason '允许维护'
    python3 -m history_core knowledge lifecycle CASE_ID archive --reason '不再适用'
    python3 -m history_core knowledge lifecycle CASE_ID restore --reason '重新适用'
    python3 -m history_core knowledge lifecycle CASE_ID supersede --successor NEW_CASE_ID --reason '后继依据'

与原有 cases/recall 一样，通过顶层 --directory 指定已有案例目录；Web 沿用 --case-dir。所有生命周期操作均为显式本地写入。

## 复用统计如何获得

用宿主已有的稳定不含敏感信息的任务 ID（每个真实任务一个，不为每次重试重新创建）启用追踪：

    python3 -m history_core recall --query '当前问题' --track-task task-20261205-01
    python3 -m history_core context --request request.json --retrieve --track-task task-20261205-01

也可显式读取一次已交付的 recall/context JSON：

    python3 -m history_core knowledge observe --task-id task-20261205-01 --receipt receipt.json

从返回的 case_revision 取得修订，再记录真实发生的阶段：

    python3 -m history_core knowledge record CASE_ID reviewed --task-id task-20261205-01 --revision REV --evidence 'session:ID#12'
    python3 -m history_core knowledge record CASE_ID applied --task-id task-20261205-01 --revision REV --evidence 'commit:SHA/path'
    python3 -m history_core knowledge record CASE_ID validated --task-id task-20261205-01 --revision REV --evidence 'test:report/path'

reviewed 后也可报告 rejected；applied 后也可报告 failed。未验证不要填 validated；证据必须为简短真实定位，避免放入整个对话、凭据或私人数据。没有 offer 不能直接报告采用；不能跳过审阅或冲突覆盖已记录结论。重复阶段、相同证据无重复计数，旧内容修订不能冒充本次采用。已经采用的旧修订可在后来补报验证结果。调用方负责核实这些定位，系统不打开引用，不自行宣称结果真实。

统计单元为 task ID 的哈希、案例 ID、案例内容修订。重复回执不重复计数；同一任务用不同修订是不同机会。旧回执无修订、示例案例、直接未追踪的历史检索不计入统计，并提示未覆盖。默认 recall/context 保持只读；显式 --track-task 不要求运行服务，不上传信息。

    python3 -m history_core knowledge stats
    python3 -m history_core knowledge stats --project '/exact/project/path'

## 指标

- 审阅率：审阅 / 召回提供。
- 实际采用率：采用 / 召回提供；审阅后采用率：采用 / 审阅。
- 采用后报告验证通过率：验证通过 / 采用；未报告不计失败。
- 任务采用率：至少采用一个案例的任务 / 至少提供一个已追踪案例的任务。
- 这些都是显式追踪样本的指标，不是全部 AI 任务的命中率、独立验收准确率或因果收益。无分母显示未知。Token 节约需要独立对照实验，不能从本指标推导。

案例正文和元数据位于已有文件，最多 128 条生命周期转换及 256 个任务-修订机会，满额拒绝新写入，不滚动删除历史。统计最多 1000 个本地案例、32 MiB；单案例限制 2 MiB；达到边界与错误均显式标注，当前不自动跨目录聚合。未记录不等于未复用。数据量超过上限后应设计可审计扩展，不把样本比率伪装为全量指标。

API：GET /api/reuse/knowledge?project=...（只读）；POST /api/reuse/knowledge-lifecycle（case_id、action、reason、expected_revision；替代时 successor）。写入需真实回环连接及现有同源 JSON 检查。演示 Web 沿用隔离案例目录。

## 验收建议

用合成任务演练召回、审阅、采用、验证以及重复回执；归档后默认召回排除、恢复后可再次命中；核对原始案例证据未改变。真实收益以实际宿主任务的带引用报告与外部验收为准。不要把合成测试、语法检查或提交成功视为真实生产任务复用效果。
