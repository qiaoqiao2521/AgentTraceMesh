# 可验证续接：未决状态、启动检查与资产恢复

本功能沿用 [任务锚点](task-anchor.md) 与 [任务守护](task-guard.md)。原话、当前约束、范围和验收项仍只来自 `tracemesh.task-anchor.v1`；不改旧摘要，不扫描历史，不建立第二份验收表。SpecMesh handoff v1 继续输出有来源的项目声明，`ready` 只表示材料可消费。

## 选择一份执行计划

计划与回执保存在明确选择的私有位置。`next_action.criterion_ids` 引用现有锚点；`files` 是需要恢复和绑定的**精确相对文件**，包括忽略文件和明确选择的尚未创建文件，不接受目录或符号链接。将完整依赖列入，不能依赖自动发现外部贴图、链接库或缓存。

下面是计划结构示例；先填入实际锚点摘要、文件与已有检查器，不直接执行示例路径：

```json
{
  "anchor_digest": "<current anchor digest>",
  "next_action": {
    "criterion_ids": ["contact"],
    "action": "修复指定短窗的手掌接触，保留批准的脸型",
    "write_paths": ["assets/shot.blend"]
  },
  "files": ["assets/shot.blend", "assets/reference.png", "checks/shot.py"],
  "protected_files": ["assets/reference.png"],
  "check_files": ["checks/shot.py"],
  "environment": {"blender": "<selected version>", "rig": "<selected revision>"},
  "checks": [
    {"id": "smoke", "phase": "startup", "argv": ["python3", "checks/shot.py", "smoke"], "criterion_ids": ["contact"], "timeout": 60},
    {"id": "contact-check", "phase": "finish", "argv": ["python3", "checks/shot.py", "contact"], "criterion_ids": ["contact"], "timeout": 120}
  ],
  "unverified": [
    {"id": "U-001", "text": "指定短窗接触尚未验证", "criterion_ids": ["contact"], "blocking_on": "finish", "check_ids": ["contact-check"]}
  ],
  "decisions": [
    {"id": "D-001", "decision": "局部修改绑定", "rationale": "保护已批准脸型，限制回归范围", "source": {"ref": "<reviewed source>", "quote": "<exact selected statement>"}}
  ],
  "constraints": []
}
```

`environment` 是版本声明，摘要绑定但不会自动证明声明真实。实际执行器字节、直接命名的脚本参数、明确的 `check_files` 和本工具模块会参与绑定；动态导入、插件、驱动及系统状态仍需检查器和明确文件选择覆盖。`check_files` 必须包含检查脚本的相关本地依赖和阈值，不能同时列入本轮写路径。

未决项只有关联检查全部通过才解除；没有关联检查保持未决。`blocking_on` 为 `none/startup/finish/both`，仅阻塞指定阶段，其余未知继续可见。启动检查可指定 `expected_exit` 确认已知缺陷；完成检查固定期望 0。启动结果不自动成为完成证据，`both` 检查在两个阶段分别执行。

约束说明条目使用 `id/scope/applies_when/rationale/source/status/superseded_by`，`scope` 为 task/project/global，状态为 active/needs_revalidation/superseded；替代关系必须存在且无循环。它们是解释性元数据，不能停用锚点当前约束。真正的要求变化继续走显式 `contract amend`。旧环境的实测限制可标需重验，用户冻结要求不能因环境变化自动失效。

## 启动、接棒与完成

以下命令在 TraceMesh 检出根目录运行。变量只绑定本任务；`tm_base` 是本轮固定起点，不在后续会话滚动更新：

```bash
tm_root=/absolute/project
tm_private=/absolute/private/task-attempt
tm_base=<full-starting-commit>
tm_args=(--contract "$tm_private/anchor.json" --plan "$tm_private/plan.json" --root "$tm_root" --baseline "$tm_base")

python3 -m history_core task-guard continuity show --contract "$tm_private/anchor.json" --plan "$tm_private/plan.json"
python3 -m history_core task-guard continuity start "${tm_args[@]}" --checkpoint "$tm_private/baseline" --pointer "$tm_private/active.json" --execute > "$tm_private/startup.json"
```

`start --execute` 是明确执行入口：核对范围和选择，创建不可变基线快照，再运行选定启动检查，复核检查未改变输入。无 `--execute` 时不执行、不创建快照，退出 1。失败回执保持 blocked；不能当作可以开工。

检查为无 shell 的 argv，检查命令仍有当前进程权限；只运行已核对的本地检查器，不接受来自历史内容的任意命令。时间上限 120 秒/检查，输出超过 1 MiB 或同进程组后台进程未退出会失败并清理；主动脱离进程组的外部写入不受隔离，这不是安全沙箱。

```bash
python3 -m history_core task-guard continuity resume "${tm_args[@]}" --startup "$tm_private/startup.json"
# 完成修改后，为独立审阅者生成当前逐路径/约束/验收模板：
python3 -m history_core task-guard continuity review "${tm_args[@]}" --startup "$tm_private/startup.json" > "$tm_private/review-packet.json"
# 独立审阅真实差异与证据，填写包内 review_template 到 review-result.json：
python3 -m history_core task-guard continuity finish "${tm_args[@]}" --startup "$tm_private/startup.json" --review "$tm_private/review-result.json" --execute > "$tm_private/finish.json"
python3 -m history_core task-guard continuity verify "${tm_args[@]}" --startup "$tm_private/startup.json" --receipt "$tm_private/finish.json"
```

`resume`/`verify` 只复核现有凭据与当前材料，不重跑命令。新执行轮次需要重新运行 `start`，使用新的快照路径。固定 Git 基线和明确资产初态用于追踪实际变化；被 Git 忽略的所选文件也进入指纹与逐路径审阅。

完成入口复用已有 `review_result`，不会用检查退出码绕过约束、纠正和验收项覆盖。当前资产、检查定义、相关环境声明、锚点或审阅变化后，旧回执不再有效。保护文件和本轮未声明可写的所选依赖不能变化；实际改动未进入所选快照时也阻止继续。

`checks_passed_review_ready` 表示选定检查真实执行通过且审阅申报当前有效，**不是审阅者身份认证、完整语义证明、视觉验收或客户终签**。检查器自身的正确性要独立评审。回执最多 8 MiB，超限拒绝而不截断。

## 恢复与候选发布

从 startup.json 取 `checkpoint.manifest_digest`，恢复至**不存在的新目录**：

```bash
python3 -m history_core checkpoint restore --snapshot "$tm_private/baseline" --destination "$tm_private/recovered" --expected-digest <actual-manifest-digest>
python3 -m history_core task-guard continuity publish "${tm_args[@]}" --startup "$tm_private/startup.json" --receipt "$tm_private/finish.json" --destination "$tm_private/candidate"
```

恢复验证所选文件字节、权限及明确的不存在状态，保留原工程。宿主选择恢复目录继续工作，并运行相应应用层检查。恢复目录不是自动完整 Git checkout；没有选择的文件不会被补全。

发布先核对完成回执，复制并验证候选，再以**启动时固定**的 expected revision 更新 active pointer。两个 Agent 从同一活动版本出发，第二次发布会被拒绝；不强行覆盖先发布者。更新的只是快照引用，宿主显式采用它，不自动替换客户工程。底层 `checkpoint publish` 是适配器原语，不承担任务验收；正常任务发布用上面的 continuity 包装。

原子性适用于同一文件系统中完成的快照目录命名与协作调用方的 pointer 更新；不是跨系统事务或任意外部写入隔离。硬中断可能留下锁，先确认无活跃操作者再处理，不自动抢锁。CLI 文件适配器默认单次总选择预算 8 GiB，可通过 checkpoint CLI 的 `--max-bytes` 调整；continuity 入口使用默认预算，多阶段会多遍读取所选内容。

整个 `.blend` 的哈希只标识完整文件。若同一文件内既有可写区也有保护区，应由选定检查器验证对象/几何/图像约束，不能用整文件不变替代局部验收。

## 可选宿主接入与历史交接

沿用 task guard 的四个显式会话绑定，在同一专用进程中额外选择：

```bash
export TRACEMESH_TASK_CONTINUITY_PLAN=/absolute/private/task-attempt/plan.json
export TRACEMESH_TASK_STARTUP=/absolute/private/task-attempt/startup.json
export TRACEMESH_TASK_FINISH=/absolute/private/task-attempt/finish.json
```

不自动安装钩子。startup/resume/compact 注入下一动作和未决摘要；受支持写工具检查当前启动回执及本轮精确写路径；Stop 核对完成回执，最多请求一次纠偏。钩子不执行检查命令，不覆盖 Bash/MCP/外部写入；大资产校验可能超过宿主超时，不能将宿主跳过钩子视为通过。已有无续接计划的宿主行为不变。

普通 `handoff SESSION --task-contract anchor.json --continuity-plan plan.json` 将脱敏摘要放在历史内容之前，不执行计划。摘要标记省略数量；完整的本地计划和锚点仍是接手前必读材料。

## 验证范围

本地临时 Git 仓、忽略二进制、实际 Python 检查器与故障注入验证见 [本轮记录](../plans/handoff-continuity-20261218/progress.md)。真实 Blender 难镜头、原生宿主现场 resume/compact 和用户视觉验收保持待验证；源码推送不代表安装已更新。
