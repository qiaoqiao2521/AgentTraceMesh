# Progress

## Current

SpecMesh 主计划已建立并写入 AgentTraceMesh 的 specmesh/ 子目录。当前只完成跨仓架构、来源、许可、Tripo 主链约束和验收设计；媒体工作室与 Earth 的生产代码均未修改。

## Done

- 核对 AgentTraceMesh main、SpecMesh 合并副本和原独立 SpecMesh 保留关系。
- 读取媒体工作室最新 main、工作说明、Tripo 精修 Skill、photo-to-3d 门禁、studio_runner、AssetFurnace 和现有 provider。
- 核对 Earth 最新 main、项目约束、Chamonix 雪痕系统和共享 VisualAssetRegistry。
- 固定 TRELLIS Studio v3.20.0、Spellcast3D 1.1.2 与 Grain by Grain 原帖版本/来源，记录能力、资源、许可和未验证边界。
- 明确 Tripo MCP 保持默认生成主链；不新增 Provider、任务队列、资产库或 MCP 配置。

## Remaining

- 读取用户本机 Tripo MCP 的实时工具列表、参数 schema 和输出路径。
- 用一件真实静态 Tripo GLB 验证 TRELLIS Workshop 导入、Reduce Mesh、Sculpt 和导出。
- 验证 Spellcast3D 能否直接导入外部 Tripo GLB，以及分工序批量处理的真实收益。
- 在 Earth r187 建立独立沙地子世界，修复严格帧预算、跨帧扫描方向和深度材质释放。
- 完成真实浏览器、目标设备与跨仓 GLB 交接验收。

## Issues

- 本会话没有可调用的 Tripo MCP server；仓库级配置只显示 Blender/concat，不能据此推断用户全局配置不存在。用户确认的本地 Tripo MCP 将在实际执行环境中读取，当前不猜测 schema。
- TRELLIS Workshop-only 安装选项尚未实测；不下载完整生成权重。
- Spellcast3D 需要至少 8GB 显存及约 103GB 磁盘，当前 4GB 本机不适合完整安装。
- Grain 代码尚未在 Earth 浏览器环境运行；不把源码分析当成 WebGL 验收。

## Next

先在可访问的本地执行环境盘点 Tripo MCP 工具 schema，并从现有素材索引选取一件无骨骼、无 Shape Keys 的静态 Tripo GLB；优先验证 TRELLIS Studio 3.20.0 Workshop 的导入与保 UV 减面。随后做 Spellcast 外部 GLB 兼容性试验，再实施 Earth 独立沙地子世界。每个目标仓库均以执行时最新 main 为基线。
