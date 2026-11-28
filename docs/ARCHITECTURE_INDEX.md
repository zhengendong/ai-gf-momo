# AI_gf_momo 架构索引

项目历史决策和禁止恢复的旧方案见 `docs/PROJECT_MEMORY.md`。涉及角色决策、World、生图、历史或公开消息协议时同步更新两份文档与 `AGENTS.md`。

## 系统边界

项目采用“单次 Momo 决策 + 薄 Capability Runtime”。沉浸感来自高质量角色决策、连续 World 和自然分段的回复，不依赖多步 Agent 循环。

普通聊天中，Momo 使用完整动态上下文调用一次 `reply_publish`。前端立即显示冻结的回复正文；剧情状态追踪有效时，WorldProjector 随后只使用固定回复与当前 World 做一次小上下文投影。追踪关闭或等待重建时，不读取、不注入也不更新旧 World，回复后只等待聊天历史和可能的上下文压缩。图片、Soul、长期记忆和日记等工作在提交屏障之后异步执行。

追踪有效时，开场和下一幕是 World-first 特例：先建立严格舞台，重新装配最新 World，再调用 Momo；不再执行回复后的 World 投影。追踪关闭时开场和下一幕都走纯文本；重新开启后进入 `awaiting_rebuild`，直到下一幕从剧情上下文完整重建 World。

## 顶层职责

| 路径 | 职责 |
| --- | --- |
| `backend/agents/momo.py` | 完整上下文角色决策；一次发布 reply、image_intent 与低频 soul_candidate |
| `backend/core/capability_runtime.py` | 执行确定性的 World 提交屏障，并按真实注册表调度后台可选能力，不运行 Agent 循环 |
| `backend/agents/world_projector.py` | 固定回复的小上下文 World 投影；开场/转场 World-first 建立；严格提交边界 |
| `backend/agents/image_director.py` | 后台根据最近 5 轮原始对话、固定回复与冻结 World 生成镜头语义 |
| `backend/core/world.py` | World 校验、版本检查与确定性 reducer |
| `backend/core/runtime.py` | 角色串行锁、回复快速交付、World/历史屏障和后台能力调度 |
| `backend/core/chat_history.py` | 结构化 reply 历史及旧 content 读取边界 |
| `backend/core/turn_revisions.py` | 最新普通回合的滚动检查点、撤销投影与失败恢复 |
| `backend/core/image_job.py` | 冻结并校验 ImageJob |
| `backend/services/prompt_builder.py` | 固定事实与镜头语义的最终 prompt 拼接 |
| `backend/services/image_pipeline.py` | 被动执行冻结 ImageJob |

## 普通回合数据流

```mermaid
flowchart TD
  A["用户消息"] --> B["装配 Identity + Soul + long_term + 摘要 + 历史 + World"]
  B --> C["Momo 一次 reply_publish"]
  C --> D["前端立即显示单条回复气泡"]
  C --> W{"World 追踪有效?"}
  W -->|是| E["WorldProjector：fixed_reply + current_world"]
  E --> F["确定性 reducer 原子提交 World"]
  F --> G["聊天历史落盘"]
  W -->|否| G
  G --> Q{"已完成回合达到压缩阈值?"}
  Q -->|是| R["显示压缩状态；旧摘要 + 最旧完整回合 → 新摘要"]
  Q -->|否| H["state_ready / done；开放下一轮发送"]
  R --> H
  H --> I{"image_intent 或已提交 scene_changed?"}
  I -->|是| J["后台 Image Director → ImageJob → ComfyUI"]
  C --> K{"soul_candidate 非空?"}
  K -->|是| L["提交后后台 SoulAgent 审核"]
  H --> M["按配置周期后台 MemoryAgent"]
```

同一角色前台回合持有 `asyncio.Lock`，直到 World 对账、聊天历史落盘及本轮可能触发的上下文压缩完成。前端在此期间可以让用户提前输入，压缩时明确显示状态，但发送按钮保持不可用，不建立消息队列。Image Director、ComfyUI、Soul、周期记忆、日记和向量写入不占用前台锁；同一角色的后台图片任务单独串行，避免多个图片进度互相覆盖。

## 回复发布契约

生图开启时：

```json
{
  "reply": "她合上书，笑着看向你。\n\n“我们出去走走吧。”",
  "image_intent": true,
  "soul_candidate": null
}
```

- `reply` 为非空字符串，保留正文换行与自然段落。结构化输出预算保持 2048。
- `image_intent` 是只在本轮冻结的生图开关开启时进入 schema 的布尔值，只决定是否交付图片。
- `soul_candidate` 只描述有明确稳定证据的深层变化候选；普通情绪、调情、分歧和单次请求为 `null`。
- WebSocket `reply` 只携带展示字段 `{reply}` 与内部 `turn_id`，不泄露生图或 Soul 等能力决策；`turn_id` 仅供前端识别最新可修订回合，不参与角色语义。
- 最新普通回合的检查点提交后，后端通过 `turn_revision_state` 下发对应用户/角色消息 ID；历史接口同步返回 `latest_revision`。前端只在该用户消息旁展示修订菜单，不根据角色名或新旧消息格式猜测。

## 最新回合删除与重新生成

只允许修订最新一个普通聊天回合。每次普通聊天在提交前捕获一份滚动的回合前检查点，成功提交后绑定同一 `turn_id` 的用户消息与角色回复；新回合覆盖旧检查点，因此不会为全部历史复制 Soul、Long-term 或 World。

- 删除最新一轮：等待该角色后台任务结束并持有角色锁，向永久档案追加可逆撤销控制，随后恢复回合前 World、故事生命周期、Soul、Long-term、长期记忆结构化投影、上下文摘要和各记忆游标；该轮图片历史与确定性向量记录同步撤销。图片文件本身保留，避免不可恢复删除。
- 重新生成：先保存当前完成态，再撤销旧轮并以原用户消息从回合前状态重新运行正常 Momo/World/历史链。新轮成功后旧轮保持撤销；模型、World、历史或压缩任一阶段失败时，旧档案消息、World、Soul、Long-term、摘要和图片记录全部恢复。
- 永久 `chat_archive.jsonl` 仍只追加。删除使用 `archive_control(retract)`，失败恢复使用 `archive_control(reinstate)`；所有上下文、向量和记忆消费者只读取控制投影后的有效消息。
- Soul/Long-term 只有实际发生后台写入时才把新哈希登记为该回合的受管变更。若最新回合后通过设置页手工保存了 Soul 或 Long-term，自动回退拒绝覆盖，避免吞掉用户编辑。
- 开场和下一幕不提供修订按钮；删除中间回合也不支持，因为它们会改变后续所有状态的因果基础。
- 功能上线前已经完成且没有回合前检查点的旧回合不伪装成可修订；任一已有角色完成新的普通回合后即按同一通用协议获得入口。

## Capability Runtime

Capability Runtime 是确定性编排层，不是第二个 Agent。World 与历史属于显式事务屏障，不伪装成通用插件；图片、Soul 和周期记忆计数通过真实注册表按 manifest 的启用条件、阶段和失败策略调度。阶段契约为：

- `pre_reply`：开场/转场等回复前能力。
- `post_reply_commit`：必须完成后才能开放下一轮，目前是 World 和聊天历史。
- `post_commit_async`：图片、Soul、Memory 等失败不阻塞下一轮。
- `autonomous`：为未来自主任务预留，本阶段尚未接入聊天主链。

目前注册表只包含 `image/soul/memory` 三项后台能力。日记、向量写入和上下文压缩属于运行时基础设施，不冒充角色可选能力。新增后台能力必须注册实际 handler 与启用条件，不能只增加无人消费的元数据。

World 有效的正常无图回合最多包含两次模型调用：Momo + WorldProjector，用户只等待 Momo 才看到文字；World 暂停或等待重建的普通回合只有一次 Momo 调用。需要图片时增加后台 Image Director，总计三次，不再出现 skill_load、image_skip、image_request、turn_complete 的多步 Momo 续跑。

## World 投影

`config/settings.json.world_tracking.enabled` 是服务端全局开关。角色级 `memory/story_runtime.json` 将 `story_started` 与 World 的 `initialized` 分开，并记录最后一次有效 World 修订号。关闭后状态为 `paused`；重新开启会递增全局修订号，使已有角色进入 `awaiting_rebuild`。旧快照保留在磁盘但不再提供给 Momo。下一幕重建只继承版本号做并发校验，完整重建五槽服饰与场景后恢复 `active`。

普通聊天 WorldProjector 的输入仅为：

```json
{
  "fixed_reply": "完整回复正文",
  "current_world": {"version": 3, "wardrobe": {}, "scene": {}}
}
```

输出使用严格 `world_project(expected_version, wardrobe, scene)`：

- 无变化时 wardrobe 与 scene 都为 `null`。
- 服饰变化必须输出五槽完整最终投影。
- 场景变化必须输出完整 `story_time/location/visual_environment`。
- `story_time/location` 服务剧情连续性，可按剧情语言表达；`visual_environment` 是直接进入图片提示词的规范字段，每项必须是简洁英文可视短语。工具 Schema、开场/转场与普通投影提示词均声明该契约，reducer 在提交边界拒绝中文环境，交由同一个 World 调用在一次修复机会内改正。
- 只投影正文叙述的已完成持久事实。开始、正在、解扣或承诺中的变化不算完成。姿势、表情、手持物和短暂接触不进入 World。
- 参数或版本错误使用同一固定回复修复一次；不重新装配对话、不改写回复、不猜测状态。

开场必须完整建立五槽与场景。转场必须建立新场景；当前服饰是起点，同一连续时段和简单换地点通常保持，跨日、大时间跨度或活动需求明确时可合理重建完整穿着。回复交付前建立失败会恢复回合开始快照。

## 生图能力

`config/settings.json.image_generation.enabled` 是全局服务端配置并在回合开始冻结。

- Momo 的生图决策规则直接位于 `config/agent.md`；schema 有 `image_intent` 时才生效。Image Director 的完整执行规则只位于 `config/image_prompting_agent.md`，不再拆分、拼装或注入 Momo 热路径。
- 关闭自动生图：`reply_publish` schema 不含 `image_intent`，不启动 Image Director 或 ComfyUI；World、历史、Soul 和 Memory 正常运行。World 追踪处于 `paused/awaiting_rebuild` 时，即使自动生图偏好保持开启，生图也暂停且 schema 不含 `image_intent`。
- 开启：Momo 根据主提示词在单次回复中输出布尔 `image_intent`。新场景、用户要求且角色实际展示、显著可视变化以及新的亲密或色情动作/接触/体位/阶段发展请求图片；拒绝、推迟、仅语言暗示、重复画面和普通聊天不请求。开场和场景切换必须请求新舞台图片。
- 开场或转场即使 Momo 保守地返回 `image_intent=false`，也不为此增加模型修复调用；已提交 World 的结构化 `scene_changed` 是最终保证。
- 角色有权拒绝用户请求；后端不得使用关键词、正则或固定路由代替 Momo 的完整语义判断。

前端聊天区与设置页共享 App 中同一份服务端状态；不再通过浏览器自定义事件同步。读取失败保持“未知/不可操作”，不得显示成已开启。界面统一称为“自动生图”，关闭只影响新回合自动创建图片，不禁用已有图片的手动重新生成。

设置窗口读取 `/api/settings` 成功后，必须把服务端 `image_generation.enabled` 和 `world_tracking.enabled` 回传给 App 的共享状态，使主界面首次读取失败后可以恢复；设置读取使用有界超时，不得永久停留在加载态。Momo、World 或历史阶段失败只发送回合错误与 `done`，不得伪造 `image_status=error` 污染图片能力状态；真实图片失败只由图片流水线报告。

历史图库使用 `/api/image/history?page=&page_size=` 服务端分页，按最新图片优先返回总数、当前页和总页数。前端每页固定请求 12 张，在固定尺寸图库中单独渲染当前页，内容区允许正常滚动；切换角色、清除记录或收到新图片时回到第一页。未提供 `page` 的旧 `limit` 调用保持兼容。

World 提交和历史落盘后即可开放下一轮。若 `image_intent=true`，或 WorldProjector 通过结构化投影确认普通回合的场景实际改变，后台 Image Director 读取最近 5 轮已完成原始对话、固定回复正文、创建时冻结的 World 和受保护人物视觉锚点，输出 `render_intent + camera/action`。最近对话不摘要、不分类，只为模型补充动作、姿势和交互连续性；人物外貌、衣物、裸露、地点和环境仍由后端从人物锚点与冻结 World 拼接。图片失败只报告图片错误，不回滚回复或 World。

## Soul、长期记忆与上下文

Momo System Prompt 缓存 Agent 协议、Identity 和 Soul；long_term、摘要、窗口对话、向量召回和 World 每轮动态装配。Identity/Soul 手工保存后立即失效缓存。

Soul 即时审核只由非空 soul_candidate 触发，另按 `soul_turns_per_refresh` 做低频周期审计；普通情绪不刷新。`memory.long_term_memory_enabled` 是 Long-term 总开关：关闭时不装入 Momo 或 Soul、不计数也不执行手工/自动 MemoryAgent，磁盘文件和复核游标保留；重新开启从永久档案断点分批补录。开启时 MemoryAgent 只在手工刷新、断点补录或达到 `long_term_turns_per_refresh` 时审计新增对话，没有长期价值时输出空 operations。`long_term.md` 保持四栏 Markdown：用户喜好、与用户的关系、重要事件、事实与约定。

聊天历史属于提交屏障；日记、向量索引和周期刷新在 `state_ready/done` 后调度。上下文压缩读取设置中的触发轮数与保留轮数，在回复、World 和历史提交后执行：达到用户配置的触发轮数时，把最旧完整回合与旧摘要滚动合并，保留用户配置的最近轮数全文，完成后才开放下一轮。摘要是事实型剧情交接记录，固定维护关键剧情、关键认知、未完成事项和摘要边界状态；Long-term 开启时作为去重参考但不替代摘要。开场与下一幕各算一轮，未完成消息不计数。旧 `compress_at` 和 `context.max_tokens` 都只在读取边界丢弃，不参与当前协议、请求放行或压缩决策。

向量记忆由服务端全局 `memory.vector_memory_enabled` 控制，新安装默认关闭。关闭会在召回、同步索引和存储实例构造入口短路并清空进程缓存；磁盘索引和断点游标原样保留。重新开启后读取永久档案中游标之后的回合，以确定性 ID 幂等 upsert 分批补录，成功后原子推进 `vector_indexed_through_fingerprint`。旧 `vector_recall_enabled` 仅在配置读取边界迁移，不进入规范输出。

每个角色的 `memory/chat_archive.jsonl` 是只追加永久聊天档案；`chat_history.json` 仅保留最近 1000 条消息服务前端与热路径。回复、开场、转场及图片由后端统一提交，回复正文存于 `content`。历史接口读取旧拆分回复时合并为单条正文并去除重复台词，旧角色首次启动从当时仍保留的热历史引导初始档案。设置页显示档案消息数以及向量/Long-term 后台补录状态。

## 设置界面

设置界面是独立的响应式模态工作区，不再作为底部抽屉挤压聊天区域。桌面端使用左侧分类导航与右侧滚动内容，移动端使用全屏布局；一级入口收敛为通用、角色与玩家、记忆、生图、模型与接口。通用卡片、能力开关和保存反馈分别由 `frontend/src/components/settings/SettingsCard.vue` 与 `SettingsSwitch.vue` 等复用组件承载。

设置数据按首次打开和当前分类按需加载。通用设置直接配置“达到多少完整回合开始压缩”和“压缩后保留多少完整回合”，两项必须为整数且保留数小于触发数，前后端均拒绝非法组合而不得静默修正。布尔能力开关保存失败必须恢复服务端原状态；组合设置和角色文档使用各自明确的保存按钮。成功、失败与后台复核结果显示为页面内反馈，不使用浏览器警告弹窗，也不得在接口失败时显示已保存。

“剧情状态追踪”位于通用设置。右侧服饰/场景面板只在当前角色 World 为 `active` 时渲染；暂停或等待重建时完全隐藏并让出空间。聊天顶部显示运行中、已关闭、待重建或未构建；下一幕面板根据状态明确说明纯文本推进或重建行为。自动生图开关在聊天栏与设置页均可独立保存。偏好开启且 World 暂停或等待重建时，聊天栏同时显示开启与暂停原因。

WebSocket 在连接、切换角色及每轮历史/压缩提交后发送 `context_progress`，包含当前完整回合数、触发轮数、保留轮数和剩余轮数。Momo 在真实 `messages + tools` 组装完成、模型请求发出前立即发送并保存 `context_usage.used_tokens`；状态栏显示“对话 当前/触发轮数 · 上下文 xK”。token 估算只负责让用户了解最近一次实际请求大小，不设置上限，也不参与自动压缩。

连接或切换角色时若发现迁移前存量历史已经达到阈值，Runtime 必须在角色前台锁内立即执行一次超限维护：发送阻塞式 `context_compression`，滚动提交摘要与游标，再刷新进度并发送非阻塞 `state_ready`。这条迁移/追赶路径与正常回合后的压缩共用同一执行器，不能长期显示“等待压缩”却不推进。

## 状态、配置与验证

`state_snapshot.json` 是版本化事实源，`status.md` 是同事务模型投影。服饰使用 upper/lower/legwear/footwear/accessories，场景使用 story_time/location/visual_environment；其中只有英文 `visual_environment` 进入生图提示词。心情不进入 World。真实系统时间不进入剧情语义。

角色数据只位于 `characters/<角色>/`；图片、向量、聊天和运行状态不得被探针污染。测试脚本退出临时目录前必须等待所属后台任务结束；角色列表只接纳同时具有 `profile.json` 与 `identity.md` 的合法目录。ComfyUI、工作流和模型来自全局配置，后端端口唯一来源为根 `.env` 的 `SERVER_PORT`。

主链改动运行 AGENTS.md 中列出的全部离线探针；其中 `world_tracking_toggle_probe.py` 覆盖纯文本暂停、重新开启待重建及下一幕恢复，`backend_smoke.py` 需要本地 ComfyUI。
