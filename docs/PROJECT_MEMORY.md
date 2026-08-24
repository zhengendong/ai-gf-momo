# AI_gf_momo 项目级记忆

本文记录当前不可随意破坏的架构决策、历史教训和禁止恢复的方案。模块入口见 `docs/ARCHITECTURE_INDEX.md`。

## 当前主链：单一 Momo + Capability Runtime

```text
完整动态上下文 → reply_publish(action, speech, soul_candidate) → 前端立即显示
                         ↓ 同一 assistant/tool 原生链
                world_commit | world_no_change
                         ↓
       skill_load(image_generation) | image_skip
                         ↓（已加载）
                   image_request
                         ↓
                     turn_complete
                         ↓
              图片、Soul、Memory 后台执行
```

- Momo 是唯一控制型 Agent。`reply_publish` 不是回合终点，而是拥有快速通道的第一个能力。
- 回复发布后必须保留供应商返回的完整 assistant 消息、tool_call_id 和原生 tool result，再动态注册后续能力。不得另起第二个控制 Agent 重新解释剧情。
- 已发布 action/speech 冻结。工具只能落实客观状态或创建可选任务，不能改写、补演或撤回回复。
- 普通聊天 action 是一个简洁动作/状态段，最多 160 字；speech 是一个自然台词字段、不得换行，但没有业务字符上限，可以合理发挥多个句子。工具输出预算保持 2048，不能为追求短回复降到容易截断 JSON 的水平。
- 前端收到 `reply` 后立即显示文字，同时保留明确的阶段转圈。World 对账完成并 `turn_complete` 后发送 `state_ready/done`，图片和记忆等后台状态可继续更新。
- 同一角色前台回合串行，直到 World 对账、turn_complete 和聊天历史落盘，确保下一轮读取已提交 World 与上一轮文本；Image Director、ComfyUI、Soul 和记忆审核不占用角色前台锁。

开场和下一幕保留 World-first 特例：

```text
完整剧情上下文 → world_project 建立舞台 → 原子提交 → 重新装配最新 World
                                                        ↓
                     reply_publish → Capability Runtime（World 义务已完成）
```

该特例解决未初始化服饰和明确转场不能靠回复后反推的问题。开场必须完整建立五槽与场景；转场必须建立新场景。回复交付前失败时恢复原快照。

## World 对账决策

- 普通聊天发布回复后，Capability Runtime 首先只注册 `world_commit/world_no_change`，形成不可跳过的 `world_reconciliation` 义务。
- 回复明确完成穿脱换装或故事时间、地点、可视环境变化时调用 `world_commit`；没有持久变化必须调用 `world_no_change`，不能靠省略工具表示不变。
- `world_commit` 使用严格完整投影、`expected_version` 和 `additionalProperties=false`；确定性 reducer 再校验服饰类别、槽位、版本并原子写入 `state_snapshot.json/status.md`。
- 工具错误作为 Observation 返回同一个 Momo，由它改参数或改用正确工具。后端不猜意图，不解析回复文本 JSON，不恢复自由 operations 小语言。
- World 提交失败不会改写已显示回复；能力循环不能安全完成时不写本轮历史、不启动新图片，并向前端明确报告。
- `persist_context=false` 直接结束，不改 World、不写历史、不创建图片。

这一方案取代“独立 World Projector 在第二轮重新解释固定回复”。保留快速文字的同时，把 World 是否变化和严格参数交回同一个 Momo，消除了第二语义中心；确定性 reducer 仍是最终事实边界。

## 全局生图能力开关

- `config/settings.json.image_generation.enabled` 是服务端全局持久配置，不属于角色数据、World 或浏览器偏好；缺失时默认启用。
- 每轮开始读取并冻结，回合中修改只影响后续回合。
- 关闭时 Capability Runtime 根本不注册生图决策或请求工具；World、历史、Memory 和 Soul 正常运行，已创建的后台 ImageJob 不取消。
- 开启时 World 对账后必须在 `skill_load(image_generation)` 与 `image_skip(reason)` 之间显式选择；完成前不开放 `turn_complete`。明确观看请求只有在角色已经答应且固定 action 实际展示时才加载；拒绝、推迟、仅台词调侃时跳过。角色主动完成有意义服饰/场景变化，或亲密、色情剧情出现新的可视发展时应加载；普通寒暄、仅语言暗示和无新增画面时跳过。不得用关键词或固定路由代替 Momo。
- Skill 加载结果把完整指令注入同一原生工具链，并只开放 `image_request`。`image_request` 只有 `state_version/reason`，不包含镜头或提示词。提示词仍由 World 更新后的后台 Image Director 专门生成。

## Image Director 与提示词

- Image Director 只在安全完成回合已请求图片后运行，读取固定 action/speech 和创建时冻结的 World，输出 `render_intent + camera/action/environment`。
- 它不读取完整对话和长期记忆，不重新决定剧情、是否生图或 World；失败不回滚回复与 World，只取消该图片。
- Image Director 的原生工具调用使用 2048 输出预算，不能降至易截断推理和 JSON 参数的 800–1000。图片后台失败必须通过 `image_status.message` 返回安全的阶段说明，原始供应商错误只记后端日志。
- ImageJob 携带冻结状态，后台禁止重读最新 World。最终 prompt 顺序为质量、唯一人数性别、人物锚点、冻结服饰裸露、镜头、动作、环境。
- 构图中景别与部位焦点二选一，角度最多一个。动作与环境超长时压缩，不因长度取消图片。
- 角色始终是唯一主体，玩家只通过 POV、局部身体或动作关系出现。没有自由 prompt 生图旁路；历史重绘只复用原图冻结 prompt。

## Soul 触发策略

- `soul_candidate` 保留在 `reply_publish`，用于 Momo 在完整上下文中捕捉真正稳定的自我认知、关系倾向、默认语气、请求总体倾向或底线变化。
- Momo 侧沿用旧版完整触发门槛：只有本轮提供明确且稳定的变化证据才提出一句候选；普通开心、生气、调情、分歧、单次请求以及与当前 Soul 大差不差的表现都为 `null`。候选只描述可能发生的变化，不总结整份 Soul，也不改变当前回复。
- candidate 非空才在后台即时调用 SoulAgent 二次审核；普通情绪、单次亲密或短期态度不触发。
- 另保留按已完成回合数触发的低频周期审计，用于修复旧版过薄 Soul 或发现累计变化。不得每轮反思。
- SoulAgent 不参与当前回合，不改回复、World、图片或长期记忆；写入使用旧内容哈希和原子替换，不能覆盖用户手工编辑。

## 长期记忆触发策略

- Momo 当前回合不再调用长期记忆候选工具，也不为单条消息即时启动 MemoryAgent。长期记忆只在手动刷新，或达到前端配置的 `long_term_turns_per_refresh` 已完成回合数时后台审计。
- `long_term_turns_per_refresh=0` 表示关闭自动长期记忆刷新。Soul 使用独立的前端配置 `soul_turns_per_refresh`，同样支持 `0`；两者不共享计数，业务链路和提示词均不得固定轮数。
- 达到配置轮数只是一次检查机会，不是写入配额。没有明确长期价值时，MemoryAgent 必须输出空 operations 并推进已复核游标。
- 只有用户明确要求长期记住的内容、稳定身份或长期偏好、持续有效的重要边界与承诺、关键关系或剧情里程碑，以及多次独立证据支持的稳定模式，才进入长期记忆。普通闲聊、一次性行为、临时情绪和当前 World 细节不写入。
- MemoryAgent 只执行少量 add/revise/merge/archive 增量操作；写入仍经过旧内容哈希检查与原子投影，陈旧结果不得覆盖用户手工编辑。

## 服饰、场景与结构化历史

- 服饰固定使用 `upper/lower/legwear/footwear/accessories` 五槽，每槽从内到外排序；一件衣物只使用一个精简短语，连体衣物以同 ID 占多个槽位。
- 四个衣物槽全空才是 `completely_nude`；上/下空分别为 `topless/bottomless`；legwear 与 footwear 都空才是 `barefoot`。未知旧标签保守保留。
- 场景为 `story_time/location/visual_environment`；前两项服务剧情连续性，只有可视环境进入图片。心情不属于 World。
- 新角色和清空后必须 `initialized=false`；未构建不等于裸体、空场景或默认服饰。
- 新 assistant 历史保存为 `type=reply` 的 action/speech，并保留 `[动作]/[台词]` content 投影。旧 `type=text/content` 只在读取边界兼容。
- 历史在安全完成回合后落盘，再推进长期记忆和 Soul 周期计数。分幕只用于故事开始和下一幕。

## 上下文与性能

- Momo System Prompt 缓存 Agent 协议、Identity 与 Soul；`long_term.md`、摘要、窗口对话、向量召回和 World 每轮动态装配。Identity/Soul 保存后立即失效缓存。
- `reply_publish` 首包只等待一次完整上下文模型调用。后续能力仍沿用同一请求链，所以 API 请求会携带前序上下文，但不会重新检索、压缩或让另一个模型复核回复。
- 生图开启时，无持久变化的普通回合通常是 reply_publish、world_no_change、image_skip、turn_complete 四次 Momo 工具调用；需要图片时改为 skill_load、image_request 后再完成。新增耗时发生在文字已经显示之后。生图关闭时不增加生图决策调用。
- 能力每步按真实 `messages + tools` 估算 token，并最终上报最后一步 `context_usage`。首步上下文预算为能力续跑预留 3000 tokens；达到上限前先压缩最旧完整对话对。
- 图片导演和 ComfyUI 完全后台；长期记忆不在 Momo 当前回合能力链中。周期 Memory/Soul 刷新分别读取前端配置的独立回合数，而非固定轮数或自然日。真实日期与时钟不进入角色语义。

## 用户数据、配置与传输

- 角色数据只在 `characters/<角色>/`；根 `data/` 是通用资料。图片、vector、聊天与状态属于用户数据，测试不得污染。
- 清除记录必须持有角色锁、等待后台任务，并在文件操作前后失效图库和聊天缓存；前端只以接口成功为准。
- ComfyUI 配置统一来自全局设置，工作流只从配置根目录读取；同 client_id WebSocket 等待完成后只查一次 history。
- 后端端口唯一来源是 `.env` 的 `SERVER_PORT`；启动脚本只用根目录 `.venv`。

## 已废弃、禁止恢复

- 禁止恢复“World → 生图 → finalize 后才显示文字”的旧 ReAct 主链。
- 禁止恢复固定 `turn_respond + image_intent` 布尔协议或独立 World Projector 二次解释回复。
- 禁止把 action/speech 与可选 World 操作塞进一次 JSON，依赖模型自觉更新状态；World 对账必须是发布后的强制义务。
- 禁止创建第二个控制 Agent 重新决定剧情、状态、生图或镜头；同回合必须保留原生 assistant/tool 链。
- 禁止让 Image Director 决定是否生图、改写剧情或重读最新 World。
- 禁止后端关键词路由、自由 operations、自然语言直接写状态、失败后猜测状态。
- 禁止每轮运行 Soul 或 Memory 反思；禁止 MemoryAgent 读写 Soul。
- 禁止把完整标签表注入提示词。

## 修改检查

- 修改前阅读本文、架构索引和 AGENTS.md；删除机制时删除旧职责，不保留正常链路兼容壳。
- 搜索旧字段和调用点，只允许旧用户数据的读取兼容。
- 不修改角色 identity，不污染角色图片、向量、聊天或运行状态。
- 涉及主链时运行架构、World、能力事务、历史记忆、Soul、运行时、生图设置、工作流与传输探针。
- 提交前运行 `git diff --check` 和 `git status --short`，保留用户已有改动。
