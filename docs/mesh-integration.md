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
