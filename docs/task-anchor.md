# 任务主旨锚定：防止 TraceMesh 上下文漂移

2026-12-06 用户指出 TraceMesh 有时忘记主旨。借鉴 [Gravitas](https://github.com/udaysharmadev/Gravitas/tree/e371192402101c693a559453df489673cf0a453f) 的任务契约、范围和逐条验收，以及 [ICM Architect](https://github.com/RinDig/icm-architect/tree/8bc2f5610d3843b3ffa31a142effe6b6337fef3c) 的陌生 Agent 走查。独立实现，不导入两套 runtime、数据库或目录模板。

## 何时使用

多阶段、跨会话、收到关键纠正或多次跑偏的任务。普通简单任务不要求额外建档。契约为操作者显式提供的本地 JSON；与现有 plans/<task>/ 同处或保存在私有工作目录，不扫描历史、不自动创建存储。原话/来源必须由操作者选择核对，摘要和召回不是用户授权。

示例 task.json（虚构）：

```json
{
  "task_id": "editor-layout",
  "goal": "修复图片排版",
  "source": {"ref": "current-user-message:1", "quote": "修复图片排版，不改入口"},
  "constraints": ["不改入口"],
  "allowed_write_scope": ["src/editor", "tests/editor.py"],
  "criteria": {"layout": "排版不变", "export": "真实导出"}
}
```

```sh
python3 -m history_core contract seal --input task.json > anchor.json
python3 -m history_core contract show --contract anchor.json
python3 -m history_core contract step --contract anchor.json --input step.json
python3 -m history_core contract finish --contract anchor.json --input result.json
```

step.json 需要 anchor_digest、goal（原锚定主旨）、criterion_ids（相关验收项）、action（本次动作与理由）、write_paths（明确计划写入的仓库相对路径，读取不填）。退出码 1 表示偏离、旧契约或路径超范围，不应继续；2 表示输入错误。语义偏移仍需 Agent 对照原话，重复主旨并不证明行动正确。

收到用户明确纠正后，写 amendment.json，包含 previous_digest、correction（ref/quote）、task（新完整契约，原 task_id/source 不变），执行：

```sh
python3 -m history_core contract amend --contract anchor.json --input amendment.json > anchor-next.json
```

核对后由宿主显式选择新版；不原地重定向输入文件、不自动覆盖。旧步骤摘要不能沿用，原始请求与所有显式纠正保留。摘要不是签名或权限认证。

result.json 需要 anchor_digest 与 criteria 对象；每项格式为 {"status":"pass|fail|unknown|blocked","evidence":["当前证据定位"]}。缺失、非 pass、无证据的项均阻止 review_ready。review_ready 只代表申报齐全，仍须利用现有 Mesh review 与实际测试核验代码修订、证据真实性及画面。不得冒充自动验收。

## 与现有接续合并

既有 `python3 -m history_core --source ... --source-path ... handoff SESSION --task-contract anchor.json` 可选择当前锚点；当前目标、原始请求、纠正、约束、范围、验收项置于历史内容之前。输出沿用脱敏，显示的摘要不可当作可执行的完整契约，原始文件留在本机。旧 handoff 不带该参数时保持兼容。不得用历史案例覆盖锚点；需要上下文时继续复用 context gap。

## ICM 走查（借鉴，不迁仓）

让无历史上下文的独立 Agent 仅读锚点、PROJECT.md、当期计划和明确的证据链接，回答：原始需求、后续纠正、不可改范围、未验收项、下一步的最小行动、去哪里核对；逐项与当前契约对照。先走查，再接续；失败只修路由、证据或任务说明，不重构整套仓库。不能把模型自报通过当作独立验证。

## 边界

本模块是显式本地 CLI 与 handoff 入口，不是 Gravitas 原生 hook，不拦截宿主工具、不会自动判定语义、不会认证用户、不会执行验证器或访问私人历史。真实 AGY/Codex 跨会话、故意引入目标漂移的独立走查与人工交付验证仍待执行。测试：`python3 -m unittest discover -s tests -p test_task_anchor.py`。

## 2026-12-07 主动守护扩展

[任务守护](task-guard.md) 复用本契约，新增可选 Codex/Claude 原生钩子、实际 Git 净变化审查、逐路径及纠正/约束的独立审阅包与过期检查。旧 CLI 保持兼容。上面所述原始 v1 模块仍是申报检查；新模块不会变成强制执行网关或自动语义判断器。
