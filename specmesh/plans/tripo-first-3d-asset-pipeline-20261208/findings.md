# 核查事实与上游证据

## 当前基线

- AgentTraceMesh main：40b031b18da19c4d195420b40cf12dc98e6d57f4。SpecMesh 的规范源码已位于本仓库 specmesh/；依据 docs/mesh-integration.md，后续统一开发写入该副本，原独立 qiaoqiao2521/specmesh 仓库及其历史保留，不在本任务删除或双写。
- 媒体工作室 main：0afe121d544d7d08f84d836c88a721efc5f1b067。
- Earth main：b3e6b078f2bcc0cd248e21bd3046a003eebc0fbe。
- TRELLIS Studio：v3.20.0，发布于 2026-12-08，提交 e8bcc7f0142d18fb546a2414ed3d7e5a0d26a32c。
- Spellcast3D：main 6c1b0d459256246fbfe5bcc0e300b5bb398fa4b4；最新 release 标记为 1.1.2。

## 现有 Tripo MCP 与媒体工作室生产链

已读取媒体工作室的 AGENTS/PROJECT、Blender 工作说明、三维白模 README、PIPELINE_GATES_SPEC、AI 3D 精修 Skill、studio_runner.py、provider registry、AssetFurnace route 和 rig-motion-trials README。

- 当前 Skill 已将 photo-to-3d 定义为 Tripo / Hunyuan / Rodin 等外部生模后的静态网格生产工作流。studio_runner.py 的 photo-to-3d ingest 会区分 2D 输入与现有 3D 网格，并生成 photo_to_3d_manifest；它负责组装、检查、渲染、合成和评审，不等于 Tripo MCP 服务本身。
- Skill 中已记录的 Tripo 操作包括 tripo_split_image、tripo_generate_multiview_images、multiview_to_model、tripo_segment_model、tripo_complete_model、tripo_smart_low_poly_model、tripo_remesh_model。此列表是仓库文档中可核对的工具名，不保证等于用户本机当前 MCP 的完整工具列表；执行时必须重新读取本机 schema。
- Gate 0.25 是图像抠图与附件保留；Gate 0.5 是四视图空间关系人工审查。Stage A 要求先生成 texture=false 白模并人工审形，禁止在错模上直接硬调材质。
- 现有 Tripo v3.5 detailed（文档约 480 万面）明确禁止内联 generate_parts=true；顺序为整模白模验收后，再独立调用 tripo_segment_model / tripo_complete_model。分件仍失败时，降级到 Blender 连通岛/空间切分与 build123d B 类件替换；实时场景轻量化走 tripo_smart_low_poly_model / tripo_remesh_model。
- src/server/providers/triposgProvider.ts 注册的 triposg-colab 是另一条 TripoSG 开源模型 Colab 路径，不是 Tripo MCP。不得把二者合并命名或用其替代用户现有 MCP。
- AssetFurnace 已有 vendor/core、Game-ready add-on、REST route 和前端入口；rig-motion-trials 也已有独立固定版本试用层。新工作必须先查这些现有能力，不能再造同类工具。
- 当前仓库内 .codex/config.toml 的项目级 MCP 项仅列 Blender 与 concat；这不证明用户全局/其他宿主没有 Tripo MCP。当前 ChatGPT 工具会话没有可调用的 Tripo MCP server。用户明确说明本机已有该流程，因此本计划把它视为既有外部依赖，待实际本地执行时读取其真实 schema；本轮没有调用 Tripo、没有生成模型、没有变更 MCP 配置。

相关媒体工作室文件：
- skills/ai-3d-figure-refinement/SKILL.md
- blender/tools/photo-to-3d/PIPELINE_GATES_SPEC.md
- blender/tools/photo-to-3d/README.md
- blender/tools/workflow/studio_runner.py
- src/server/providers/triposgProvider.ts
- src/server/providers/index.ts
- src/server/routes/assetfurnace.ts
- tools/rig-motion-trials/README.md
- .codex/config.toml 与 .mcp.json

## TRELLIS Studio：v3.20.0 的真实增量与边界

上游：[仓库](https://github.com/yoslo59/TRELLIS-Studio) · [v3.20.0 Release](https://github.com/yoslo59/TRELLIS-Studio/releases/tag/v3.20.0) · [固定提交](https://github.com/yoslo59/TRELLIS-Studio/tree/e8bcc7f0142d18fb546a2414ed3d7e5a0d26a32c) · [3.20.0 说明](https://github.com/yoslo59/TRELLIS-Studio/blob/e8bcc7f0142d18fb546a2414ed3d7e5a0d26a32c/docs/RELEASE_3.20.0.md)

- Studio 自身代码 MIT；第三方代码、模型、纹理和动作资产仍各自保留许可证。不能把主仓库 MIT 推广成所有模型均可商用。
- v3.20.0 新增 Prepare → Reduce Mesh：对已导入的兼容静态 GLB 创建关联副本，不覆盖原件；保留兼容 UV 和内嵌材质贴图。限制为未压缩 GLB、单一 indexed triangle surface、单一静态网格、无 armature，最多 1600 万顶点/三角面、768 MiB；实现使用 Blender Decimate，工作进程要求至少 6 GiB 可用系统内存。它不保证水密拓扑、绑骨就绪或 Texture Projection 兼容。
- v3.19 起的 Sculpt Workshop 仍有独立限制：单一静态 indexed triangle primitive，最多 220 万顶点和 220 万三角面、256 MiB；拒绝 skin、animation、morph target。它不增删面，保留索引与 UV，适合局部形状修整，不是分件、补洞、重拓扑或重新烘焙工具。
- v3.20.0 的 Hi3D / UltraTex 生成是另一条重型路径。完整安装文档验证的 GPU 级别为 RTX 4070 Ti 12GB，建议 16GB+，32GB RAM 和约 80 GiB 空闲磁盘；模型文件另需约 20.6 GiB。不能按 4GB 本机可运行处理。
- Workshop 与模型生成组件分离，但实际安装是否能完全跳过所有生成权重仍需核对安装选项；未确认前不下载。
- TRELLIS Studio 有独立 REST API 和 MCP bridge。MCP bridge 默认使用 loopback；当前 MCP 工具文档包含导入、任务、LOD、游戏/打印副本、绑骨、动画和导出等操作，但没有确认到 v3.20 Reduce Mesh 的专用 MCP 工具。首轮应走 GUI/已文档化 REST 路径，不注册第二个 MCP 服务。

## Spellcast3D：批量价值与限制

上游：[仓库](https://github.com/IgorAherne/Spellcast3d) · [固定提交](https://github.com/IgorAherne/Spellcast3d/tree/6c1b0d459256246fbfe5bcc0e300b5bb398fa4b4) · [开发者说明](https://github.com/IgorAherne/Spellcast3d/blob/6c1b0d459256246fbfe5bcc0e300b5bb398fa4b4/DEVELOPERS.md)

- 1.1.2 的核心价值是按 Images → 3D → Retopo → Projection 分工序处理多件资产，每个模型/工具在一个阶段内复用，减少模型反复加载；这是批量阶段调度收益，不等于它能自动接管 Tripo MCP 任务。
- README 声明最低 NVIDIA 8GB VRAM、16GB RAM、约 103GB 空闲磁盘；首次安装会下载多个工具和模型，耗时较长。当前本机 4GB 显存不适合完整安装，未启动下载。
- 应用代码 AGPL-3.0；组件另有许可。TriFlow 的 ADPNCL 1.0 明确为非商业，Hi3D/Qwen/图像模型等也有各自条款；商用资产必须按实际选用的每个组件审核。
- README 明确展示的是图片/角色表进入 3D 的工作流；尚无证据证明任意外部 Tripo GLB 能直接进入其 Retopo / Projection 阶段。必须先做一个文件的导入兼容性试验，不能将其描述为已经能处理 Tripo 产物。
- 适合保持为独立批量支线，以文件和现有 Studio ingest 交接；不得把 AGPL 源码复制进媒体工作室，也不得自动下载模型或切换默认生成引擎。

## Grain by Grain：核心实现、真实缺陷和适配边界

原帖：[Three.js Discourse #98628](https://discourse.threejs.org/t/grain-by-grain-a-first-person-sand-digging-game-a-height-field-sand-in-a-float-texture/98628)（作者 zoomygames，2026-12-07）。作者明确说明作品由 Claude 辅助开发，并在公开两份 TypeScript 核心代码时写明“Use it however you like (MIT)”。

- 公开代码仅为 SandField（CPU 高度网格、dig/add/settle）和 SandView（单网格、RGBA Float DataTexture、MeshStandardMaterial shader patch、customDepthMaterial、局部 update range）。完整游戏关卡、道具、第一人称控制、原作素材并未作为同一许可源码包提供。
- 典型首个场景为 30×30 m、12.5 cm 网格（241×241）；最大示例约 50×50 m、16 cm 网格。沙土使用 top/base 高度场、8 邻域、34° 安息角近似，非颗粒级物理。
- 明确的帧预算缺陷：settle() 只在 p > 0 时检查 area > budget；第一遍 p=0 仍扫描整个 active rectangle。最大示例约 313×313、约 9.8 万格，超过 60,000 的默认预算仍会整块处理。社区回复还指出，若跨帧切断一遍扫描并过早翻转方向，可能造成堆积方向偏差或停顿。修复必须用跨帧游标和整遍方向锁定，而非简单增加一次 if。
- SandView.dispose() 释放 geometry、主 material 和 DataTexture，但挂在 mesh.customDepthMaterial 的深度材质未见释放；适配时补充资源释放测试。
- Float RGBA DataTexture 与 vertex shader texelFetch 是原方案的关键。原帖回复指出旧手机可能更适合 half-float 或 16-bit packed height；应按实际 WebGL2、顶点纹理和设备能力测试，不预先承诺移动端表现。
- 高度场只能表达单值表面，无法真实表示洞穴、悬挑和多层遮挡。Tripo 生成的复杂埋藏物必须经过高度场兼容性判断，必要时使用简化代理或独立显露材质。
- 该代码适合以 MIT 来源声明接入 Earth 原生子世界；不适合当成完整原作仓库导入现有 open-demos，因为没有完整游戏源码和构建入口。

## 目标仓库现有架构

### 媒体工作室

- 当前 photo-to-3d ingest 能接收既有静态 GLB/OBJ/BLEND，建立作业 manifest，再进入现有组装、检查和交付阶段。
- AssetFurnace、几何审计、混合精模、纹理烘焙、打印 STL、角色骨骼/动作等已有工具覆盖大量后处理需求。TRELLIS 只补足可验证的静态局部编辑和保 UV 减面；Spellcast 只验证批量分工序价值。
- Tripo MCP 不应被包装为新的 Provider/Job Queue；现有 TripoSG Colab provider 也不得被错误复用为 Tripo MCP。
- 新工具输出应回到现有 ingest/manifest/asset index，不能新增平行资产库。

### Earth

- 当前 Earth 使用 Three.js r187；Grain 原帖为 r186，适配差异需要实际浏览器测试。
- Earth 已有 Chamonix GPU 雪痕变形和独立子世界生命周期。AGENTS 明确保护 subworlds/chamonix-ski 内部物理与渲染；沙地应新建独立体验，不覆盖滑雪。
- VisualAssetRegistry 已管理共享模型/纹理加载与释放。沙地只自行释放其 DataTexture、几何和材质，不释放从共享注册表借用的纹理。
- Earth 的 open-demos 构建要求完整上游版本、来源记录和 lifecycle bridge；Grain 只有两份核心代码，因此更合适作为原生模块并明确来源，而非伪装为完整原作导入。

## 待实证事项

1. 用户本机 Tripo MCP 当前工具列表、schema、输出路径及真实版本尚未在本会话中读取。
2. TRELLIS Studio Workshop-only 是否可在不下载生成权重的情况下完成导入和 Reduce Mesh，尚未实际安装。
3. TRELLIS Reduce Mesh 对实际 Tripo 多网格/多材质 GLB 的兼容性尚未实测；当前限制要求单一静态网格。
4. Spellcast3D 是否接受外部 Tripo GLB 尚未实测。
5. Grain 核心代码尚未在 Earth r187 下构建或运行；手机/4GB 显卡性能没有实测。
6. Tripo GLB 到沙土 base 高度场的几何栅格化、复杂物体显露效果尚未验证。

## 关键来源

- [TRELLIS Studio v3.20.0](https://github.com/yoslo59/TRELLIS-Studio/releases/tag/v3.20.0)
- [TRELLIS Studio 3.20.0 固定提交](https://github.com/yoslo59/TRELLIS-Studio/tree/e8bcc7f0142d18fb546a2414ed3d7e5a0d26a32c)
- [TRELLIS Sculpt Workshop](https://github.com/yoslo59/TRELLIS-Studio/blob/e8bcc7f0142d18fb546a2414ed3d7e5a0d26a32c/docs/SCULPT_WORKSHOP.md)
- [TRELLIS MCP 说明](https://github.com/yoslo59/TRELLIS-Studio/blob/e8bcc7f0142d18fb546a2414ed3d7e5a0d26a32c/docs/MCP.md)
- [Spellcast3D 1.1.2 固定提交](https://github.com/IgorAherne/Spellcast3d/tree/6c1b0d459256246fbfe5bcc0e300b5bb398fa4b4)
- [Grain by Grain 原帖及 MIT 声明](https://discourse.threejs.org/t/grain-by-grain-a-first-person-sand-digging-game-a-height-field-sand-in-a-float-texture/98628)
- [媒体工作室 Tripo 生产门禁](https://github.com/qiaoqiao2521/muqiao-media-studio/blob/0afe121d544d7d08f84d836c88a721efc5f1b067/blender/tools/photo-to-3d/PIPELINE_GATES_SPEC.md)
- [媒体工作室 photo-to-3d README](https://github.com/qiaoqiao2521/muqiao-media-studio/blob/0afe121d544d7d08f84d836c88a721efc5f1b067/blender/tools/photo-to-3d/README.md)
- [Earth 项目约束](https://github.com/qiaoqiao2521/earth/blob/b3e6b078f2bcc0cd248e21bd3046a003eebc0fbe/AGENTS.md)
- [Earth VisualAssetRegistry](https://github.com/qiaoqiao2521/earth/blob/b3e6b078f2bcc0cd248e21bd3046a003eebc0fbe/src/assets/VisualAssetRegistry.ts)
