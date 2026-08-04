# AI_gf_momo 架构索引

项目级历史决策、废弃方案和后续修改边界见 `docs/PROJECT_MEMORY.md`。修改模块职责、数据流、协议、配置入口、运行数据格式或验证方式时，必须同步更新本文档和 `AGENTS.md`。

## 系统边界

项目是多角色沉浸式聊天与 ComfyUI 生图应用。角色人格属于 `characters/<character>/identity.md`，由用户维护；通用 Agent 协议属于 `config/agent.md`；图片知识位于 `config/knowledge/visual_prompting.md`。

正常持久化回合由唯一的控制型 `MomoAgent` 运行 ReAct 工具循环。Momo 同时理解身份、记忆、最近剧情、用户话语和结构化 World，自主选择当前交互模式注册的 `world.initialize`、`wardrobe.*`、`scene.set`、`skill.load`、`image.create` 或终止工具 `turn.finalize`。初始化后的普通聊天和分幕任务都可用 `scene.set`；每次工具结果作为 Observation 返回同一个 Momo，直到安全结束。本架构没有第二个 Agent 在 Momo 回复之后重新猜测它表达的剧情含义。

Momo 的稳定 System Prompt 只包含 Agent 协议、`identity.md` 和 `soul.md`。`identity.md` 定义角色是谁；`soul.md` 用五段短总结定义深层自我认知、对用户的情感倾向、当前说话语气、对用户请求的总体倾向和底线。`long_term.md` 属于每轮动态上下文中的事实记忆参考，和摘要、近期对话、向量召回一起装配；它不能覆盖 `identity.md`、Soul 或当前 World Observation。

角色设置保存遵循“后端落盘成功后再更新前端”的单向同步契约。手工保存 `identity.md` 或 `soul.md` 后立即按角色失效 Momo 的稳定 System Prompt 缓存，下一回合直接读取新内容，无需重启应用、清除记录或刷新浏览器；`long_term.md` 与 `user.json` 本来就是每轮动态读取。保存 `profile.json` 时接口返回后端规范化后的完整 profile，前端据此更新共享角色资料和左侧角色目录的对应缓存。所有设置界面只有在 HTTP 成功响应后才显示“已保存并生效”，失败不得推进本地已保存状态。

World 是虚拟世界的客观事实源。`state_snapshot.json` 保存版本化结构，`status.md` 是同步的人类可读投影。World 不解释自然语言，只机械校验并执行 Momo 明确提交的服饰和场景操作。这样，角色对话和生图意图都来自同一语义主体，而持久事实由确定性程序约束。

生图能力位于 `config/skills/image_generation/`，默认不注入上下文。Momo 决定需要图片后加载 Skill，再根据自己对剧情的理解和已提交 World 调用 `image.create`。后端冻结该 World 版本并创建 ImageJob；人物外貌、性别人数标签、服饰和裸露事实仍由后端固定拼接。

MemoryAgent 按已完成回合周期在后台增量维护事实长期记忆，并滚动压缩窗口外对话摘要；SoulAgent 独立审核关系、边界和内在立场候选并更新 `soul.md`；ComfyUI 管线只执行已经冻结的 ImageJob。三者都不拥有当前回合的流程控制权，也不重写 Momo 的回复。

## 顶层目录

| 路径 | 职责 |
| --- | --- |
| `backend/agents/` | 单一中控 Momo，以及后台 MemoryAgent、SoulAgent；不包含生图决策模块 |
| `backend/core/agent_loop.py` | ReAct 步进、工具 Observation、回执校验、回合回滚和 finalize |
| `backend/core/world.py` | 确定性 World 观察和原子操作 |
| `backend/core/state.py` | 快照提交、可读投影、版本与恢复 |
| `backend/core/wardrobe.py` | 分层服饰模型和机械 reducer |
| `backend/core/image_job.py` | ShotSpec 校验和冻结 ImageJob |
| `backend/core/runtime.py` | WebSocket 回合事务、历史、后台任务和消息发送 |
| `backend/services/` | LLM 协议与供应商能力适配、冻结 ImageJob 执行管线、ComfyUI、提示词组装、TTS 等适配器 |
| `backend/api/` | HTTP 与 WebSocket 接口 |
| `characters/<id>/` | 用户维护的角色资料、状态、记忆、向量库和图片 |
| `config/` | Agent 协议、按需 Skills、知识和工作流映射 |
| `scripts/` | 离线契约探针和烟雾测试 |

## 一轮消息的数据流

```mermaid
flowchart TD
  A["用户消息、开场或下一幕任务"] --> B["装配身份、记忆、历史、World Observation 和意图"]
  B --> C["Momo ReAct Step"]
  C --> D{"Momo 选择一个工具"}
  D -- "world.initialize / wardrobe.* / scene.set" --> E["确定性 World 返回 Observation / receipt"]
  E --> C
  D -- "skill.load(image_generation)" --> F["按需注入生图 Skill 和视觉手册"]
  F --> C
  D -- "image.create" --> G["校验并冻结当前 World 和 ShotSpec"]
  G --> C
  D -- "turn.finalize" --> H["校验版本与回执，形成角色回复"]
  H --> I["发送回复、持久化历史、排队图片、记忆与 Soul 任务"]
  C -. "步数耗尽或未安全结束" .-> J["恢复回合开始时的 World 快照"]
```

`AgentRuntime` 对同一角色加 `asyncio.Lock`。`AgentLoop` 默认最多执行 8 个模型步骤；这只是失控保护，不是固定流水线。普通聊天通常一次 `turn.finalize` 即结束；状态变化、工具纠错或生图可产生更多步骤。

每步通过 OpenAI 兼容的原生 `tools/tool_calls` 接口只执行一个函数调用。每个供应商返回的完整 assistant message（包括 reasoning 字段、tool call 和 call ID）会原样进入本回合消息链；工具执行结果使用匹配 ID 的原生 `role=tool` 消息返回。后端 INFO 日志同时记录每次模型返回的可观察 `content/tool_calls`，因此非法参数 JSON 等格式问题可以直接定位；日志过滤全部 reasoning/thinking 字段和 `<think>` 内容。`MomoAgent` 不再把历史工具调用重新抄成一段 User Prompt，也不从自然语言或代码块提取 JSON。多个 tool call、没有 tool call、未知函数名和非法参数 JSON 都视为格式异常。格式异常时允许同一个 Momo 在相同消息链和工具集上修复一次；工具参数或业务校验失败则作为 Observation 返回，由 Momo 自主纠正。回合未能 finalize 时，运行时恢复开场快照，避免留下“工具执行了一半、话却没说完”的状态。

`backend/services/llm_compat.py` 只处理供应商能力差异，不拥有任何剧情语义。DeepSeek 省略 thinking mode 不支持的 `tool_choice`，并依靠完整 assistant 消息回传 `reasoning_content`；MiniMax 保留 `tool_choice=required`、请求 reasoning 分离并回传完整消息。其他 OpenAI 兼容模型默认使用 required，也可在 profile 的可选 `tool_calling` 能力项覆盖 `tool_choice_mode/reasoning_split/thinking_mode`。只有出现新的传输协议家族时才需要新增协议适配器，新增同协议模型通常只增加能力配置。

## Momo ReAct 契约

每个步骤由模型原生函数调用承载。供应商侧函数名使用兼容命名 `world_inspect/world_initialize/wardrobe_remove/wardrobe_wear/wardrobe_replace/scene_set/skill_load/turn_finalize/image_create/image_cancel`，进入运行时后映射为领域名 `world.inspect` 等；Momo 无需把工具调用写进回复文本。

基础工具：

- `world.inspect`：重新读取权威 World。
- `world.initialize`：只在未开场时一次提交五个完整服饰槽位和故事时间地点。
- `wardrobe.remove/wear/replace`：初始化后提交一项严格服饰动作。
- `scene.set`：剧情实际进入不同故事时间、地点或可视环境时，提交包含三者的完整场景。
- `skill.load`：当前支持按需加载 `image_generation`。
- `turn.finalize`：提交 `reply`、`soul_candidate`、`persist_context`、观察版本和依据回执并结束回合。

未初始化阶段只注册 `world.inspect/world.initialize`，因此角色不能绕过完整初始化提前回复、生图或 finalize。初始化成功后，普通聊天和 `scene_transition` 都注册服饰、场景、Skill 和 finalize 工具。成功执行 `skill.load(image_generation)` 后，Skill 与视觉手册通过该工具的原生 Observation 返回同一个 Momo，下一步模型调用才动态增加 `image.create/image.cancel` schema。工具选择和语义生图判断仍由 Momo 根据完整语境决定，后端不做关键词识别或意图路由。

自然语言不是状态操作。普通聊天从当前 World 连续推进；仅有提议、打算、在途过程或准备动作时保留原场景，确实到达新地点、故事时间明确推进或可视环境已经改变时必须先成功调用 `scene.set`。Momo 声称已经脱下、穿上或换装前必须成功调用对应的 `wardrobe.*`，看到 receipt，再在 `grounded_receipts` 引用所有实际改变 World 的回执。版本陈旧、衣物 ID 不存在或操作非法时，World 返回失败 Observation，Momo可以重新观察或改变叙事选择。若本轮客观 World 已变化但尚未创建图片，`turn.finalize` 返回失败 Observation，由同一 Momo 加载 Image Skill 后继续。

`persist_context=false` 用于不进入角色持久化链路的特殊回复，因此不能改变 World 或创建图片。包含旁白与台词时，最终 `reply` 使用空行按语义分段。

`LLMService.tool_call()` 按供应商能力整形请求，并保留完整 message 与 `tool_calls`。普通文本补全接口供后台 MemoryAgent、SoulAgent 和上下文压缩使用，两条协议互不混用。LLM 服务记录所有文本补全和工具调用的可观察模型返回，Momo 运行日志另记工具、步骤和成功状态；两者均不记录隐藏思考。

每个 Momo 工具步骤发送前，按真实 `messages + tools` JSON 请求体使用统一估算器计算输入 token。安全 finalize 后，`AgentRuntime` 通过 `context_usage` WebSocket 消息发送 `used_tokens/max_tokens/ratio/compress_at/compact_to_tokens/estimated`，前端状态栏显示本轮最后一步相对设置窗口的占用和触顶后的目标水位。该指标包含 System、动态上下文、工具 schema 和本轮原生工具链；`max_tokens` 是触发上限，`compress_at` 是压缩后的保留比例。

## World 契约

`world.inspect` 返回：

```json
{
  "version": 12,
  "initialized": true,
  "wardrobe": {"upper": [], "lower": [], "legwear": [], "footwear": [], "accessories": []},
  "scene": {
    "story_time": "放学后的傍晚",
    "location": "学姐家玄关",
    "visual_environment": ["cozy home entryway", "warm indoor lighting"]
  }
}
```

服饰观察包含可操作的衣物 `item_id`。模型侧工具为：

- `wardrobe.remove`：按真实 `item_id` 删除。
- `wardrobe.wear`：加入带 `id/slots/category/tag/position` 的一件衣物。
- `wardrobe.replace`：完整提交五个从内到外的服饰槽位数组。
- `scene.set`：场景实际变化时完整提交 `story_time/location/visual_environment`。

所有模型侧 schema 都使用 required、enum、数量限制和 `additionalProperties=false`；运行时再次做相同语义域校验，再转换为内部 `apply_world_operations()` 原子事务。提交同时更新 `state_snapshot.json` 和 `status.md` 并递增版本；无实际变化时 receipt 的 `changed=false`。World 不从台词、历史或图片反推状态，也不自行计算剧情含义。

新角色和清空记录后的角色为显式 `initialized=false`，不能解释成裸体、空场景或默认服饰。初始场景第一次 `world.initialize` 必须完整覆盖 `upper/lower/legwear/footwear/accessories`，空槽位使用空数组，并分别提交故事时间、地点和最多三个可视环境事实。初始化或 finalize 失败时不发送开场回复和分割线，角色仍为未构建状态。

场景快照始终保留三类字段：`story_time` 和 `location` 是剧情连续性事实，不直接进入图片提示词；`visual_environment` 只保存能直接呈现的英文环境短语，并由图片构建器注入。旧角色的有序 `scene_tags` 仅在读取边界转换为该结构，读取本身不回写角色文件。

“下一幕”自动或手动构建仍使用独立 `scene_transition` WebSocket 消息，但只是交给相同 Momo 的隐藏任务。该任务必须提交新场景，预设指令不作为用户台词持久化；成功后写入 `scene_divider`。普通聊天中的场景更新只更新实时 World，不写分幕线。

## Image Generation Skill 契约

Skill 文件为 `config/skills/image_generation/SKILL.md`。加载后同一个 Momo 取得 `image.create` 协议，并附带蒸馏后的 `config/knowledge/visual_prompting.md`。Skill 不另起 Agent、不重读回复做剧情裁决、不改变 World。

Momo 根据完整对话含义、角色意图、当前剧情与 World 自主判断画面，并通过 `render_intent` 留下画面语义摘要，提交 `camera/action/environment`。语义基线是：用户明确希望看见角色或当前情景、服饰或场景已变化、亲密或色情剧情出现新的可视发展时生图；日常问候、寒暄和没有新增可视内容的普通聊天不生图。该判断不由后端关键词或固定句式触发。有服饰或场景变化时必须先提交 World，再用最新 `state_version` 创建图片。`image.create` 只校验并暂存镜头；真正的 ImageJob 在安全 finalize 时创建，所以未完成回合不会遗留图片任务。若发现还需修改 World 或决定不生图，Momo 可先 `image.cancel`，再继续行动或基于新版本重建镜头。

镜头约束：

- `camera.view` 的部位焦点与景别二选一；角度最多一个，`pov` 可独立设置。
- 明确观看某部位时使用 `xx_focus`；无部位目标才使用 `medium_shot/full_shot/wide_shot` 等景别。
- `action.tags` 只保留准确可见的少量动作、姿势和表情；`action.text` 补足接触或空间关系。
- `environment` 只补充当前 World 场景中本镜头可见的局部空间、主光线或关键道具，不重新定义剧情地点。
- 动作自然语言目标不超过 25 个英文词，环境目标不超过 18 个英文词；超长只做柔性压缩，不取消图片或对话。
- 禁止数值权重。约 40 个语义单元是 SDXL 编辑目标，不是后端硬截断上限。

画面主体始终是角色。玩家只通过 POV、局部身体或动作关系出现，不增加第二个人数性别标签。Momo 不在镜头参数里重复人物外貌、完整服饰、质量词或人数标签。

## 服饰与状态模型

`state_snapshot.json` 是 World、Momo Observation 和 ImageJob 的结构化事实源；`status.md` 是同一提交生成的模型可读投影。场景使用 `story_time/location/visual_environment`，图片只消费可视环境。服饰固定按 `upper/lower/legwear/footwear/accessories` 管理，每个槽位从内到外排列。

每件衣物从建模开始使用一个精简短语，例如 `white_lace_panties`，不能拆成 `white/lace/panties` 三个独立事实。同一连体衣物可用相同 `id` 占据多个槽位。未知旧标签进入 `legacy_visible` 并保守保留，避免不可靠的裸露推断。

裸露投影规则：

- 空上身或下身分别投影 `topless`、`bottomless`。
- 四个衣物槽均空时只投影 `completely_nude`。
- `legwear` 与 `footwear` 独立；两者均空时才投影 `barefoot`，完全裸体时不重复。
- `no_bra/no_panties` 只作为内部连续性事实，不进入前端或最终提示词。
- 局部特写仍必须保留冻结快照中的实际服饰和裸露事实。

心情不是持久化 World 状态，不写入 `status.md` 或 `state_snapshot.json`，也不在前端状态栏展示；情绪和表情由当前剧情与 Momo 的当前决定表达。

状态变化必须先提交，再创建 ImageJob。图片、回复和 World 无法一致时宁可不生图。

## ImageJob 与 ComfyUI

ImageJob 冻结角色、本轮回复、Momo 的镜头方案、服饰、场景和状态版本，后台不得重新读取最新 World。`build_image_prompt()` 按固定顺序组合：质量词 → 唯一角色性别人数标签 → 完整 `role/body/appearance` → 冻结服饰和裸露事实 → 构图视角 → 姿势动作 → 精简环境。`rating:*` 不进入最终提示词。

ComfyUI 服务地址、工作流、模型和可选覆盖参数来自 `config/settings.json` 的全局 `comfyui` 配置。`base_url` 为空时才回退环境变量或 `http://127.0.0.1:8188`；保存新地址后下一次任务重建 HTTP 客户端。工作流从 `<root_dir>/ComfyUI/user/default/workflows` 读取。前端空值继承工作流默认值；复杂工作流存在 `config/workflow_adapters/<workflow-stem>.json` 时只修改映射节点。

图片创建没有自由 prompt REST 旁路。正常图片只能由 `AgentLoop` 在安全 `turn.finalize` 后提交冻结 ImageJob；`backend/services/image_pipeline.py` 和 `backend/services/comfyui.py` 是被动执行器，不读取角色资料或当前 World 来补充语义。历史图片的 `/api/image/regenerate` 只复用该记录已经冻结的最终 prompt。

传输使用同一 `client_id` 的 `/ws` 等待完成事件，不恢复固定间隔轮询 `/history`。完成后只读取一次 `/history/{prompt_id}`，再通过 `/view` 下载最终图片。

## Soul、记忆与长期上下文

Momo 根据 Identity、Soul、长期经历和当前对话形成本轮立场。Soul 的情感倾向和说话语气决定对用户表达的当前基调；请求总体倾向和底线决定同意或拒绝的默认方向，Momo 再结合 Identity 与当前剧情完成本轮判断。Soul 是总体方向，不是具体请求清单；当前对话可以立即改变本轮态度，但普通单次情绪不直接改写持久 Soul。

Momo 在 `turn.finalize` 可提交 `soul_candidate`，供 SoulAgent 审核深层自我认知、对用户情感、说话语气、请求总体倾向和底线的稳定变化。重大越界、决裂或明确新底线可以快速更新 Soul，普通示好与摩擦需要重复证据。MemoryAgent 和 SoulAgent 都不参与当前回合，不重写回复，也不修改 World 或图片。

SoulAgent 内部按 `Identity＋剧情证据→自我认知→对用户的情感倾向→说话语气与请求总体倾向→底线` 的单向方法论推导，不输出分析过程，不加入反向一致性链，也不读取 `conversation_summary.md`。它输出 `changes` 对象，只包含结论实质变化的 Soul 栏目；未变化栏目由后端保留原文，避免整体重写漂移。只是新增相似例子、换一种说法、补充剧情细节或短暂情绪时不更新，低强度变化需要重复证据，高强度关系或观念转折可以立即更新。

SoulAgent 的每个变化值都是一个中等密度字符串，后端将五个字段渲染为五段正文。Soul 不允许数组、项目符号、具体请求目录、行为实例、身体部位、场景或剧情流水账；每段保留结论、形成依据和对未来语言或判断的影响。旧版结构或虽有五段但短到无法指导主 Agent 的 Soul，在首次周期复核时必须完整重建，即使消息游标已到最新也由内容本身触发提炼，不能因没有新消息或模型返回“无需更新”而跳过；达到指导密度后才允许只更新实质变化栏目。JSON 或字段校验失败时只允许同一 SoulAgent 做一次格式修复，仍失败则保留原文件和游标并返回明确错误分类。写入前校验开始时的 Soul 内容哈希并原子替换，陈旧任务不得覆盖用户手动编辑；成功写入或手动保存后立即失效 Momo 的 System Prompt 缓存。`soul_turns_per_refresh` 控制周期复核，旧 `soul_turns_per_condense` 仅在设置读取边界迁移。

长期记忆与 Soul 的周期刷新都由已完成回合数触发，不使用自然日窗口。两者在 `memory_runtime.json` 中分别维护已复核消息指纹游标，只读取各自游标之后的已完成文本消息；首次从旧机制迁移时，以 token 上限内的最近消息建立当前锚点，之后严格增量推进。一次复核即使没有产生文档变化也会提交游标并清零计数；没有尚未复核消息是“已是最新状态”，不是模型失败。日期命名的对话日记仅保留为可读记录，不再作为 MemoryAgent 或 SoulAgent 的刷新输入。

长期记忆刷新由 MemoryAgent 一次完成新增、事实修订、重复合并、低价值归档和容量评估。模型只返回带稳定记忆 ID 的少量 `add/revise/merge/archive` 操作，确定性后端校验重要度、保护标志、单次收缩比例和旧投影哈希后才写入；它不能返回整份文档覆盖历史，也没有独立的长期记忆压缩任务。`long_term_max_tokens` 默认 5000，是 `long_term.md` 活跃投影的软目标：重要或受保护记忆优先保留，无法安全缩减时允许超限。结构化活跃索引保存在 `long_term_store.json`；被修订、合并、归档或手工替换的原记录追加到 `long_term_archive.jsonl`，操作审计追加到 `long_term_changes.jsonl`。已有纯 Markdown 角色只在实际刷新时导入索引，普通读取不迁移、不回写；手工编辑的 Markdown 始终是下一次刷新的权威基线。

向量召回与长期记忆写入是独立链路。`long_term.md` 每轮从文件读取到动态上下文，因此更新后下一轮自然可见，不依赖 System Prompt 缓存失效。

长期上下文由窗口内完整对话、窗口外 `conversation_summary.md` 连续摘要、`long_term.md` 稳定事实和按需向量细节组成。预算以首步真实 `System + 动态上下文 + tools + 摘要 + 最近对话` 请求估算：低于 `context.max_tokens` 时保留全部未压缩对话；达到该上限时，MemoryAgent 在 Momo 调用前滚动合并最旧的完整对话对，并把有效上下文压回约 `max_tokens * compress_at`。压缩输出有独立摘要预算，摘要正文和游标原子推进；失败结果不提交，且每个角色只允许一个在途压缩任务。

故事运行在独立虚拟时空。真实系统日期、时钟和聊天技术时间戳不注入 Momo、World、MemoryAgent 或 SoulAgent，不参与剧情、状态、关系或里程碑推断。

图片 Skill 固定加载的知识手册只有 `visual_prompting.md`。

## 服务地址和前端模式

后端端口的唯一来源是根目录 `.env` 的 `SERVER_PORT`。启动脚本、前端代理和业务代码不得另行写死端口。

角色“清除记录”以磁盘为事实源，并按角色失效进程缓存。清除前先清掉该角色的图库和会话缓存，随后取得该角色运行锁并等待已登记的后台写入结束，再按既有删除顺序清理目录；文件操作结束后再次失效，避免失败路径继续返回旧视图。前端只在接口明确成功后广播清除完成，图库读取同时使用 `Cache-Control: no-store`。图库缓存问题不改变 `VectorStore` 生命周期和原有角色数据删除顺序。

## 维护入口

| 修改目标 | 主要入口 |
| --- | --- |
| Momo 工具协议与角色行为 | `config/agent.md`、`backend/agents/momo.py` |
| LLM 请求兼容与供应商能力 | `backend/services/llm.py`、`backend/services/llm_compat.py`、`config/llm_profiles.json` |
| ReAct 工具循环和终止事务 | `backend/core/agent_loop.py` |
| World 操作、状态版本和投影 | `backend/core/world.py`、`backend/core/state.py`、`backend/core/wardrobe.py` |
| 生图按需能力与镜头知识 | `config/skills/image_generation/SKILL.md`、`config/knowledge/visual_prompting.md` |
| 图片冻结与提示词 | `backend/core/image_job.py`、`backend/services/prompt_builder.py` |
| 回合持久化与后台任务 | `backend/core/runtime.py` |
| 模型可观察返回日志与上下文占用 | `backend/services/llm.py`、`backend/agents/momo.py`、`frontend/src/components/StatusBar.vue` |
| Soul、长期记忆、摘要压缩和向量 | `backend/agents/soul.py`、`backend/agents/memory.py`、`backend/core/long_term_memory.py`、`backend/core/memory_v3.py`、`backend/core/memory_policy.py`、`backend/core/context.py` |
| ComfyUI 配置和传输 | `backend/services/comfyui.py`、`backend/config.py`、`config/workflow_adapters/` |

## 旧用户数据读取边界

新运行时不保留旧 Agent、旧输出字段或旧生图入口。为避免破坏 `characters/<id>/` 下已有数据，仅在读取边界保留三类保守迁移：旧 `status.md` 的平铺服饰转为分层 wardrobe、旧 profile 的平铺视觉字段转为 `visual_anchor`、旧聊天记录中泄漏的图片 prompt 在展示时清理。这些解析结果不能进入新的模型输出协议，也不能形成第二条状态或生图链路。

## 验证命令

涉及对话、World 或生图链路时运行：

```powershell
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
py scripts/generation_settings_probe.py
py scripts/workflow_adapter_probe.py
py scripts/comfyui_transport_probe.py
py scripts/settings_sync_probe.py
py scripts/backend_smoke.py
```

`performance_cache_probe.py` 同时覆盖向量缓存，以及“已加载图库缓存、存在该角色后台写入时成功清除记录”的回归场景。

`settings_sync_probe.py` 在临时目录中验证 identity 保存会立即失效角色 System Prompt 缓存、profile 保存返回规范化结果，并验证不存在的角色不会因 identity PUT 被隐式创建。

`backend_smoke.py` 需要本地 ComfyUI。提交前还要运行 `py -m compileall -q backend scripts`、`git diff --check` 和 `git status --short`。
