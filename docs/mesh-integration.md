# Mesh 合仓：项目理解与历史证据闭环

2026-12-05 用户要求直接合并 SpecMesh 与 AgentTraceMesh。保留现有 AgentTraceMesh 主仓与工作台，完整纳入 SpecMesh 源码至 `specmesh/`。源快照：[`cb6495e6f84042fc01cccab42e9a70dd6fe363d5`](https://github.com/qiaoqiao2521/specmesh/commit/cb6495e6f84042fc01cccab42e9a70dd6fe363d5)，原树 `f271417f3c3da2dd3238ded28027412e827ecbb7`（139 文件）。首次迁移保持原树字节与权限，不删除原仓、旧标签、旧安装或本地历史。以后统一开发；旧仓退役需另行确认。

## 统一入口（源码候选）

```sh
python3 -B mesh.py --root /absolute/project --output /tmp/project-mesh
python3 -B mesh.py --root /absolute/project --output /tmp/project-mesh-history --with-history
```

打开输出目录 index.html。架构图、源码链接、历史文件足迹、会话原文入口、检查证据各自保留来源。默认不读取历史；显式 --with-history 才从现有 Omni 索引按完整工作目录 ID 匹配。可选 --history-data-dir 选择已有索引位置。--focus / --base-ref / --results 复用 Architecture Explorer。不会执行项目检查或自动写回记忆。历史原文仍由本机 8787 工作台读取；没有当前 CWD 记录时显示不可用，不尝试同名仓库或远程路径。

## 闭环及边界

当前源码/项目规范 → Map 架构图 → 精确路径历史证据 → 原需求/纠正/问题案例 → 当前代码及真实检查 → 人工确认后更新项目规范或经验。统一视图为前三步提供可执行入口和后续跳转；验收交接、案例管理和项目规范写入继续由已有独立接口负责，尚未形成自动化写回闭环。历史足迹不是当前事实或验收。新入口不会启动 Agent、扫描私有历史（除非显式选择）、迁移 SQLite、运行目标仓库代码或发起模型请求。只用于可信本地检出，报告需私有保管；不公开架构或历史定位。

## 兼容与后续

- 原 app.py、history_core、cchv、插件数据路径与现有 CLI 不变。
- SpecMesh 的规范、模板、运行时与原始发布/验收记录保持原身份；嵌套目录的独立仓测试应在隔离检出中运行，不能把 monorepo 根当作旧仓根。
- 本轮只读报告关联路径，不等价于业务流程理解；后续扩展多语言调用/数据流、面向功能的解释、双向证据入口和复用/验收闭环。禁止自动晋升历史声明为当前事实。
- 不宣称已发布新统一安装包，也不宣称在真实私人历史上验收。

## 第二阶段：静态流程阅读与人工审阅回写

`mesh.py` 生成 `flows.html`，附带机器可读 `mesh.json.analysis`。沿用 Map 的 code:// 路径及文件哈希，不生成第二套持久索引。Python 用标准库 AST；JS/TS/JSX/TSX 用可选、由操作者安装的 TypeScript AST。可通过 `--typescript /path/to/typescript/lib/typescript.js` 指定，常见全局 tsc 路径可自动发现。解析目标源码字符串，不读取 tsconfig、不运行项目脚本或目标模块。不自动安装任何依赖。覆盖不足、解析错误、符号重复、外部/动态调用与扫描预算明确展示。

函数级 UI 支持筛选、上下游静态候选跳转、参数/赋值/返回形态、源行号、文件级历史入口。Python 路由声明与 JS/TS fetch 的字面路径和 HTTP 方法相同且唯一时提供候选边，不能证明框架路由实际匹配。说明文字来自当前 README/PROJECT/架构文档摘录与维护者声明；不是模型自动证明的业务语义。数据形态不是完整污点/跨过程数据流，动态执行、运行时调用与用户体验仍需验证。

人工闭环：先通过现有历史/问题案例界面找回依据，使用独立验证获得真实结果；将审阅确认的判断写到本地 note.md，并明确当前项目内证据文件。生成可审阅候选，确认哈希后才写一处：

```sh
python3 -B mesh_review.py prepare --root /absolute/project --report /tmp/project-mesh/mesh.json \
  --title '已审阅的设计判断' --note-file /tmp/note.md --evidence src/app.py \
  --mode document --target docs/DECISIONS.md --proposal /tmp/review.json
# 阅读 review.json 中的 preview.patch 和证据，再把实际 confirmation 哈希填入：
python3 -B mesh_review.py apply --root /absolute/project --proposal /tmp/review.json --confirm ACTUAL_HASH
```

也可选择 `--mode case --case-dir /absolute/private/cases`（prepare/apply 均显式指定相同目录），复用现有 problem_cases.save_case 创建新案例，不覆盖既有案例，不创建新数据库；后续召回与生命周期沿用 history_core knowledge。文档与案例是两个独立写入选择，不承诺跨文件事务。候选绑定当前 Map 指纹、Git 修订、工作树状态、精确根路径、证据字节与目标预览。改变源码、证据或预览则拒绝回写；旧报告需重建。回写后重新观察源码并返回新指纹；重新生成报告仍显式执行 mesh.py。确认哈希不是签名，不证明谁审阅过；当前实现不执行验证命令、不将人写的判断冒充独立验收。只在可信本地工作树操作，不支持与外部写入者并发修改的绝对事务保证。报告和候选含项目及历史定位，必须私有保存。

待真实验证：陌生仓与自身仓的浏览器体验、跨语言静态候选准确率、真实 Agent 历史联接、实际项目测试证据到回写再召回。此前的提交/导入一致性不等于这些验收。

补充：流程页会自动生成有界入口候选及处理链，明确静态边、源码行号与返回形态；没有运行轨迹时不能断言真实业务路径。资产工作台给出本地报告入口，不由 Web 代替操作者扫描文件系统。

已有实际验证记录时，在 prepare 与 apply 同时追加 `--results /path/to/status.json`。回放复用 SpecMesh 的检查绑定和 stale/unknown/fail/pass 判断，验证记录的文件哈希与状态也绑定审阅提案；任何变化都拒绝使用旧提案。实际验证仍由明确授权的测试执行者完成，回放既不执行命令也不证明外部验收。
