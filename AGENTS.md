# AI_gf_momo 项目协作约束

本文件是本仓库的开发记忆。修改代码前先阅读 [架构索引](docs/ARCHITECTURE_INDEX.md)，并遵守以下约束。

项目级历史决策、已废弃方案和禁止重复引入的模块记录在 [项目级记忆](docs/PROJECT_MEMORY.md)。涉及架构、Agent、状态、对话或生图链路的修改，必须同时阅读该文件和架构索引。

## 修改边界

- 先理解现有调用链和数据契约；不确定的业务语义先询问，不要凭空补设定。
- 只修改完成当前需求所必需的代码；不要顺手重构无关模块。
- 不修改角色 `identity.md` 的内容，除非用户明确要求。角色人格和人设由用户自行维护。
- `characters/*/images/`、`characters/*/vector/`、聊天记录和角色运行状态属于用户数据；除非用户明确要求，不要删除、覆盖、加入提交或用测试污染真实数据。
- 保留仍属于当前架构的公开 API 与 WebSocket 消息。旧模型输出、旧运行时字段和已废弃模块不得以兼容名义留在正常链路；确认仓库内没有调用点后直接删除。已有角色数据只在读取边界做最小迁移解析，不回写、不污染新协议。
- 角色数据只存放于 `characters/<角色>/`；根目录 `data/` 是通用资料目录，角色管理流程不得扫描、移动或删除其内容。
- 前端“清除记录”必须以接口成功响应为准；清除角色记录时，在文件操作前后都要失效该角色的图库和聊天进程缓存，图库接口不得返回浏览器缓存结果。图库缓存问题不得通过改变 `VectorStore` 生命周期或角色数据删除顺序解决。
- 提示词精简原则：删除机制、职责或字段时，直接删除对应内容，不要再添加“不要做什么”“禁止输出什么”或解释已不存在机制的反向说明。仅保留会实际改变当前模型行为且无法由正向职责自然表达的最短硬约束。

## Agent / World / 生图不变量

- 正常对话只有一个控制型 Momo Agent。它基于身份、记忆、对话、用户输入和结构化 World 运行 ReAct 工具循环，自主选择工具，直到 `turn.finalize`。不得在 Momo 回复之后再让第二个 Agent 重新解释剧情或决定状态、生图和镜头。
- 模型调用次数不固定。普通聊天可以一步 finalize；状态变化、生图或错误恢复允许多步。`AgentLoop` 的步数上限只是失控保护，不得改造成盲目固定流水线。
- 每步通过模型原生 `tools/tool_calls` 只调用一个已注册工具；正常链路不得解析回复文本中的 JSON。格式错误仅允许同一个 Momo 修复一次；工具错误必须作为 Observation 返回同一个 Momo，由它重新观察、改参数或改变叙事选择，后端不得猜测意图。
- 同一回合的多步调用必须保留供应商返回的完整 assistant 消息、工具调用 ID 和原生 tool result 链。DeepSeek、MiniMax 等差异只在 LLM 能力适配层整形请求，不得把供应商协议分支渗透到 Momo、World 或生图业务。
- 后端 INFO 日志必须输出每次模型返回中可观察的 `content/tool_calls`，使格式异常可诊断；任何 `reasoning/thinking` 字段和 `<think>` 内容都不得写入日志。
- 每个 Momo 工具步骤发送前，按真实 `messages + tools` 请求体估算输入 token；成功回合通过 `context_usage` WebSocket 消息向前端报告最后一步占设置窗口的比例，并明确这是估算值。`context.max_tokens` 是完整请求的触发上限，`context.compress_at` 是触顶压缩后的目标保留比例。
- `identity.md` 优先于记忆、检索结果和业务知识；业务知识只能补充常识、审美和连续性。
- World Observation 是已经提交的客观事实。历史、记忆、角色惯性和自然语言不得否认或覆盖它。Momo 声称穿衣、脱衣、换装或已经进入不同故事时间、地点、可视环境前，必须先成功调用对应的 `wardrobe.*` 或 `scene.set` 工具。初始化后的普通聊天与 `scene_transition` 都注册 `scene.set`；仅有提议、打算、在途过程或准备动作时不得提前改变场景。
- 模型侧 World 工具必须使用完整严格 schema：`world.initialize`、`wardrobe.remove/wear/replace` 与 `scene.set` 分别注册，参数使用 required、enum、数量约束和 `additionalProperties=false`；不得再次向模型暴露接收自由 operations 的 `world.apply` 小语言。
- World 是机械编码的确定性程序，不理解角色台词、不调用 LLM。模型侧专用工具只在运行时转换为内部原子 World 操作，同时更新 `state_snapshot.json` 和 `status.md`。
- 改变 World 的工具回执必须全部由 `turn.finalize.grounded_receipts` 引用；`observed_world_version` 必须与真实版本一致。若 Agent 未安全 finalize、步数耗尽或异常退出，本轮 World 恢复到回合开始快照。
- `persist_context=false` 的特殊回复不得修改 World、写历史或创建图片。
- Momo 在 `turn.finalize` 输出沉浸式 `reply`、`soul_candidate` 和 `persist_context`。包含旁白和台词时，`reply` 用空行按语义分段。稳定关系、边界或内在立场候选必须由后台 SoulAgent 二次审核后才能刷新 `soul.md`。
- Momo 的 System Prompt 只装配 Agent 协议、`identity.md` 和 `soul.md`。Identity 定义角色是谁；Soul 只用五段短总结定义深层自我认知、对用户的情感倾向、当前说话语气、对用户请求的总体倾向和底线，用于决定本轮说话风格与请求判断基调。`long_term.md` 每轮读取到动态上下文，作为不能覆盖 identity、Soul 或当前 World 的事实记忆参考。
- 手工保存 `identity.md` 或 `soul.md` 后必须立即按角色失效 Momo 的 System Prompt 缓存，下一回合无需重启、清除记录或刷新浏览器即可生效。保存 `profile.json` 时后端返回规范化后的完整 profile，前端据此更新共享角色资料与角色目录对应缓存；所有设置只有在接口成功后才能显示已保存，失败不得伪装成功。
- Momo 每轮结合 Identity、Soul、长期经历和当前对话形成当轮立场。用户请求是提议；以 Soul 的请求总体倾向和底线为基调，再结合角色身份与当前剧情决定同意、附带条件、推迟或拒绝。当前言行可立即改变本轮热情或冷淡程度，普通单次情绪不直接改写持久 Soul。
- SoulAgent 是不参与当前回合的后台更新器，不重写 Momo 回复、不决定 World、生图或镜头。它按 `Identity＋剧情证据→自我认知→对用户的情感倾向→说话语气与请求总体倾向→底线` 的单向方法论内部判断，但不输出推理过程；不加入反向一致性链，也不读取 `conversation_summary.md`。五项 Soul 各自是一段中等密度总结，不得输出列表、具体请求目录、行为实例或剧情流水账；只有人物内心、观念或稳定倾向实质变化时才按栏目更新，大差不差时保持原文。旧版结构或虽有五段但内容过薄、无法指导主 Agent 的 Soul，即使没有游标后的新消息也必须在刷新时完整重建；达到指导密度后才恢复栏目级增量更新。MemoryAgent 不再读写 `soul.md`。Soul 写入必须使用旧内容哈希检查和原子替换，陈旧结果不得覆盖用户手动编辑。
- 长期记忆与 Soul 的周期刷新只按已完成回合数触发，并在 `memory_runtime.json` 中维护互相独立的已复核消息指纹游标。刷新取材只来自游标后的已完成文本消息，不得使用自然日窗口或日期日记；有材料但复核后无稳定变化时仍提交对应游标，没有新消息时作为最新状态清零对应计数。聊天历史必须先落盘，再推进本轮刷新计数。
- MemoryAgent 只在长期记忆的 N 轮周期刷新或手动刷新中工作，不增加 Momo 当前回合的输出字段或模型调用。每次刷新同时依据新增对话、现有活跃记忆和 `long_term_max_tokens` 执行少量 `add/revise/merge/archive` 增量操作，不得返回整份 `long_term.md` 覆盖旧记录，也不另起长期记忆压缩任务。`long_term.md` 是默认 5000 tokens 的活跃投影；容量是软目标，重要或受保护记忆不得为达标而删除，无法安全缩减时允许暂时超限。被修订、合并、归档或手工替换的旧内容写入 `long_term_archive.jsonl`，结构化索引写入 `long_term_store.json`，模型结果必须经过旧内容哈希检查和原子投影写入。
- 向量召回与长期记忆写入是两条独立链路。长期上下文由窗口内完整对话、窗口外 `conversation_summary.md` 连续剧情摘要、`long_term.md` 稳定事实和按需向量细节共同组成。完整首步请求达到 `context.max_tokens` 上限前保留全部未压缩对话；触顶时由 MemoryAgent 在本轮 Momo 调用前滚动合并最旧的完整对话对，使有效上下文回落到约 `max_tokens * compress_at`。摘要和游标同一事务推进，每个角色只能有一个在途压缩任务。
- 生图能力位于 `config/skills/image_generation/SKILL.md`，默认不注入 Momo 上下文且不注册生图工具。Momo 自己判断需要生图时调用 `skill.load(image_generation)`，成功后动态注册 `image.create/image.cancel`，由同一个 Momo 决定画面语义。Image Skill 不是第二个 Agent，不重新解释回复，也不改变 World。
- Momo 的生图语义基线：用户明确希望看见角色或当前情景、服饰或场景已经变化、亲密或色情剧情出现新的可视发展时应生图；日常问候、寒暄和没有新增可视内容的普通聊天不生图。该规则由 Momo 结合完整上下文判断，不得实现为后端关键词、正则或固定会话路由。
- 不提供接收自由 prompt 的旁路生图 API。新的图片只能由安全完成的 AgentLoop 依据冻结 World 创建 ImageJob；历史图片重绘只复用该图片已经冻结的最终 prompt，不读取当前 World，也不形成新的语义决策中心。
- 有服饰或场景变化时，必须先成功提交 World，再用最新 `state_version` 调用 `image.create`。发现还需修改 World 时先 `image.cancel` 撤销待定镜头。图片只在安全 finalize 后形成 ImageJob；回合失败不得残留图片任务。图片、回复和 World 不一致时宁可不生图。
- `image.create` 只提交 `render_intent` 与 `camera/action/environment`。质量词、唯一角色人数性别标签、完整 `role/body/appearance` 和冻结服饰/裸露事实由后端按固定顺序拼接。ImageJob 必须携带创建时冻结的状态快照，后台禁止重新读取最新状态。
- “下一幕”自动或手动构建使用独立 `scene_transition` WebSocket 消息，但只是交给同一个 Momo 的隐藏任务；该任务必须提交新场景，预设指令不得作为用户台词或普通聊天记录持久化，成功后持久化 `scene_divider`。普通聊天可随实际剧情更新场景，但不产生分幕线。
- 新角色和清空记录后的角色必须处于显式 `initialized=false` 的“未构建”状态，不得解释为裸体、空场景或默认服饰。初始模板存于 `profile.json.initial_scene`，编辑模板不改变当前剧情，清空记录不删除模板。
- 未开场阶段只注册 `world.inspect/world.initialize`。第一次 `world.initialize` 必须一次完整覆盖 `upper/lower/legwear/footwear/accessories`（空槽位使用空数组）及分别声明虚拟故事时间、地点的场景；成功后才开放常规工具。初始化或 finalize 失败时不得发送或持久化开场回复与分割线，World 回滚为未构建。
- 新建角色时分别选择角色性别和玩家性别，存入 `profile.json.gender` 与 `user.json.gender`。旧角色缺失字段时保持未设置，不默认角色为女性或玩家为男性。已知角色性别必须在最终角色标签前生成并校正唯一的 `1girl` 或 `1boy`。
- `state_snapshot.json` 是结构化 World 事实，`status.md` 是同步的模型可读投影。场景保存为 `scene.story_time/location/visual_environment`，前两者只服务剧情连续性，只有可视环境进入图片提示词。服饰按 `upper/lower/legwear/footwear/accessories` 分层管理，每件衣物使用一个精简短语（如 `white_lace_panties`），不得把颜色、材质、类型拆成独立生图标签。未知旧标签必须保守保留。
- 心情不属于持久化 World：不得写入 `status.md` 或 `state_snapshot.json`，前端状态栏也不展示；情绪和表情从上下文与当前回复理解。
- 构图中的景别与部位焦点二选一，角度最多一个；明确看某部位时使用 `xx_focus`，无特指部位时才使用 `medium_shot/full_shot` 等景别。动作和环境各允许一段精简英文自然语言，目标分别不超过 25 和 18 个英文词，超长自动压缩而不报错。
- 最终提示词以约 40 个语义单元为 SDXL 编辑目标，不由后端按数量截断；长度不得成为取消图片或对话的原因。禁止数值权重；局部特写不得忽略实际服饰或裸露事实。画面主体始终是角色，玩家不生成第二个人数标签，只通过 POV、局部身体或动作关系出现。
- Image Skill 的提示词知识来自蒸馏后的 `config/knowledge/visual_prompting.md`，不得把 `data/pxlsan-标签选择器-完整内容.xlsx` 或 `data/sex_tag/` 整表注入上下文。
- 故事运行在独立虚拟时空。真实系统时间不得注入 Momo、World、MemoryAgent 或 SoulAgent，不得影响剧情或参与状态判断。聊天技术时间戳可保留用于显示和调度，但不得作为故事时间输入。
- MemoryAgent 与 SoulAgent 不得接收现实日期、时钟或聊天技术时间；重要里程碑只能依据对话明确的故事时间和已发生的故事先后整理，不得补写现实日期。
- 生图服务地址、工作流、模型和可选覆盖参数读取 `config/settings.json` 的全局 `comfyui` 配置。`base_url` 为空时才回退环境变量或 `http://127.0.0.1:8188`；保存地址后下一次图片任务必须重建 HTTP 客户端。
- `root_dir` 是本地 ComfyUI 根目录，工作流从 `<root_dir>/ComfyUI/user/default/workflows` 读取；前端只选择该目录现有 JSON。Momo 不选择工作流或模型。前端空值表示继承工作流默认值；存在 `config/workflow_adapters/<workflow-stem>.json` 时只能修改映射节点。
- ComfyUI 使用同一 `client_id` 的 `/ws` 等待完成，不得恢复固定间隔轮询 `/history`。完成后只读一次 `/history/{prompt_id}`，再通过 `/view` 下载最终图片；二进制预览帧不改变前端当前展示。
- ComfyUI 工作流构建器只消费已经组装完成的最终 prompt，不得自行读取角色资料、状态或追加人物标签；`workflow_dir` 与 `workflow_name` 必须来自当前全局配置，不提供硬编码工作流回退。
- 后端端口的唯一配置来源是根目录 `.env` 的 `SERVER_PORT`；不要在启动脚本、前端代理或业务代码中重新写死业务端口。

## 文档、验证和 Git

- 改动架构、模块职责、数据流、关键契约、配置入口或验证方式时，必须同步更新 `docs/ARCHITECTURE_INDEX.md` 和 `docs/PROJECT_MEMORY.md`。
- 每次实现后至少运行相关离线验证；涉及对话、World 或生图链路时运行：
  - `py scripts/architecture_smoke.py`
  - `py scripts/world_tool_probe.py`
  - `py scripts/react_agent_loop_probe.py`
  - `py scripts/wardrobe_layer_probe.py`
  - `py scripts/turn_transaction_probe.py`
  - `py scripts/long_term_memory_probe.py`
  - `py scripts/soul_agent_probe.py`
  - `py scripts/context_compression_probe.py`
  - `py scripts/performance_cache_probe.py`
  - `py scripts/llm_error_classification_probe.py`
  - `py scripts/runtime_conversation_probe.py`
  - `py scripts/generation_settings_probe.py`
  - `py scripts/workflow_adapter_probe.py`
  - `py scripts/comfyui_transport_probe.py`
  - `py scripts/backend_smoke.py`（需要本地 ComfyUI）
- 保持工作区内已有的用户改动。提交前检查 `git diff --check` 和 `git status --short`；不要使用破坏性的 Git 命令。
