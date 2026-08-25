# AI_gf_momo 项目级记忆

本文记录当前不可破坏的架构决策、历史教训和禁止恢复的方案。模块入口见 `docs/ARCHITECTURE_INDEX.md`。

## 当前主链：Momo 单次决策 + 薄 Capability Runtime

```text
完整动态上下文
      ↓
reply_publish(action, speech, image_intent?, soul_candidate)
      ├── 前端立即显示 action/speech
      ↓
WorldProjector(fixed_reply + current_world)
      ↓
World 原子提交 + 聊天历史落盘
      ↓
state_ready/done，开放下一轮发送
      ↓
Image Director / Soul / Memory / 日记 / 向量后台执行
```

- Momo 是唯一剧情和角色决定中心，一次输出本轮完整语义决定。
- WorldProjector 是严格事实投影器，不是控制 Agent；它不读取长期记忆、摘要或历史，不重新解释用户请求，也不能改写 action/speech。
- Capability Runtime 根据 manifest 阶段确定性调度，不通过 LLM 做工具选择。
- 回复快速通道和提交屏障必须同时存在：文字立即显示；World 与历史完成前不允许发送下一轮，也不建立消息队列。
- 同一角色前台回合串行到 `state_ready/done`。图片、Soul、Memory、日记、向量等不占用前台锁；同一角色图片任务使用独立锁串行，避免后台进度和结果交叉。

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

- action/speech 一经发布不可修改、补演或撤回。
- action 必须自包含本轮已经完成的服饰或场景事实；承诺、准备、拒绝和将来时不能伪装成已经发生。
- 普通聊天发布后不可跳过 WorldProjector。其输入固定为 action/speech 和当前 World，输出严格 world_project 完整投影或双 null。
- 有服饰变化时返回五槽完整最终投影；无服饰变化为 null。有场景变化时返回完整场景；无场景变化为 null。
- reducer 负责版本、槽位、类别和原子写入，后端不通过关键词或自然语言直接改状态。
- World 投影失败可基于同一固定回复修复一次；不能重新生成回复、猜测变化或悄悄当作无变化。
- World 成功后仍须等待结构化聊天历史落盘。历史是下一轮权威上下文，不是低优先级记忆任务。

开场必须完整建立五槽服饰与场景；转场必须建立新场景。转场服饰以当前 World 为起点：同日连续剧情和简单换地点通常保持；跨日、大时间跨度、活动或地点要求明显变化时可合理换装；不得仅为新鲜感随机更换。

## 生图开关与 Image Director

- 生图开关是服务端全局配置，每轮开始冻结，不存浏览器、不按角色保存。
- Momo 的简短生图判断规则直接写在 `config/agent.md`，由 `image_intent` schema 是否存在决定是否适用；不得增加单独决策卡、运行时提示词拼装或 manifest 提示词映射。Image Director 的全部执行规则收敛于唯一的 `config/image_prompting_agent.md`，只在后台图片调用时读取。
- 关闭时 reply_publish 不含 image_intent，也不会调用 Image Director 或 ComfyUI。World、历史、Soul 和 Memory 继续工作。
- 开启时 Momo 的单次回复直接给出布尔 `image_intent`；不再要求无消费方的 reason，也不增加额外工具往返。
- 用户明确要求观看时，只有角色答应且 action 已实际展示才请求图片。角色拒绝、推迟或仅台词调侃时不请求。新场景、显著可视变化，以及接吻、敏感接触、脱衣裸露、口交、足交、性交、体位变化、插入、高潮、射精与事后状态等新的亲密或色情可视发展请求图片；普通寒暄、日常小动作、语言暗示和重复画面不请求。开场和场景切换在生图开启时必须请求新舞台图片。
- 角色是否答应由 Identity、Soul 和剧情决定，不能用“用户要求即强制生图”的后端规则覆盖角色自主性。
- image_intent 只表示是否交付，不携带原因、镜头或 prompt。World 提交后，后台 Image Director 使用固定回复和冻结 World 生成 render_intent、camera、action；环境不属于导演输出。
- action 必须如实区分进行中和已完成的可视变化。WorldProjector 只提交已完成事实；进行中的动作可以生图，但必须使用尚未改变的冻结 World。普通回合只要 WorldProjector 确认 scene 实际改变，Runtime 就以结构化 `scene_changed` 保证请求图片，不依赖关键词或 Momo 再次判断。
- Image Director 不读取完整对话或长期记忆，不重新决定剧情、World 或是否生图。它会收到受保护人物视觉锚点，按核心事件、完成瞬间、画面重点、镜头和姿势动作的顺序导演单帧，只输出视角、行为、姿势、表情和空间关系。最终 prompt 由后端拼接人物锚点、唯一人数性别、冻结服饰裸露、冻结环境、镜头和动作。
- Image Director 结构化输出保持 2048 tokens，避免推理模型尚未完成 JSON 即被截断。图片失败不回滚回复或 World。

## action、speech、Soul 与记忆

- action 是一个简洁沉浸式动作/状态段；speech 是一个不换行的自然台词字段，不设业务字符上限，可按角色和情境合理发挥。
- soul_candidate 仅在深层自我认知、稳定关系倾向、默认语气、请求总体倾向或底线出现明确稳定证据时提出一句候选。普通开心、生气、调情、分歧和单次请求为 null。
- 非空 candidate 只触发后台 SoulAgent 二次审核。另保留按 `soul_turns_per_refresh` 的低频审计；0 关闭自动周期审核。SoulAgent 大差不差时保持原文，不能因措辞润色刷新。
- Momo 不提交 memory_propose。MemoryAgent 只在手工刷新或达到 `long_term_turns_per_refresh` 时审计；0 关闭自动刷新。周期到达只是检查机会，没有明确长期价值时输出空 operations。
- 长期记忆仅保存稳定身份/长期偏好、持续重要边界与承诺、关键关系或剧情里程碑、多次证据支持的稳定模式。普通闲聊、一次性行为、临时情绪和当前 World 细节不写入。
- Soul 和长期记忆使用独立游标、旧内容哈希与原子替换，不能覆盖用户手工编辑。

## 状态、历史和上下文

- state_snapshot.json 是版本化 World 事实，status.md 是同事务模型投影。服饰五槽和场景三字段契约保持不变，心情不进入 World。
- 新角色和清空后显式 initialized=false，不解释为裸体、空场景或默认服饰。初始模板保存在 profile.initial_scene，编辑模板不改变当前剧情。
- assistant 历史保存 type=reply 的 action/speech，并保留 `[动作]/[台词]` content 投影。旧 type=text/content 只在读取边界兼容。
- Momo System Prompt 缓存 Agent 协议、Identity、Soul；long_term、摘要、近期对话、向量召回和当前 World 每轮动态装配。Identity/Soul 保存后立即失效缓存。
- Momo 主提示词中的简短生图规则计入首步真实上下文估算；Image Director 的执行规则不计入 Momo 上下文。不再为已删除的多步能力链预留固定 3000 tokens。
- 真实系统时间不得进入 Momo、World、MemoryAgent 或 SoulAgent 的剧情语义。

## 已废弃、禁止恢复

- 禁止恢复“World → 生图 → finalize 后才显示文字”的旧 ReAct 主链。
- 禁止恢复 reply_publish 后的 world_commit/world_no_change、skill_load/image_skip、image_request、turn_complete 多步 Momo 续跑。
- 禁止把 World 投影和 action/speech 塞进同一个 JSON，依赖 Momo 自觉维护状态；固定回复后的 WorldProjector 屏障必须保留。
- 禁止让 WorldProjector读取完整长期上下文或重写角色决定。
- 禁止让 Image Director 决定是否生图、改写剧情或重读最新 World。
- 禁止后端关键词生图路由、自由 operations、自然语言直接写状态或失败后猜测状态。
- 禁止为了“即时交互”允许下一轮越过未提交的 World/历史；当前产品不建立消息队列。
- 禁止每轮运行 Soul 或 Memory 反思；禁止 MemoryAgent 读写 Soul。
- 禁止把完整标签表注入提示词。

## 用户数据、配置与验证

- 角色数据只在 `characters/<角色>/`；图片、vector、聊天和状态是用户数据，探针不得污染。
- 清除记录必须持有角色锁、等待后台任务，并在文件操作前后失效图库和聊天缓存；前端只以接口成功为准。
- ComfyUI 配置统一来自全局设置，工作流只从配置根目录读取；同 client_id WebSocket 等待完成后只查一次 history。
- 后端端口唯一来源为 `.env` 的 SERVER_PORT；启动脚本只用根 `.venv`。
- 修改主链后运行 AGENTS.md 中规定的全部相关探针，并检查 git diff --check 与 git status --short。
