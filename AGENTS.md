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

- 正常对话只有一个控制型 Momo。它基于身份、记忆、对话、用户输入和有效时的当前 World，通过一次 `reply_publish` 发布不可修改的 `reply`、可选 `soul_candidate`，以及生图实际可用时的 `image_intent`；Image Director、WorldProjector 与后台审核器不得重写角色决定。
- 普通聊天采用“单次 Momo 决策 + 薄 Capability Runtime”：前端立即显示单气泡回复；剧情状态追踪有效时，WorldProjector 只根据固定回复和当前 World 做小上下文对账。历史落盘后若达到轮次压缩条件，先完成本轮上下文压缩维护，再发送 `state_ready/done` 并释放角色前台锁。追踪有效时，初始开场与 `scene_transition` 是 World-first 特例；追踪关闭或等待重建时普通聊天走不读取旧 World 的纯文本路径，重新开启后只在下一幕完整重建。
- World 与历史是显式事务屏障，不注册成通用插件。图片、Soul 和周期记忆计数通过真实 Capability Registry 注册 handler、启用条件、阶段与失败策略；日记、向量和上下文压缩是运行时基础设施。禁止保留无人消费、只用于宣称“可插拔”的 manifest 元数据。
- Momo 和 WorldProjector 各自只允许一次当前注册的原生 tool_call，格式或严格参数错误各自只修复一次。WorldProjector 不是剧情决策中心，不读取长期记忆或历史，也不能改写固定回复。
- DeepSeek、MiniMax 等供应商差异只在 LLM 能力适配层整形请求，不得渗透到 Momo、Capability Runtime、World 或生图业务。
- 后端 INFO 日志必须输出每次模型返回中可观察的 `content/tool_calls`，使格式异常可诊断；任何 `reasoning/thinking` 字段和 `<think>` 内容都不得写入日志。
- Momo 发送前按真实 `messages + tools` 请求体估算输入 token；在模型请求发出前通过 `context_usage` WebSocket 消息报告并持久化最近一次 `used_tokens`，明确它只用于界面展示上下文 xK，不设置上限、不拒绝请求也不参与压缩。WorldProjector 使用固定回复与当前 World；Image Director 使用最近 5 轮已完成原始对话、固定回复与冻结 World。两者均不重新检索或装配长期上下文。
- `identity.md` 优先于记忆、检索结果和业务知识；业务知识只能补充常识、审美和连续性。
- World Observation 是回合开始或最近一次工具提交后的客观事实。Momo 的回复正文 必须准确描述本轮实际发生到什么程度；已经完成的服饰或场景变化必须写清回合结束状态，进行中的动作不得伪装成完成。进行中的可视动作可以请求图片，但 World 保持尚未改变的事实，Image Director 只能呈现 正文所述进度与冻结 World 一致的当前帧。
- 剧情状态追踪有效时，`reply_publish` 后存在不可跳过的 World 对账义务：WorldProjector 输入只含固定回复正文 与当前 World，通过严格 `world_project` 输出 wardrobe/scene 完整投影或 `null`。确定性 reducer 校验 `expected_version` 并原子更新状态；无变化也必须通过双 `null` 明确完成对账。追踪关闭或等待重建的普通回合不得读取、注入或更新旧 World。
- 开场/转场的预建立使用严格 `world_project`：开场完整返回五槽服饰与场景，转场必须返回新场景且无换装时 wardrobe 为 `null`。预建立后不再执行回复后的 World 对账。
- Momo 在 `reply_publish` 输出单个非空正文 `reply` 与 `soul_candidate`，生图开启时还输出布尔 `image_intent`。动作与台词自然分段，前端在一个气泡中保留正文换行。工具输出预算保持约 2048，避免 JSON 截断。`image_intent` 只决定是否交付图片，不含原因、镜头或提示词。`soul_candidate` 只有在本轮为深层自我认知、稳定情感、默认语气、请求总体倾向或底线提供明确且稳定的变化证据时才填写一句；普通开心、生气、调情、分歧、单次请求及与当前 Soul 大差不差的表现必须为 `null`。候选只描述可能变化，不总结整份 Soul，仍需 SoulAgent 二次审核。
- Momo 的 System Prompt 只装配 Agent 协议、`identity.md` 和 `soul.md`。Identity 定义角色是谁；Soul 只用五段短总结定义深层自我认知、对用户的情感倾向、当前说话语气、对用户请求的总体倾向和底线，用于决定本轮说话风格与请求判断基调。`memory.long_term_memory_enabled` 开启时，`long_term.md` 每轮读取到动态上下文，作为不能覆盖 identity、Soul 或当前 World 的事实记忆参考；关闭时不得读取或注入。
- 手工保存 `identity.md` 或 `soul.md` 后必须立即按角色失效 Momo 的 System Prompt 缓存，下一回合无需重启、清除记录或刷新浏览器即可生效。保存 `profile.json` 时后端返回规范化后的完整 profile，前端据此更新共享角色资料与角色目录对应缓存；所有设置只有在接口成功后才能显示已保存，失败不得伪装成功。
- Momo 每轮结合 Identity、Soul、长期经历和当前对话形成当轮立场。用户请求是提议；以 Soul 的请求总体倾向和底线为基调，再结合角色身份与当前剧情决定同意、附带条件、推迟或拒绝。当前言行可立即改变本轮热情或冷淡程度，普通单次情绪不直接改写持久 Soul。
- SoulAgent 是不参与当前回合的后台更新器，不重写 Momo 回复、不决定 World、生图或镜头。即时审核只由非空 `soul_candidate` 触发，另保留低频周期审计；不得每轮反思。它按 `Identity＋剧情证据→自我认知→对用户的情感倾向→说话语气与请求总体倾向→底线` 的单向方法论内部判断，但不输出推理过程；不加入反向一致性链，也不读取 `conversation_summary.md`。五项 Soul 各自是一段中等密度总结，不得输出列表、具体请求目录、行为实例或剧情流水账；只有人物内心、观念或稳定倾向实质变化时才按栏目更新，大差不差时保持原文。旧版结构或虽有五段但内容过薄、无法指导主 Agent 的 Soul，即使没有游标后的新消息也必须在刷新时完整重建；达到指导密度后才恢复栏目级增量更新。MemoryAgent 不再读写 `soul.md`。Soul 写入必须使用旧内容哈希检查和原子替换，陈旧结果不得覆盖用户手动编辑。
- 长期记忆与 Soul 的周期刷新只按已完成回合数触发，并分别读取前端配置的 `long_term_turns_per_refresh` 与 `soul_turns_per_refresh`；两者独立计数，`0` 分别关闭对应自动刷新，业务链路和提示词不得固定轮数。`memory_runtime.json` 维护互相独立的已复核消息指纹游标。刷新取材只来自游标后的已完成文本消息，不得使用自然日窗口或日期日记；有材料但复核后无稳定变化时仍提交对应游标，没有新消息时作为最新状态清零对应计数。聊天历史必须先落盘，再推进本轮刷新计数。
- World 成功提交后仍须等待本轮聊天历史成功落盘；若本轮触发上下文压缩，还须等待摘要与游标原子提交后再发送 `state_ready/done` 并释放角色前台锁。历史是下一轮权威上下文，不得降级为可能与下一轮竞态的低优先级后台写入。前端可立即显示回复并允许提前输入，并在压缩阶段显示明确状态，但在 `state_ready` 前不得发送下一轮，也不建立消息队列。
- 只允许用户删除或重新生成最新一个普通聊天回合。每个新普通回合使用稳定 `turn_id` 并覆盖保存一份有界的回合前检查点；不得为所有历史无限复制状态。永久档案以追加 retract/reinstate 控制表达有效消息，热历史是其投影。删除必须在角色锁内等待后台任务，恢复回合前 World、故事运行状态、Soul、Long-term、摘要和记忆游标，并撤销该轮图片历史与确定性向量；重新生成失败必须恢复旧回复及其完成态。手工编辑后的 Soul/Long-term 不得被检查点覆盖。开场、转场和中间回合不支持修订。
- 每个角色以 `memory/chat_archive.jsonl` 保存只追加的永久聊天档案，`chat_history.json` 只是前端和热路径最近 1000 条消息窗口。普通回复、开场、转场和图片记录必须由后端统一追加档案，前端不得作为权威写入方。旧角色首次启动只用当前仍保留的热历史引导档案，不虚构已被旧上限裁掉的数据；清除角色记录时两者一并清除。向量和 Long-term 的断点补录只读取永久档案。
- `memory.long_term_memory_enabled` 是长期记忆总开关；新安装默认关闭，旧配置缺失该字段时保持原行为。关闭时 Momo、SoulAgent、自动计数和手工 MemoryAgent 复核全部短路，磁盘 Markdown、索引和复核游标原样保留；重新开启后从永久聊天档案的断点游标继续分批复核关闭期间历史。开启后 MemoryAgent 只在手动刷新、断点补录或达到前端配置的 `long_term_turns_per_refresh` 时工作，Momo 当前回合不注册长期记忆候选工具。周期到达只是审计机会，不是写入配额；没有明确长期价值时必须输出空 operations。`long_term.md` 保持可手工编辑的 Markdown，只使用“用户喜好、与用户的关系、重要事件、事实与约定”四类栏目，每条只表达一个长期结论。每次刷新依据新增对话、现有活跃记忆和 `long_term_max_tokens` 执行少量 `add/revise/merge/archive` 增量操作，不得返回整份文件覆盖旧记录，也不另起长期记忆压缩任务。容量是软目标，重要或受保护记忆不得为达标而删除，无法安全缩减时允许暂时超限。被修订、合并、归档或手工替换的旧内容写入 `long_term_archive.jsonl`，结构化索引写入 `long_term_store.json`，模型结果必须经过旧内容哈希检查和原子投影写入。
- 向量召回与长期记忆写入是两条独立链路。长期上下文由最近完整对话、窗口外 `conversation_summary.md` 事实型剧情交接摘要、开启时的 `long_term.md` 稳定锚点和按需向量细节共同组成。上下文压缩只按前端配置的 `context.history_turns_before_compression` 与 `context.history_turns_to_keep` 工作：达到已完成剧情回合数后，在当前回复、World 与历史提交之后，把最旧的完整回合滚动合并进摘要并保留最近配置轮数全文；开场与转场各算一个 assistant 完成回合，失败或未发布消息不计数。摘要固定维护“已发生的关键剧情、关键认知与信息、未完成事项、摘要边界状态”，保留因果与交接事实，丢弃文学复述、重复台词、无后果细节及 World 重复状态；Long-term 开启时只作为去重参考，关闭时摘要仍独立维持剧情连续性。连接或切换角色时若存量完整历史已达到阈值，必须在角色锁内显示压缩阶段并执行一次追赶压缩，不能等待新回合。设置值必须原样校验，不能偷偷修正，也不能施加业务层固定上限；旧 `compress_at` 与 `context.max_tokens` 在读取边界直接丢弃。摘要和游标同一事务推进，失败时保留完整历史并在后续回合或连接维护时重试。
- `memory.vector_memory_enabled` 是向量记忆唯一总开关，新安装默认关闭。关闭时召回、同步索引和 VectorStore 构造全部短路，并清空进程内待写队列与实例缓存；不得删除角色磁盘上的既有向量目录或推进断点游标。重新开启后复用已有索引，从永久聊天档案的 `vector_indexed_through_fingerprint` 分批补录关闭期间历史；每轮使用确定性 ID 幂等 upsert，成功后才原子推进游标。旧随机 ID 索引在首次迁移时锚定当前档案末尾，避免整库重复。旧 `vector_recall_enabled` 只允许在设置读取边界迁移。
- 生图开关与剧情状态追踪开关都在回合开始时冻结。Momo 的简短生图判断规则直接写入 `config/agent.md`，由 `image_intent` schema 是否存在决定是否适用；不得再增加单独决策卡、运行时提示词拼装或 manifest 提示词映射。Image Director 的完整镜头教程收敛于唯一的 `config/image_prompting_agent.md`，只在后台调用时读取。自动生图只有在配置开启且本轮拥有有效或刚重建的 World 时生效；否则 `reply_publish` 不包含 `image_intent`，也不启动任何图片调用。已有图片的手动重新生成不受影响。
- Momo 的生图语义基线：用户明确希望看见角色、部位或当前情景时，只有角色已经答应且固定回复正文实际展示才生图；拒绝、推迟或仅台词调侃时不生图。新的地点/时间段/舞台、显著服饰或身体展示、关键动作，以及接吻、敏感接触、脱衣裸露、口交、足交、性交、体位变化、插入、高潮、射精和事后状态等新的亲密或色情可视发展应生图。普通寒暄、日常小动作、仅语言暗示和重复画面不生图。Momo 结合完整语义判断，不得使用关键词或正则路由；但 WorldProjector 确认场景实际改变时，Runtime 必须以结构化 `scene_changed` 保证图片请求。
- 不提供接收自由 prompt 的旁路生图 API。`image_intent=true` 或已提交 World 的 `scene_changed=true` 时，Image Director 在后台读取最近 5 轮已完成原始对话、固定回复、冻结 World、受保护人物视觉锚点和其唯一完整提示词，通过 `image_direct` 生成 `render_intent + camera/action`。最近对话只提供动作、姿势与交互连续性，不做摘要或类型提取。Director 不能改变回复、World 或生图决定；人物外貌、衣物、裸露、地点和环境全部由后端从人物锚点与冻结 World 拼接。
- ImageJob 必须携带创建时冻结的状态快照。质量词、唯一角色人数性别标签、完整 `role/body/appearance` 和冻结服饰/裸露事实由后端按固定顺序拼接；图片、回复和 World 不一致时宁可不生图。
- “下一幕”自动或手动构建使用独立 `scene_transition` WebSocket 消息，并交给同一个 Momo 的隐藏任务。它先提交新场景，再基于新 World 生成回复；预设指令不得作为用户台词或普通聊天记录持久化，成功后持久化 `scene_divider`。普通聊天可随实际剧情更新场景，但不产生分幕线。
- 新角色和清空记录后的角色必须处于显式 `initialized=false` 的“未构建”状态，不得解释为裸体、空场景或默认服饰。初始模板存于 `profile.json.initial_scene`，编辑模板不改变当前剧情，清空记录不删除模板。
- 未开场且剧情状态追踪开启时，先由同一个 Momo 通过 `world_project` 一次完整建立五槽服饰、故事时间、地点与环境，再把已提交 World 重新装配给回复阶段。追踪关闭时直接生成纯文本开场并把 `story_started` 提交为真，但 World 保持未初始化。开场或重建转场在回复交付前失败必须恢复回合开始的 World 与故事运行状态，不持久化历史或启动生图。
- 新建角色时分别选择角色性别和玩家性别，存入 `profile.json.gender` 与 `user.json.gender`。旧角色缺失字段时保持未设置，不默认角色为女性或玩家为男性。已知角色性别必须在最终角色标签前生成并校正唯一的 `1girl` 或 `1boy`。
- `state_snapshot.json` 是结构化 World 事实，`status.md` 是同步的模型可读投影；`memory/story_runtime.json` 独立保存故事是否开始及最后一次有效 World 修订号，不得把运行模式混入 World 事实。场景保存为 `scene.story_time/location/visual_environment`，前两者只服务剧情连续性，可按剧情语言表达；只有可视环境进入图片提示词，因此 `visual_environment` 每项必须是简洁英文可视短语，并在 reducer 提交边界拒绝中文。服饰按 `upper/lower/legwear/footwear/accessories` 分层管理，每件衣物使用一个精简短语（如 `white_lace_panties`），不得把颜色、材质、类型拆成独立生图标签。未知旧标签必须保守保留。
- 心情不属于持久化 World：不得写入 `status.md` 或 `state_snapshot.json`，前端状态栏也不展示；情绪和表情从上下文与当前回复理解。
- 构图中的景别与部位焦点二选一，角度最多一个；明确看某部位时使用 `xx_focus`，无特指部位时才使用 `medium_shot/full_shot` 等景别。动作和环境各允许一段精简英文自然语言，目标分别不超过 25 和 18 个英文词，超长自动压缩而不报错。
- 最终提示词以约 40 个语义单元为 SDXL 编辑目标，不由后端按数量截断；长度不得成为取消图片或对话的原因。禁止数值权重；局部特写不得忽略实际服饰或裸露事实。画面主体始终是角色，玩家不生成第二个人数标签，只通过 POV、局部身体或动作关系出现。
- Image Director 的提示词知识收敛在 `config/image_prompting_agent.md`，不得把 `data/pxlsan-标签选择器-完整内容.xlsx` 或 `data/sex_tag/` 整表注入上下文。
- 故事运行在独立虚拟时空。真实系统时间不得注入 Momo、World、MemoryAgent 或 SoulAgent，不得影响剧情或参与状态判断。聊天技术时间戳可保留用于显示和调度，但不得作为故事时间输入。
- MemoryAgent 与 SoulAgent 不得接收现实日期、时钟或聊天技术时间；重要里程碑只能依据对话明确的故事时间和已发生的故事先后整理，不得补写现实日期。
- 生图服务地址、工作流、模型和可选覆盖参数读取 `config/settings.json` 的全局 `comfyui` 配置。`base_url` 为空时才回退环境变量或 `http://127.0.0.1:8188`；保存地址后下一次图片任务必须重建 HTTP 客户端。
- `root_dir` 是本地 ComfyUI 根目录，工作流从 `<root_dir>/ComfyUI/user/default/workflows` 读取；前端只选择该目录现有 JSON。Momo 不选择工作流或模型。前端空值表示继承工作流默认值；存在 `config/workflow_adapters/<workflow-stem>.json` 时只能修改映射节点。
- ComfyUI 使用同一 `client_id` 的 `/ws` 等待完成，不得恢复固定间隔轮询 `/history`。完成后只读一次 `/history/{prompt_id}`，再通过 `/view` 下载最终图片；二进制预览帧不改变前端当前展示。
- ComfyUI 工作流构建器只消费已经组装完成的最终 prompt，不得自行读取角色资料、状态或追加人物标签；`workflow_dir` 与 `workflow_name` 必须来自当前全局配置，不提供硬编码工作流回退。
- 后端端口的唯一配置来源是根目录 `.env` 的 `SERVER_PORT`；不要在启动脚本、前端代理或业务代码中重新写死业务端口。
- `启动.bat` 与 `开发启动.bat` 必须使用项目根目录 `.venv` 内的 Python；首次启动自动创建并安装 `requirements.txt`，不得回退到全局 Python 包。

## 文档、验证和 Git

- 改动架构、模块职责、数据流、关键契约、配置入口或验证方式时，必须同步更新 `docs/ARCHITECTURE_INDEX.md` 和 `docs/PROJECT_MEMORY.md`。
- 每次实现后至少运行相关离线验证；涉及对话、World 或生图链路时运行：
  - `py scripts/architecture_smoke.py`
  - `py scripts/world_tool_probe.py`
  - `py scripts/world_tracking_toggle_probe.py`
  - `py scripts/momo_reply_publish_probe.py`
  - `py scripts/wardrobe_layer_probe.py`
  - `py scripts/turn_transaction_probe.py`
  - `py scripts/turn_revision_probe.py`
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
