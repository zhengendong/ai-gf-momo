# AI_gf_momo 架构索引

项目历史决策和禁止恢复的旧方案见 `docs/PROJECT_MEMORY.md`。涉及角色决策、World、生图、历史或公开消息协议时同步更新两份文档与 `AGENTS.md`。

## 系统边界

项目采用“单次 Momo 决策 + 薄 Capability Runtime”。沉浸感来自高质量角色决策、连续 World 和结构化 action/speech，不依赖多步 Agent 循环。

普通聊天中，Momo 使用完整动态上下文调用一次 `reply_publish`。前端立即显示冻结的 action/speech；随后 WorldProjector 只使用固定回复与当前 World 做一次小上下文投影。World 原子提交且聊天历史落盘后，后端发送 `state_ready/done`，前端才开放下一轮发送。图片、Soul、长期记忆和日记等工作在此屏障之后异步执行。

开场和下一幕是 World-first 特例：先建立严格舞台，重新装配最新 World，再调用 Momo；不再执行回复后的 World 投影。

## 顶层职责

| 路径 | 职责 |
| --- | --- |
| `backend/agents/momo.py` | 完整上下文角色决策；一次发布 action/speech、image_intent 与低频 soul_candidate |
| `backend/core/capability_runtime.py` | 声明能力阶段并执行确定性的提交屏障调度，不运行 Agent 循环 |
| `backend/agents/world_projector.py` | 固定回复的小上下文 World 投影；开场/转场 World-first 建立；严格提交边界 |
| `backend/agents/image_director.py` | 后台根据固定回复与冻结 World 生成镜头语义 |
| `backend/core/world.py` | World 校验、版本检查与确定性 reducer |
| `backend/core/runtime.py` | 角色串行锁、回复快速交付、World/历史屏障和后台能力调度 |
| `backend/core/chat_history.py` | 结构化 reply 历史及旧 content 读取边界 |
| `backend/core/image_job.py` | 冻结并校验 ImageJob |
| `backend/services/prompt_builder.py` | 固定事实与镜头语义的最终 prompt 拼接 |
| `backend/services/image_pipeline.py` | 被动执行冻结 ImageJob |

## 普通回合数据流

```mermaid
flowchart TD
  A["用户消息"] --> B["装配 Identity + Soul + long_term + 摘要 + 历史 + World"]
  B --> C["Momo 一次 reply_publish"]
  C --> D["前端立即显示 action / speech"]
  C --> E["WorldProjector：fixed_reply + current_world"]
  E --> F["确定性 reducer 原子提交 World"]
  F --> G["聊天历史落盘"]
  G --> H["state_ready / done；开放下一轮发送"]
  H --> I{"image_intent.requested?"}
  I -->|是| J["后台 Image Director → ImageJob → ComfyUI"]
  C --> K{"soul_candidate 非空?"}
  K -->|是| L["提交后后台 SoulAgent 审核"]
  H --> M["按配置周期后台 MemoryAgent"]
```

同一角色前台回合持有 `asyncio.Lock`，直到 World 对账和聊天历史落盘。前端在此期间可以让用户提前输入，但发送按钮保持不可用，不建立消息队列。Image Director、ComfyUI、Soul、Memory、日记和向量写入不占用前台锁；同一角色的后台图片任务单独串行，避免多个图片进度互相覆盖。

## 回复发布契约

生图开启时：

```json
{
  "action": "她把黑色小皮鞋脱到床边，穿着白色长袜坐下。",
  "speech": "现在可以看了吗？你刚才不是一直催我嘛。",
  "image_intent": {
    "requested": true,
    "reason": "角色答应观看请求并实际展示了脱鞋后的画面"
  },
  "soul_candidate": null,
  "persist_context": true
}
```

- action 必填、单段；普通聊天最多 160 字，开场和下一幕最多 360 字。
- speech 是单个自然台词字段，不得换行，不设业务字符上限；结构化输出预算保持 2048。
- `image_intent` 只在本轮冻结的生图开关开启时进入 schema。它只决定是否交付图片，不包含镜头、提示词或 World 操作。
- `soul_candidate` 只描述有明确稳定证据的深层变化候选；普通情绪、调情、分歧和单次请求为 `null`。
- `persist_context=false` 直接结束，不改 World、不写历史、不创建图片。
- WebSocket `reply` 仍只携带 `{action,speech}`，避免向展示层泄露内部能力决策。

## Capability Runtime

Capability Runtime 是确定性编排层，不是第二个 Agent。能力 manifest 使用四个阶段：

- `pre_reply`：开场/转场等回复前能力。
- `post_reply_commit`：必须完成后才能开放下一轮，目前是 World 和聊天历史。
- `post_commit_async`：图片、Soul、Memory 等失败不阻塞下一轮。
- `autonomous`：为未来自主任务预留，本阶段尚未接入聊天主链。

正常无图回合最多包含两次模型调用：Momo + WorldProjector，用户只等待 Momo 才看到文字。需要图片时增加后台 Image Director，总计三次，不再出现 skill_load、image_skip、image_request、turn_complete 的多步 Momo 续跑。

## World 投影

普通聊天 WorldProjector 的输入仅为：

```json
{
  "fixed_reply": {"action": "...", "speech": "..."},
  "current_world": {"version": 3, "wardrobe": {}, "scene": {}}
}
```

输出使用严格 `world_project(expected_version, wardrobe, scene)`：

- 无变化时 wardrobe 与 scene 都为 `null`。
- 服饰变化必须输出五槽完整最终投影。
- 场景变化必须输出完整 `story_time/location/visual_environment`。
- 只投影 action 中已经完成的持久事实；speech 不能把开始、正在、解扣或承诺中的变化升级为完成事实。姿势、表情、手持物和短暂接触不进入 World。
- 参数或版本错误使用同一固定回复修复一次；不重新装配对话、不改写回复、不猜测状态。

开场必须完整建立五槽与场景。转场必须建立新场景；当前服饰是起点，同一连续时段和简单换地点通常保持，跨日、大时间跨度或活动需求明确时可合理重建完整穿着。回复交付前建立失败会恢复回合开始快照。

## 生图能力

`config/settings.json.image_generation.enabled` 是全局服务端配置并在回合开始冻结。

- 生图能力在 manifest 中分为两个独立资产：`config/capabilities/image_generation_decision.md` 是只在开启时注入 Momo 的短决策卡；`image_prompting_agent.md` 与 `knowledge/visual_prompting.md` 只由后台 Image Director 装配。决策规则和镜头教程不再重复进入聊天热路径。
- 关闭：不向 Momo 注入生图决策卡，`reply_publish` schema 不含 `image_intent`，不启动 Image Director 或 ComfyUI；World、历史、Soul 和 Memory 正常运行。
- 开启：Momo 根据短决策卡在单次回复中决定 `image_intent`。观看请求只有在角色答应且 action 已实际展示时请求图片；角色主动完成有意义的可视变化，或亲密、色情剧情出现新的可视发展时也请求。拒绝、推迟、仅语言暗示、重复画面和普通聊天不请求。开场和场景切换必须请求新舞台图片；服饰变化请求必须让 action 呈现完成后的最终状态。
- 角色有权拒绝用户请求；后端不得使用关键词、正则或固定路由代替 Momo 的完整语义判断。

World 提交和历史落盘后即可开放下一轮。若 `image_intent.requested=true`，后台 Image Director 读取固定 action/speech、创建时冻结的 World、受保护人物视觉锚点和执行专用镜头手册，输出 `render_intent + camera/action/environment`。镜头只写行为、姿势、表情和空间关系；人物外貌、衣物和配饰由后端固定拼接，穿脱变化只呈现与冻结 World 一致的完成后最终帧。图片失败只报告图片错误，不回滚回复或 World。

## Soul、长期记忆与上下文

Momo System Prompt 缓存 Agent 协议、Identity 和 Soul；long_term、摘要、窗口对话、向量召回和 World 每轮动态装配。Identity/Soul 手工保存后立即失效缓存。

Soul 即时审核只由非空 soul_candidate 触发，另按 `soul_turns_per_refresh` 做低频周期审计；普通情绪不刷新。MemoryAgent 只在手工刷新或达到 `long_term_turns_per_refresh` 时审计新增对话，没有长期价值时输出空 operations。两项配置为 0 时分别关闭自动刷新。

聊天历史属于提交屏障；日记、向量索引、周期刷新和上下文压缩提交调度在 `state_ready/done` 后进行。完整首步请求触及 `context.max_tokens` 前保留窗口对话，触顶时在 Momo 调用前滚动压缩最旧完整对话对。

## 状态、配置与验证

`state_snapshot.json` 是版本化事实源，`status.md` 是同事务模型投影。服饰使用 upper/lower/legwear/footwear/accessories，场景使用 story_time/location/visual_environment，心情不进入 World。真实系统时间不进入剧情语义。

角色数据只位于 `characters/<角色>/`；图片、向量、聊天和运行状态不得被探针污染。ComfyUI、工作流和模型来自全局配置，后端端口唯一来源为根 `.env` 的 `SERVER_PORT`。

主链改动运行 AGENTS.md 中列出的全部离线探针；`backend_smoke.py` 需要本地 ComfyUI。
