# AI_gf_momo 架构索引

项目级历史决策和禁止恢复的旧方案见 `docs/PROJECT_MEMORY.md`。修改角色决策、World、生图、历史或公开消息协议时必须同步更新两份文档与 `AGENTS.md`。

## 系统边界

项目的普通聊天采用“回复先交付、状态后投影、图片最后导演”的阶段式链路。初始开场和下一幕是场景建立特例：同一个 Momo 先提交严格 World，运行时重新装配最新 World 后再生成回复。Momo 始终是唯一角色语义中心；后续组件不能重写角色决定。

World Projector 的普通模式是受限状态投影器，只读取固定回复与更新前 World。其场景建立模式只用于开场/转场，使用同一个 Momo 的身份和剧情上下文先决定客观舞台。Image Director 只在 Momo 已决定生图且 World 成功后读取固定回复与冻结 World。确定性 World reducer 和 ComfyUI 都不调用 LLM。

## 顶层职责

| 路径 | 职责 |
| --- | --- |
| `backend/agents/momo.py` | 完整上下文角色决策，输出 action、speech、image_intent |
| `backend/agents/world_projector.py` | 普通回复的最小上下文投影、场景预建立与原子 World 提交 |
| `backend/agents/image_director.py` | World 后专用镜头语义生成 |
| `backend/core/world.py` | 确定性 World 校验、版本检查与 reducer |
| `backend/core/state.py` | `state_snapshot.json/status.md` 原子投影 |
| `backend/core/runtime.py` | 阶段顺序、WebSocket 交付、持久化和角色串行锁 |
| `backend/core/chat_history.py` | 结构化 reply 历史及旧 content 读取边界 |
| `backend/core/image_job.py` | 冻结并校验 ImageJob |
| `backend/services/prompt_builder.py` | 固定事实与镜头语义的最终 prompt 拼接 |
| `backend/services/image_pipeline.py` | 被动执行冻结 ImageJob |

## 一轮消息的数据流

```mermaid
flowchart TD
  A["用户消息"] --> B["装配 Identity + Soul + 记忆 + 历史 + World"]
  B --> C["Momo: turn_respond"]
  C --> D["action + speech + image_intent"]
  D --> E["WebSocket reply：前端立即渲染并结束主转圈"]
  D --> F["World Projector: 固定回复 + 更新前 World"]
  F --> G["world_project 严格投影"]
  G --> H["确定性 reducer 原子提交 World"]
  H --> I{"image_intent && 回合开关"}
  I -- 否 --> J["持久化历史、记忆与 Soul 任务"]
  I -- 是 --> K["Image Director: image_direct"]
  K --> L["冻结最终 World 创建 ImageJob"]
  L --> M["后台 ComfyUI"]
  M --> J
  N["初始开场 / 下一幕"] --> O["同一 Momo: world_project"]
  O --> P["原子提交完整新舞台"]
  P --> Q["重新装配最新 World"]
  Q --> C
```

`AgentRuntime` 对同一角色持有 `asyncio.Lock`。回复先可见，但下一条同角色消息必须等 World 投影和图片导演阶段结束后才能真正进入推理，防止下一轮读取旧 World。ComfyUI 生成在 ImageJob 创建后后台执行，不占用角色锁。

## Momo 回复契约

Momo 只调用一次原生 `turn_respond`：

```json
{
  "action": "她把黑色小皮鞋脱到床边，穿着白色长袜坐下。",
  "speech": "现在可以看了吗？",
  "image_intent": true,
  "soul_candidate": null,
  "persist_context": true
}
```

- 普通聊天的 `action` 与 `speech` 都必填、不得换行；action 最多 160 字，speech 最多 180 字。
- 开场和下一幕的 action 为建立完整场景可放宽至 360 字；明确无台词的玩家先手开场允许 `speech=null`。
- action 只写一个动作或当下状态；speech 只写一句核心台词。持久变化必须在 action 中自包含地写清完成事实。
- `image_intent` 只表示是否需要真实图片，不包含镜头、标签或 prompt。关闭生图时 schema 将其强制为 `false`。
- `persist_context=false` 不运行 World Projector、不写历史、不创建图片。
- 首阶段请求按实际 `messages + tools` 估算上下文并发送 `context_usage`；格式异常只允许保持同一决定修复一次。

WebSocket 使用一条 `reply` 消息携带 JSON `{action,speech}`。前端将 action 渲染为灰色小字，将 speech 渲染为对白气泡；文字到达后立即展示，但阶段转圈与状态文字持续到本轮 `done`，可显示上下文准备、World 建立/同步、画面设计和生成状态。旧历史 `type=text/content` 继续只读，新历史保存为结构化 reply。

## World Projector 契约

World Projector 只调用一次 `world_project`：

```json
{
  "expected_version": 12,
  "wardrobe": null,
  "scene": null
}
```

- 输入只有固定 action/speech、当前结构化 World 和交互模式。
- 初始化后，没有持久变化的部分返回 `null`；有服饰变化时返回五槽完整穿着，有场景变化时返回完整 `story_time/location/visual_environment`。
- 场景预建立模式下，未初始化 World 必须同时返回完整五槽穿着与场景；`scene_transition` 必须返回新场景。
- schema 使用 required、enum、数量限制和 `additionalProperties=false`，不接收自由 operations。
- 投影器输出先转换为规范化内部状态，再由 `apply_world_operations()` 使用 `expected_version` 一次原子提交；格式或参数错误可基于同一固定回复修复一次。
- 坐姿、动作、表情和临时互动不进入 World。World 只持久化服饰与场景。

开场和转场不走上述回复后投影：`world_project` 先建立完整舞台，提交后重新装配 `status.md + World Observation` 再调用 `turn_respond`。开场回复失败恢复为未构建；转场回复失败恢复到转场前快照。

回复已交付后若 World 投影最终失败，本轮不写聊天历史、不启动图片，并通过状态消息明确报告；World 保持提交前事实。

## 生图开关与 Image Director

`config/settings.json.image_generation.enabled` 是服务端全局持久配置，每轮开始读取并冻结，回合中切换只影响下一轮。

- 关闭：Momo 的 `image_intent` 被 schema 强制为 false；World、历史、记忆和 Soul 正常工作。
- 开启但 intent=false：World 后直接完成，无图片模型调用。
- 开启且 intent=true：World 成功后才调用 Image Director。

Image Director 加载 `config/image_prompting_agent.md`、`config/skills/image_generation/SKILL.md` 和 `config/knowledge/visual_prompting.md`，只调用一次 `image_direct` 并输出 `render_intent + camera/action/environment`。它不能重新判断是否生图，不能改变回复或 World，也不输出人物外貌、服饰、裸露、人数性别、质量词、负面词、工作流或模型。

`camera.view` 的景别和部位焦点二选一，angle 最多一个；动作自然语言不超过 25 个英文词，环境不超过 18 个英文词。玩家只通过 POV、局部身体或动作关系出现，角色始终是唯一主体。

ImageJob 冻结图片导演执行时的 World。最终 prompt 固定顺序为：质量词 → 唯一角色性别人数 → role/body/appearance → 冻结服饰与裸露 → 镜头 → 动作 → 可视环境。后台不得重新读取最新 World。图片导演失败时保留已经完成的回复与 World，取消本轮图片。

## World、服饰与场景

`state_snapshot.json` 是版本化结构化事实源，`status.md` 是同事务生成的模型可读投影。服饰使用 `upper/lower/legwear/footwear/accessories` 五槽，每槽从内到外排列；一件衣物使用一个精简英文短语，连体衣物以相同 ID 占多个槽位。

空上身、下身分别投影 `topless/bottomless`；四个衣物槽全空只投影 `completely_nude`；legwear 与 footwear 都空才投影 `barefoot`。`no_bra/no_panties` 只作内部连续性事实。未知旧标签保守保留。

场景固定为 `scene.story_time/location/visual_environment`。前两项只服务剧情连续性，只有最多三个可直接呈现的英文环境短语进入图片。心情不持久化到 World。

## Soul、记忆与上下文

Momo System Prompt 只缓存 Agent 协议、Identity 和 Soul；`long_term.md`、摘要、窗口对话和向量召回每轮动态装配。手工保存 Identity 或 Soul 后立即按角色失效缓存。

新结构化 assistant reply 的 `content` 保留 `[动作]/[台词]` 投影，因此 MemoryAgent、SoulAgent、上下文压缩和向量索引沿用同一证据流。长期记忆与 Soul 仍按已完成回合数和独立消息指纹游标刷新；历史先落盘，再推进计数。

完整首阶段请求达到 `context.max_tokens` 前保留全部窗口对话；触顶时由 MemoryAgent 在本轮 Momo 前合并最旧完整对话对，使上下文回落至约 `max_tokens * compress_at`。World 和图片阶段不重复加载长期上下文。

真实系统时间不进入 Momo、World、MemoryAgent 或 SoulAgent；技术时间戳只用于显示和调度。

## 配置、传输与兼容边界

ComfyUI 地址、工作流、模型和覆盖参数来自全局设置；工作流从 `<root_dir>/ComfyUI/user/default/workflows` 读取。传输使用同一 `client_id` 的 `/ws` 等待完成，只在完成后读取一次 history 并下载最终图片。

后端端口唯一来源为根目录 `.env` 的 `SERVER_PORT`。启动脚本只使用项目根目录 `.venv`，首次启动安装锁定依赖。

旧角色状态、旧 text 聊天消息和旧图片历史只在读取边界最小解析；不把旧模型输出字段、旧 ReAct 工具或旧 `AgentLoop` 留在正常链路。历史图片重绘只复用原图冻结 prompt。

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
