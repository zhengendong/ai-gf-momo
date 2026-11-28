# AI_gf_momo 项目级记忆

本文记录当前不可破坏的架构决策、历史教训和禁止恢复的方案。模块入口见 `docs/ARCHITECTURE_INDEX.md`。

## 当前主链：Momo 单次决策 + 薄 Capability Runtime

```text
完整动态上下文
      ↓
reply_publish(reply, image_intent?, soul_candidate)
      ├── 前端立即显示 回复正文
      ↓
World 有效：WorldProjector(fixed_reply + current_world) → World 原子提交
World 暂停：跳过 World
      ↓
聊天历史落盘
      ↓
达到配置轮数时：旧摘要 + 最旧完整回合滚动压缩
      ↓
state_ready/done，开放下一轮发送
      ↓
Image Director / Soul / Memory / 日记 / 向量后台执行
```

- Momo 是唯一剧情和角色决定中心，一次输出本轮完整语义决定。
- WorldProjector 是严格事实投影器，不是控制 Agent；它不读取长期记忆、摘要或历史，不重新解释用户请求，也不能改写 回复正文。
- World 与历史是显式事务屏障；图片、Soul 和周期记忆计数由真实 Capability Registry 根据 manifest 的启用条件与阶段确定性调度，不通过 LLM 做工具选择。日记、向量和上下文压缩仍是运行时基础设施。
- 回复快速通道和提交屏障必须同时存在：文字立即显示；World 与历史完成前不允许发送下一轮，也不建立消息队列。
- 同一角色前台回合串行到 `state_ready/done`；若达到轮次阈值，本轮上下文压缩属于释放前的维护屏障。图片、Soul、周期 Memory、日记、向量等不占用前台锁；同一角色图片任务使用独立锁串行，避免后台进度和结果交叉。
- 最新回合修订入口由后端检查点权威驱动：历史接口返回 `latest_revision`，检查点提交或失效后通过 `turn_revision_state` 同步。前端只能把入口挂到后端指定的最新用户消息，不得按角色、`reply/text` 类型或自行寻找最后一条消息推测可用性。
- World 连续性是可选前台能力。全局关闭后，普通聊天只保留 Momo、历史和可能的上下文压缩，不读取或更新旧 World；重新开启不会复盘关闭期间对话，而是在当前角色下一幕完整重建后恢复。

开场和下一幕保持 World-first：

```text
完整剧情上下文 → world_project 建立舞台 → 原子提交 → 重新装配最新 World
                                                        ↓
                                      reply_publish → 历史提交屏障
```

## 为什么不再使用回复后的多步 Agent 工具链

上一版在 reply_publish 后沿用同一供应商 assistant/tool 链，依次要求 world_commit/world_no_change、skill_load/image_skip、image_request、turn_complete。它保证了单一控制 Agent，但把高度可预测的工作流包装成多次模型规划：

- 无图普通回合通常需要四次 Momo 模型调用。
- 需要图片时，连同 Image Director 通常需要六次。
- 文字虽然已经显示，前端仍被 World 之外的生图决策和 turn_complete 长时间锁住。
- CapabilityRegistry 每次只暴露下一状态工具，实际仍是固定状态机，Agent 规划没有带来相称灵活性。

当前架构保留角色自主判断和可插拔能力，但把流程控制交给确定性 Runtime：无图回合只调用 Momo 与 WorldProjector；图片只增加后台 Image Director。未来真正开放式、自主、多步任务应使用独立 TaskAgent，不进入聊天热路径。

## 回复与 World

- `story_started` 与 World `initialized` 是两个不同概念。前者位于角色的 `memory/story_runtime.json` 并决定是否需要故事开场；后者只表示结构化 World 是否建立。纯文本开场必须把故事标记为已开始，不能导致下一轮重复开场。
- World 追踪状态为 `uninitialized/active/paused/awaiting_rebuild`。关闭保留旧快照但禁止把它装入 Momo；重新开启通过全局修订号使旧快照失效，普通聊天继续纯文本，下一幕完整重建后才恢复 `active`。

- 回复正文 在一个已提交回合版本内不可被后台能力修改或补演；用户显式操作最新普通回合时，可以通过事务撤销整个旧版本并提交新版本，不能原地改写旧消息。
- 回复正文必须自包含本轮已经完成的服饰或场景事实；承诺、准备、拒绝和将来时不能伪装成已经发生。
- 普通聊天发布后不可跳过 WorldProjector。其输入固定为 回复正文 和当前 World，输出严格 world_project 完整投影或双 null。
- 有服饰变化时返回五槽完整最终投影；无服饰变化为 null。有场景变化时返回完整场景；无场景变化为 null。
- 场景中的 `story_time/location` 只负责剧情连续性，可按剧情语言表达；`visual_environment` 会被 Prompt Builder 原样拼入图片提示词，因此必须在 World 生成源头输出简洁英文可视短语。该要求同时存在于建立/投影提示、工具 Schema 和 reducer 提交校验，不能依赖 Image Director 或 Prompt Builder 事后翻译。
- reducer 负责版本、槽位、类别和原子写入，后端不通过关键词或自然语言直接改状态。
- World 投影失败可基于同一固定回复修复一次；不能重新生成回复、猜测变化或悄悄当作无变化。
- World 成功后仍须等待结构化聊天历史落盘。历史是下一轮权威上下文，不是低优先级记忆任务。

开场必须完整建立五槽服饰与场景；转场必须建立新场景。转场服饰以当前 World 为起点：同日连续剧情和简单换地点通常保持；跨日、大时间跨度、活动或地点要求明显变化时可合理换装；不得仅为新鲜感随机更换。

## 生图开关与 Image Director

- 生图开关是服务端全局配置，每轮开始冻结，不存浏览器、不按角色保存。World 暂停或等待重建时仍可修改开关，实际自动生图按本轮 World 是否有效决定。
- 聊天区与设置页共享同一前端状态并以服务端返回为准，不使用浏览器自定义事件互相同步；读取失败时保持未知，不假装默认开启。界面语义是“自动生图”，已有图片的手动重新生成不受该开关影响。
- 设置窗口成功读取全局配置后必须反向修复 App 中的自动生图共享状态，不能丢弃 `image_generation` 后继续依赖一次失败的首次读取；设置请求必须有超时并可在再次打开时重试。非图片阶段的回合失败不得发送 `image_status=error`，图片错误状态只属于真实 Image Director/ComfyUI 流水线。
- Momo 的简短生图判断规则直接写在 `config/agent.md`，由 `image_intent` schema 是否存在决定是否适用；不得增加单独决策卡、运行时提示词拼装或 manifest 提示词映射。Image Director 的全部执行规则收敛于唯一的 `config/image_prompting_agent.md`，只在后台图片调用时读取。
- 关闭时 reply_publish 不含 image_intent，也不会调用 Image Director 或 ComfyUI。World、历史、Soul 和 Memory 继续工作。
- 开启时 Momo 的单次回复直接给出布尔 `image_intent`；不再要求无消费方的 reason，也不增加额外工具往返。
- 用户明确要求观看时，只有角色答应且正文已实际展示才请求图片。角色拒绝、推迟或仅台词调侃时不请求。新场景、显著可视变化，以及接吻、敏感接触、脱衣裸露、口交、足交、性交、体位变化、插入、高潮、射精与事后状态等新的亲密或色情可视发展请求图片；普通寒暄、日常小动作、语言暗示和重复画面不请求。开场和场景切换在生图开启时必须请求新舞台图片。
- 开场或转场的 `image_intent=false` 不属于格式错误，不得浪费一次 Momo 修复调用；Runtime 以已提交 World 的 `scene_changed` 确定性兜底。
- 角色是否答应由 Identity、Soul 和剧情决定，不能用“用户要求即强制生图”的后端规则覆盖角色自主性。
- image_intent 只表示是否交付，不携带原因、镜头或 prompt。World 提交且历史落盘后，后台 Image Director 使用最近 5 轮已完成原始对话、固定回复和冻结 World 生成 render_intent、camera、action；环境不属于导演输出。
- action 必须如实区分进行中和已完成的可视变化。WorldProjector 只提交已完成事实；进行中的动作可以生图，但必须使用尚未改变的冻结 World。普通回合只要 WorldProjector 确认 scene 实际改变，Runtime 就以结构化 `scene_changed` 保证请求图片，不依赖关键词或 Momo 再次判断。
- Image Director 不读取完整对话或长期记忆，只直接接收最近 5 轮已完成原始对话，不做摘要、关键词路由或内容类型提取。它结合这些对话、固定回复、冻结 World 和受保护人物视觉锚点自行理解动作姿势连续性，但不重新决定剧情、World 或是否生图。最终 prompt 由后端拼接人物锚点、唯一人数性别、冻结服饰裸露、冻结环境、镜头和动作。
- Image Director 结构化输出保持 2048 tokens，避免推理模型尚未完成 JSON 即被截断。图片失败不回滚回复或 World。

## 回复、Soul 与记忆

- `reply` 是单个非空字符串，动作与台词按叙事需要自然分段。前端在单个气泡中显示原正文与换行。
- soul_candidate 仅在深层自我认知、稳定关系倾向、默认语气、请求总体倾向或底线出现明确稳定证据时提出一句候选。普通开心、生气、调情、分歧和单次请求为 null。
- 非空 candidate 只触发后台 SoulAgent 二次审核。另保留按 `soul_turns_per_refresh` 的低频审计；0 关闭自动周期审核。SoulAgent 大差不差时保持原文，不能因措辞润色刷新。
- Momo 不提交 memory_propose。`memory.long_term_memory_enabled` 是 Long-term 总开关；关闭后 Momo/Soul 不读取、自动计数和手工/周期 MemoryAgent 全部短路，文件和复核游标保留；重新开启从永久聊天档案断点分批补录关闭期间历史。开启时 MemoryAgent 只在手工刷新、断点补录或达到 `long_term_turns_per_refresh` 时审计；0 关闭周期刷新但不阻止显式恢复补录。周期到达只是检查机会，没有明确长期价值时输出空 operations。
- 长期记忆保持简单 Markdown，只分“用户喜好、与用户的关系、重要事件、事实与约定”四类并保存少量长期结论。普通闲聊、一次性行为、临时情绪和当前 World 细节不写入。
- Soul 和长期记忆使用独立游标、旧内容哈希与原子替换，不能覆盖用户手工编辑。
- 向量记忆是可选的历史细节增强能力，由全局 `memory.vector_memory_enabled` 统一控制，新安装默认关闭。关闭必须停止召回和同步并释放实例缓存，但不得删除磁盘索引或推进断点游标。重新开启从永久档案游标后以确定性 ID 幂等补录，成功后才推进游标；旧随机 ID 索引首次迁移时锚定档案末尾，避免重复写入。

## 状态、历史和上下文

- state_snapshot.json 是版本化 World 事实，status.md 是同事务模型投影。服饰五槽和场景三字段契约保持不变，心情不进入 World。
- 新角色和清空后显式 initialized=false，不解释为裸体、空场景或默认服饰。初始模板保存在 profile.initial_scene，编辑模板不改变当前剧情。
- assistant 历史保存 `type=reply` 与正文 `content`。旧拆分字段在历史展示与模型上下文的读取边界合并，保留原档案和消息标识。
- 每个角色新增只追加的 `memory/chat_archive.jsonl` 作为永久权威档案；原 `chat_history.json` 继续作为最近 1000 条消息热窗口。旧角色只能从升级时仍保留的热窗口引导档案，已经被旧上限裁掉的内容无法恢复。向量和 Long-term 均以永久档案与各自游标断点消费，关闭能力不得推进游标。
- 最新普通回合使用唯一 `turn_id` 和一份有界滚动检查点支持删除/重新生成。检查点只保留该轮开始前的 World、故事运行状态、Soul、Long-term、摘要及记忆游标；新回合覆盖旧检查点，不保存无限版本。永久档案通过追加 retract/reinstate 控制表达有效性，不物理改写旧行。删除同步撤销该轮图片历史和确定性向量；重新生成失败必须恢复旧回复及全部检查点状态。手工编辑后的 Soul/Long-term 不允许被自动回退覆盖。
- Momo System Prompt 缓存 Agent 协议、Identity、Soul；long_term、摘要、近期对话、向量召回和当前 World 每轮动态装配。Identity/Soul 保存后立即失效缓存。
- Momo 主提示词中的简短生图规则计入首步真实上下文估算；Image Director 的执行规则不计入 Momo 上下文。不再为已删除的多步能力链预留固定 3000 tokens。
- 对话摘要按完成回合滚动维护，不按 token 比例触发。它不是第二份 Long-term，而是事实型剧情交接记录，固定维护已发生的关键剧情、关键认知与信息、未完成事项和摘要边界状态；Long-term 开启时仅供去重，关闭时摘要仍独立保留连续性。`context.history_turns_before_compression` 决定何时压缩，`context.history_turns_to_keep` 决定保留最近多少轮全文；两者都读取用户保存的原值，不存在业务层固定上限。开场和下一幕各算一轮。压缩发生在回复、World、历史提交后，前端显示阻塞状态且允许继续输入但不能发送。失败保留完整历史，下次达到条件时重试。旧 `compress_at` 与 `context.max_tokens` 均在读取边界丢弃，不进入当前设置协议、请求放行或压缩决策。
- World 有效时，摘要避免重复当前服饰和场景；World 暂停或等待重建时，摘要边界必须保留继续纯文本剧情所需的时间、地点、显著穿着和持续场面状态，不能再假设这些事实可从 World 读取。
- 前端状态栏的压缩进度来自服务端 `context_progress`，显示当前完整回合/触发回合及剩余轮数；旁边的上下文 xK 来自最近一次 Momo 真实请求在模型调用前测得并持久化的 `context_usage`。两者完全独立，token 大小只展示，不能冒充压缩进度、门槛或上限。
- 旧历史可能在启用轮次策略时已经超过阈值。连接或切换到该角色时必须在角色锁内执行一次阻塞式追赶压缩，并向前端发送压缩阶段；不得等一个可能永远不会发生的新回合才处理，也不得长期停留在 `当前轮数 > 触发轮数`。
- 真实系统时间不得进入 Momo、World、MemoryAgent 或 SoulAgent 的剧情语义。

## 已废弃、禁止恢复

- 禁止恢复“World → 生图 → finalize 后才显示文字”的旧 ReAct 主链。
- 禁止恢复 reply_publish 后的 world_commit/world_no_change、skill_load/image_skip、image_request、turn_complete 多步 Momo 续跑。
- 禁止把 World 投影和 回复正文 塞进同一个 JSON，依赖 Momo 自觉维护状态；固定回复后的 WorldProjector 屏障必须保留。
- 禁止让 WorldProjector读取完整长期上下文或重写角色决定。
- 禁止让 Image Director 决定是否生图、改写剧情或重读最新 World。
- 禁止后端关键词生图路由、自由 operations、自然语言直接写状态或失败后猜测状态。
- 禁止为了“即时交互”允许下一轮越过未提交的 World/历史；当前产品不建立消息队列。
- 禁止每轮运行 Soul 或 Memory 反思；禁止 MemoryAgent 读写 Soul。
- 禁止把完整标签表注入提示词。

## 用户数据、配置与验证

- 角色数据只在 `characters/<角色>/`；图片、vector、聊天和状态是用户数据，探针不得污染。
- 探针必须在恢复 `settings.base_dir` 前等待其按角色登记的后台任务完成；角色枚举必须忽略缺少 `profile.json` 或 `identity.md` 的残缺目录，不能再把 `probe` 运行残留展示成角色。
- 清除记录必须持有角色锁、等待后台任务，并在文件操作前后失效图库和聊天缓存；前端只以接口成功为准。
- 历史图库必须使用服务端分页并显示服务端总数，不能把全部图片一次加载进固定画布；新图片、角色切换和清除记录后回到第一页。`/api/image/history` 未传 `page` 时继续兼容旧 `limit` 读取。
- ComfyUI 配置统一来自全局设置，工作流只从配置根目录读取；同 client_id WebSocket 等待完成后只查一次 history。
- 设置界面采用不挤压聊天区的响应式模态工作区，分类固定为通用、角色与玩家、记忆、生图、模型与接口。分类数据按需加载，能力开关失败回滚，所有成功或错误都在设置窗口内反馈；禁止恢复底部低高度抽屉、重复保存按钮和 `alert()` 驱动的设置交互。
- 后端端口唯一来源为 `.env` 的 SERVER_PORT；启动脚本只用根 `.venv`。
- 修改主链后运行 AGENTS.md 中规定的全部相关探针，并检查 git diff --check 与 git status --short。
