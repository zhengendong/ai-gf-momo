# AI_gf_momo 架构索引

项目级历史决策和禁止恢复的旧方案见 `docs/PROJECT_MEMORY.md`。修改角色决策、World、生图、历史或公开消息协议时必须同步更新两份文档与 `AGENTS.md`。

## 系统边界

项目采用“单一 Momo Agent + Capability Runtime”。普通聊天先用完整动态上下文调用 `reply_publish`，前端立刻显示冻结的 `action/speech`；随后沿用同一供应商原生 assistant/tool 链，动态注册 World、图片、记忆和回合完成能力。能力调用不能改写已经发布的文字。

开场和下一幕是 World-first 特例：先建立严格舞台，重新装配最新 World，再进入相同的回复发布与能力续跑。确定性 World reducer、Memory/Soul 审核器和 ComfyUI 都不是第二个剧情决策中心。

## 顶层职责

| 路径 | 职责 |
| --- | --- |
| `backend/agents/momo.py` | 完整上下文角色决策，发布不可修改的 action/speech 与低频 soul_candidate |
| `backend/core/capability_runtime.py` | 动态能力注册、原生工具链续跑、义务校验与回执 |
| `backend/core/memory_proposals.py` | 重要长期记忆候选的持久队列、证据绑定与审核状态 |
| `backend/agents/world_projector.py` | 开场/转场舞台预建立；严格 World 参数的确定性提交边界 |
| `backend/agents/image_director.py` | 后台根据冻结回复与 World 生成镜头语义 |
| `backend/core/world.py` | World 校验、版本检查与确定性 reducer |
| `backend/core/runtime.py` | 快速交付、角色串行锁、后台任务与 WebSocket 阶段状态 |
| `backend/core/chat_history.py` | 结构化 reply 历史及旧 content 读取边界 |
| `backend/core/image_job.py` | 冻结并校验 ImageJob |
| `backend/services/prompt_builder.py` | 固定事实与镜头语义的最终 prompt 拼接 |
| `backend/services/image_pipeline.py` | 被动执行冻结 ImageJob |

## 一轮普通消息

```mermaid
flowchart TD
  A["用户消息"] --> B["装配 Identity + Soul + long_term + 摘要 + 历史 + World"]
  B --> C["同一 Momo：reply_publish"]
  C --> D["WebSocket reply：立即显示 action / speech"]
  C --> E["原生 tool result：回复已冻结"]
  E --> F{"World 义务"}
  F -->|有持久变化| G["world_commit"]
  F -->|无持久变化| H["world_no_change"]
  G --> I["确定性 reducer 原子提交"]
  H --> J["World 已对账"]
  I --> J
  J --> K{"生图开关开启？"}
  K -->|是且需要图片| SL["skill_load(image_generation)"]
  K -->|是但无需图片| IS["image_skip"]
  K -->|否| M["可选 memory_propose"]
  SL --> L["image_request"]
  IS --> M
  L --> M
  M --> N["turn_complete"]
  N --> O["state_ready / done；释放角色前台回合"]
  L --> P["后台 Image Director → ImageJob → ComfyUI"]
  M --> Q["后台或下周期 MemoryAgent 审核"]
  C --> R{"soul_candidate 非空？"}
  R -->|是| S["后台 SoulAgent 二次审核"]
```

同一角色前台回合持有 `asyncio.Lock`，直到 World 对账、`turn_complete` 和本轮聊天历史落盘。历史写入是下一轮上下文的一部分，不归入可延迟的记忆反思；图片导演、ComfyUI、Soul 和记忆审核都在后台，不占用文字首包。

## 回复发布契约

第一步只注册原生 `reply_publish`：

```json
{
  "action": "她把黑色小皮鞋脱到床边，穿着白色长袜坐下。",
  "speech": "现在可以看了吗？你刚才不是一直催我嘛。",
  "soul_candidate": null,
  "persist_context": true
}
```

- 普通聊天 action 必填、单段、最多 160 字；开场和下一幕最多 360 字。
- speech 是一个自然台词字段且不得换行，可以包含多个自然衔接的句子，没有业务字符上限；模型工具输出预算保持 2048，避免工具参数被截断。
- `soul_candidate` 只在稳定自我认知、关系倾向、默认语气、请求总体倾向或底线出现明确且稳定的变化证据时填写；普通开心、生气、调情、分歧、单次请求及与当前 Soul 大差不差的表现必须为 `null`。候选只描述可能发生的变化，不总结整份 Soul。
- `persist_context=false` 直接结束，不改 World、不写历史、不创建图片。
- WebSocket `reply` 携带 JSON `{action,speech}`。前端将 action 渲染为灰色小字、speech 渲染为对白气泡；回复到达后继续显示阶段转圈，直到 World 对账完成。

## Capability Runtime 契约

`reply_publish` 返回后，运行时把同一条 assistant 工具消息与 tool_call_id 原样接入能力链。每步只动态注册当前合法工具、只允许一个原生 tool_call，并把成功或错误作为 Observation 返回同一个 Momo。

- World 尚未对账：仅注册 `world_commit/world_no_change`。
- World 已对账且生图开启、尚未决策：只注册 `skill_load(image_generation)/image_skip`，形成不可省略的显式生图决策。
- Skill 加载后：只注册 `image_request`；请求完成或明确跳过后，才注册 `memory_propose/turn_complete`。
- `turn_complete` 在仍有阻塞义务时拒绝执行。
- 每步按真实 `messages + tools` 估算上下文；最后一步通过 `context_usage` 报告。首步压缩预算预留 3000 tokens 给后续原生工具链。能力阶段沿用原上下文是为了维持同一 Agent，不再次检索或重新装配记忆。
- 工具格式错误只允许修复一次；业务工具错误不猜测，由同一个 Momo 根据 Observation 改参数或改变选择。

## World 能力

普通聊天由 Momo 在固定回复之后调用：

- `world_commit(expected_version, wardrobe, scene)`：回复明确完成持久服饰或场景变化时提交。服饰变化使用五槽完整投影；场景变化使用完整 `story_time/location/visual_environment`。
- `world_no_change(expected_version)`：回复没有完成持久变化时明确对账。

schema 使用 required、enum、数量限制和 `additionalProperties=false`，不接收自由 operations。确定性提交边界再校验版本、槽位与类别，并原子更新 `state_snapshot.json/status.md`。短暂动作、姿势、表情、手持物和接触关系不进入 World。

开场和转场先用 `world_project` 建立舞台：未初始化时完整覆盖五槽和场景，转场必须提交新场景。提交后重新装配 World 再发布回复；回复交付前失败会恢复旧快照。预建立后的能力链视 World 义务已经完成。

## 生图开关与后台图片能力

`config/settings.json.image_generation.enabled` 是服务端全局持久配置，每轮开始冻结；关闭时 Capability Runtime 不注册 `skill_load/image_skip/image_request`，World、历史、Memory 与 Soul 仍正常工作。

开关开启时，同一个 Momo 根据完整剧情在 `skill_load(image_generation)` 与 `image_skip(reason)` 之间做显式决策；在完成决策前不开放 `turn_complete`。用户观看请求只有在角色已答应且固定 action 已实际展示时才加载 Skill；角色拒绝、推迟或仅用台词调侃时明确跳过。角色主动完成有意义的服饰/场景可视变化，或亲密、色情剧情出现新的可视发展时也应加载。Skill 指令通过原生 tool result 注入同一 Momo，随后只开放 `image_request(state_version, reason)`。该工具只决定交付图片，不生成镜头或 prompt。安全 `turn_complete` 后，后台 Image Director 根据固定 action/speech 与冻结 World 生成 `render_intent + camera/action/environment`，再创建 ImageJob。导演不能重新判断是否生图、改写剧情或读取更新后的 World；结构化镜头调用保留 2048 输出预算，避免推理模型在工具参数完成前被截断。

后台图片错误通过 `image_status=error` 的 `message` 字段返回阶段化安全说明。Image Director、工作流构建、ComfyUI 提交或保存失败不得只在前端显示无法定位的通用错误，也不得把供应商原始响应直接暴露给用户。

最终 prompt 固定拼接质量词、唯一人数性别、人物锚点、冻结服饰裸露、镜头、动作和可视环境。构图中景别与部位焦点二选一，角度最多一个；角色始终是唯一主体，玩家只通过 POV、局部身体或动作关系出现。

## Soul 与长期记忆

Momo System Prompt 缓存 Agent 协议、Identity 和 Soul；`long_term.md`、摘要、窗口对话、向量召回与当前 World 每轮动态装配。手工保存 Identity/Soul 后立即按角色失效缓存。

Soul 延续原来的合适触发体验：普通情绪不反思；只有 `reply_publish.soul_candidate` 非空时才后台即时审核，另保留按已完成回合数触发的低频周期审计。即时候选和周期结果都必须通过写入前的实质变化阈值，轻微润色返回 `insignificant_change`；旧结构迁移是唯一允许完整重建的例外。SoulAgent 不参与当前回合，也不改回复、World 或图片。

`memory_propose` 只提交会影响未来互动的明确重要事实，必须携带当前回合证据：

- 用户明确要求记住：`basis=user_explicit, review=immediate`，历史落盘后后台审核。
- 其他稳定候选：`review=next_cycle`，合并进下一次周期 MemoryAgent 审核。
- 临时情绪、当前服饰场景、一次性动作和普通剧情不提交。

MemoryAgent 仍只执行少量 add/revise/merge/archive 增量操作；候选不是直接写入长期记忆。审核成功后队列记录为 reviewed，并保留结果摘要。

## 状态、历史与兼容边界

`state_snapshot.json` 是版本化事实源，`status.md` 是同事务模型可读投影。服饰使用 `upper/lower/legwear/footwear/accessories` 五槽；场景使用 `story_time/location/visual_environment`。心情不进入 World。

新 assistant 历史保存为 `type=reply` 与结构化 action/speech，同时保留 `[动作]/[台词]` content 投影。旧 `type=text/content` 只在读取边界兼容。真实系统时间不进入 Momo、World、MemoryAgent 或 SoulAgent。

完整首步请求触及 `context.max_tokens` 前保留窗口对话；触顶时在本轮 Momo 前滚动压缩最旧完整对话对。角色数据、图片、向量、聊天和运行状态不得被测试污染。

## 配置与传输

ComfyUI 地址、工作流、模型和覆盖参数来自全局设置；工作流只从 `<root_dir>/ComfyUI/user/default/workflows` 读取。传输通过同一 `client_id` WebSocket 等待完成，只在完成后读取一次 history 并下载最终图。

后端端口唯一来源为根目录 `.env` 的 `SERVER_PORT`。启动脚本只使用项目根目录 `.venv`。

## 验证命令

```text
py scripts/architecture_smoke.py
py scripts/world_tool_probe.py
py scripts/react_agent_loop_probe.py
py scripts/wardrobe_layer_probe.py
py scripts/turn_transaction_probe.py
py scripts/long_term_memory_probe.py
py scripts/soul_agent_probe.py
py scripts/context_compression_probe.py
py scripts/performance_cache_probe.py
py scripts/llm_error_classification_probe.py
py scripts/runtime_conversation_probe.py
py scripts/scene_establishment_probe.py
py scripts/generation_settings_probe.py
py scripts/workflow_adapter_probe.py
py scripts/comfyui_transport_probe.py
py scripts/backend_smoke.py
```
