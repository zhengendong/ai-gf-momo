# AI_gf_momo 项目级记忆

本文记录已经形成的架构决策、废弃方案和禁止重复引入的设计。当前模块和验证入口见 `docs/ARCHITECTURE_INDEX.md`。

## 当前架构基线

当前主链路是：

```text
用户输入 → 同一个 Momo ReAct Agent → 工具调用与 Observation → turn.finalize
                                      ├→ 确定性 World
                                      └→ 按需 Image Generation Skill → 冻结 ImageJob
```

- Momo 是当前回合唯一的语义中心和 workflow 控制者。它同时理解角色、用户、剧情、World 和生图意图；没有第二个 Agent 在回复之后重新解释语义。
- 交互次数不固定。普通聊天可以一步 finalize；改变世界、调用生图或纠正工具错误时可以多步，默认总步数上限为 8。
- 每一步通过模型原生 `tools/tool_calls` 只执行一个函数调用，结果作为 Observation 回到同一个 Momo。正常链路不解析回复文本中的 JSON；多个或缺失 tool call、未知函数和非法参数失败。格式异常允许同一 Momo 修复一次；业务错误不靠后端猜测，而是返回 Agent 自主处理。
- 多步调用保留供应商返回的完整 assistant message、reasoning 字段、tool call ID，并用原生 tool result 继续同一消息链，不把工具历史重写成 User Prompt。供应商差异集中在 `llm_compat.py`：DeepSeek 省略 thinking mode 拒绝的 `tool_choice`，MiniMax 使用 required 与 reasoning 分离；上层 Momo 工具语义保持唯一。
- LLM 服务在 INFO 日志记录每次模型返回的可观察 `content/tool_calls`，以便直接诊断格式异常；日志必须剔除 reasoning/thinking 字段和 `<think>` 内容，隐藏推理只保留在供应商原生回合链中。
- 未初始化阶段只注册严格的 `world.initialize` 与观察工具；成功后普通聊天和独立 `scene_transition` 任务都注册 `wardrobe.remove/wear/replace`、`scene.set`、Skill 和 finalize。`image.create/image.cancel` 仅在同一个 Momo 成功 `skill.load(image_generation)` 后动态注册。供应商安全函数名在边界映射为项目领域工具名。
- `turn.finalize` 是唯一成功终点。若步数耗尽、异常退出或没有安全 finalize，本轮已提交的 World 修改恢复到回合开始快照。
- MemoryAgent 只负责后台事实记忆审核和上下文压缩；SoulAgent 只维护未来回合使用的五段 Soul 总结；ComfyUI 管线只执行冻结的 ImageJob。它们不参与当前回合决策，也不重写 Momo 回复。
- 新图片不存在自由 prompt REST 入口。图片只来自 Momo 安全 finalize 后的冻结 ImageJob；历史重绘仅复用原图冻结 prompt。ComfyUI 执行层不读取当前角色或 World 补充语义。
- 兼容只存在于已有角色数据的读取边界，不扩展到模型输出、运行时字段、旧模块或旧 API。旧数据解析不得回流成第二套正常协议。

## 角色与设置保存同步

- `identity.md` 和 `soul.md` 属于 Momo 稳定 System Prompt 的缓存输入。手工保存成功后必须按角色失效该缓存，使下一回合直接生效；不得要求用户重启应用、刷新浏览器或清除聊天记录。
- `long_term.md` 和 `user.json` 每轮动态读取，不为它们增加额外的 Momo 缓存或刷新 Agent。
- `profile.json` 保存接口返回后端规范化后的完整 profile。前端只用这份成功响应更新共享 profile 和角色目录对应项，不做全量轮询，也不引入第二套角色状态源。
- 所有设置保存都以 HTTP 成功响应为准。请求失败时必须保留可编辑内容并明确反馈错误，不能显示“已保存”、关闭编辑状态或提前覆盖本地已保存快照。
- 同步修复不得改动 MemoryAgent、SoulAgent、World、生图、清除记录和上下文压缩链路；回归验证使用 `scripts/settings_sync_probe.py` 的临时角色目录，禁止测试污染真实 `characters/*` 数据。

## 清除记录与图库缓存

- 角色图库的持久事实是 `characters/<角色>/images/_history.json`，进程内 `_histories` 只能是可失效缓存。
- 清除记录必须在文件操作前后分别失效该角色的图库缓存和 Runtime 会话缓存，不能等所有目录成功删除后才清缓存。
- 前端必须检查清除接口响应；失败时显示错误，不能仍广播“已清除”。图库请求禁用浏览器缓存。
- 图库缓存问题不得改变 `VectorStore` 生命周期或原有角色数据删除顺序。清除记录必须取得该角色运行锁并等待已登记的后台写入结束，不得与向量、记忆、图片或历史写入并发删除同一角色目录。
- `scripts/performance_cache_probe.py` 固化图库缓存与后台写入回归：历史已进入进程缓存、角色存在待完成后台写入时，成功清除必须立即返回零条且无需重启应用。

## World 决策

- `state_snapshot.json` 是版本化结构化事实源，`status.md` 是同事务生成的可读投影。
- World 是确定性程序，不理解台词、不调用 LLM、不补全意图。它只校验和执行 Momo 明确提交的 `wardrobe.*` 与 `scene.set` 操作。
- 自然语言不改变世界。Momo 想声称脱衣、穿衣、换装或到达新地点时，必须先调用对应的严格 World 工具，观察成功回执，再 finalize。
- 模型不再构造自由 `operations` 数组。`world.initialize`、`wardrobe.remove/wear/replace` 和 `scene.set` 使用互相独立、`additionalProperties=false` 的严格 schema；运行时把合法参数转换为内部确定性操作，并以 `expected_version` 防止陈旧写入。
- 所有实际改变 World 的 receipt 必须被 `turn.finalize.grounded_receipts` 引用；最终观察版本必须与真实版本一致。
- `persist_context=false` 的回复不能修改 World，也不能创建图片。
- 心情、表情和轻微姿势不属于持久 World；只由当前上下文表达。
- 场景使用结构化 `scene.story_time/location/visual_environment`。剧情时间和地点不直接进入生图，只有最多三个可直接呈现的英文环境短语进入图片提示词；旧 `scene_tags` 只在读取边界按既有顺序解释，不作为新运行时协议写回。

## 服饰与裸露不变量

- 服饰使用 `upper/lower/legwear/footwear/accessories` 五个简化槽位，每个槽位内部从内到外排序。
- 每件衣物从状态建模开始就用一个精简短语，如 `white_lace_panties`；颜色、材质、类型不能拆成互相独立的事实。
- Bra 和内裤属于 `upper/lower` 的内层类别，不新增顶层槽位。同一件连体衣物可用同一 ID 占多个槽位。
- `legwear` 与 `footwear` 独立。两者都空才投影 `barefoot`；四个衣物槽均空时只投影 `completely_nude`。
- `topless`、`bottomless`、`completely_nude` 是从冻结服饰机械计算的事实，局部特写也不能省略。
- 未知旧标签保留在 `legacy_visible`，不能据此激进推断裸露。
- `no_bra/no_panties` 仅作内部连续性事实，不进入前端或最终图片提示词。

## 生图决策

- 生图能力默认不进入 Momo 上下文。Momo 根据语义基线决定：用户明确希望看见、服饰或场景已变化、亲密或色情剧情出现新的可视发展时生图；日常寒暄或没有新增可视内容时不生图。需要时先 `skill.load(image_generation)`，再调用 `image.create`。
- Image Skill 是同一个 Momo 的按需能力，不是另一个 Agent。它不重新解释回复，不改变 World，也不猜服饰和场景。
- Momo 根据完整对话含义、角色意图、当前剧情和 World 自己决定是否生图以及画面语义与 `render_intent`，因此聊天、状态行为和画面意境位于同一语义空间。后端不使用关键词、固定句式或旁路分类器替它作出生图决定。
- 有服饰或场景变化时必须先提交 World，再基于最新 `state_version` 创建图片。
- `image.create` 只在回合中校验并冻结镜头意图；ImageJob 在安全 finalize 时才创建。Momo 可用 `image.cancel` 撤销待定镜头后继续修改 World；失败或回滚的回合不生成图片。
- ImageJob 携带创建时冻结的快照，后台禁止重新读取最新状态。
- 图片、回复和 World 无法一致时宁可取消图片，也不能生成已知错误画面。

## 提示词基线

- 最终顺序：质量词 → 唯一角色性别人数标签 → 完整 `role/body/appearance` → 冻结服饰与裸露 → 构图视角 → 姿势动作 → 环境光线。
- 人物外貌、人数性别标签、服饰和裸露由后端从资料与冻结 World 固定拼接；Momo 的 Image Skill 只提交 `camera/action/environment` 和不直接入 prompt 的 `render_intent`。
- 角色是唯一画面主体。玩家只通过 POV、局部身体或动作关系出现，不增加第二个人数标签。
- 角色性别来自 `profile.json.gender`，玩家性别来自 `user.json.gender`；旧角色缺失时保持未设置。已知角色性别只允许唯一 `1girl` 或 `1boy`。
- `camera.view` 中部位焦点和景别二选一，角度最多一个。明确观看某部位使用 `xx_focus`，否则才使用景别。
- 动作自然语言目标不超过 25 个英文词，环境目标不超过 18 个英文词；超长只压缩，不取消任务。
- 最终提示词约 40 个语义单元是编辑目标，不是后端硬上限。禁止数值权重，`rating:*` 不进入协议或最终提示词。
- 原始标签表和 `data/sex_tag/` 不整表注入上下文；图片 Skill 只加载蒸馏后的 `config/knowledge/visual_prompting.md`。

## 初始场景与下一幕

- 新角色和清空记录后的角色必须是显式 `initialized=false`。未构建不等于裸体、空服饰槽或默认场景。
- 初始模板存于 `profile.json.initial_scene`。编辑模板不改变当前剧情；清空记录不删除模板。
- 开场仍由同一个 Momo 控制。未初始化时只提供 `world.inspect/world.initialize`；`world.initialize` 一次完整提交五个服饰槽位以及分开的故事时间、地点和最多三个可视环境事实，成功后才开放常规工具。
- 初始化或 finalize 失败时，回滚至未构建状态，不发送或持久化开场回复与“故事开始”分割线。
- 普通聊天从当前 World 连续推进并注册 `scene.set`。提议、打算、在途过程和准备动作保留当前场景；实际到达新地点、故事时间明确推进或可视环境改变时，必须先提交完整场景再在回复中写成已经发生。
- “下一幕”使用独立 `scene_transition` WebSocket 消息，仍只是 Momo 的隐藏任务；它必须提交新场景，不作为用户台词或普通聊天记录持久化，成功后写 `scene_divider`。普通聊天中的场景更新不写分幕线。

## 记忆边界

- `identity.md` 优先于记忆、召回结果和通用知识；角色身份内容由用户维护。
- Momo 的 System Prompt 只承载 Agent 协议、`identity.md` 和 `soul.md`。Identity 定义角色是谁；Soul 只含深层自我认知、对用户的情感倾向、当前说话语气、对用户请求的总体倾向和底线五段短总结。`long_term.md` 放在每轮动态上下文中，只作为事实记忆参考，不获得与角色定义相同的指令优先级，也不能覆盖当前 World。
- Momo 每轮结合 Identity、Soul、长期经历与当前对话形成当轮立场。Soul 的情感和语气决定说话基调，请求总体倾向和底线决定同意或拒绝的默认方向，Momo 再结合 Identity 与当前剧情完成本轮判断。当前言行可立即改变本轮热情或冷淡程度，普通单次情绪不直接改写持久 Soul。
- 长期事实只由后台 MemoryAgent 在 N 个已完成回合后的周期刷新或手动刷新中维护。它读取游标后的新对话和现有活跃记忆，在同一次调用中完成新增、修订、去重合并、低价值归档和容量评估，不给 Momo 增加额外输出字段或模型调用。
- MemoryAgent 只返回 `add/revise/merge/archive` 增量操作，不能整份覆盖 `long_term.md`。`long_term_max_tokens` 默认 5000，是活跃投影的软目标；重要或受保护记忆优先保留，不能安全压缩时允许暂时超限，不另起长期记忆压缩任务。
- `long_term.md` 是每轮读取的简洁活跃投影；`long_term_store.json` 保存稳定 ID、重要度和保护状态；被修订、合并、归档或手工替换的原记录进入 `long_term_archive.jsonl`，操作进入 `long_term_changes.jsonl`。写入前校验旧投影哈希，旧结果不能覆盖用户手工编辑。已有角色只在实际刷新时导入结构化索引，读取本身不迁移。
- Momo 在 `turn.finalize` 产生的 `soul_candidate` 只是五项 Soul 内容的稳定变化线索，必须由后台 SoulAgent 依据原始对话独立审核。重大越界、决裂和明确新底线可以快速改变 Soul；普通示好、摩擦和单次请求需要重复证据。
- MemoryAgent 不再读取或写入 `soul.md`。SoulAgent 不写用户偏好、约定、事件、具体请求、行为实例、场景或服饰，也不输出列表；它不参与当前回合，不决定 World、生图或回复。
- 向量召回只提供当前回合参考；它与长期记忆写入是独立链路。
- 长期上下文由窗口内完整对话、窗口外 `conversation_summary.md` 连续摘要、`long_term.md` 稳定事实和按需向量细节组成。
- `context.max_tokens` 是完整首步请求的触发上限，`context.compress_at` 是触顶后的目标保留比例，不是提前触发点。低于上限时保留全部未压缩对话；触顶时 MemoryAgent 在 Momo 调用前合并最旧的完整对话对，使有效上下文回落到约 `max_tokens * compress_at`。摘要和游标原子推进，每个角色只允许一个在途任务，过期结果不得覆盖新状态。
- SoulAgent 按 `Identity＋剧情证据→自我认知→情感倾向→说话语气与请求总体倾向→底线` 的单向方法论内部判断，不输出推理过程，不做反向一致性链，也不读取 `conversation_summary.md`。输出只包含实质变化的字段，后端保留其他段落原文；每段是包含结论、依据和行为影响的中等密度总结，不得罗列。
- Soul 更新门槛高于事实记忆：只有人物内心、观念、对用户的稳定感情、默认语气、请求总体倾向或底线发生方向或强度变化时才更新。新增相似例子、同义改写、剧情细节和短暂情绪不更新；低强度信号需要重复证据，高强度转折可立即更新。
- Soul 写入前校验旧内容哈希并原子替换，陈旧任务不能覆盖手动编辑。成功更新或手动保存 Soul 后，Momo 的 System Prompt 缓存立即失效；`long_term.md` 每轮动态读取，无需失效缓存。
- 旧版结构或虽有五段但内容过薄、无法指导主 Agent 的 Soul，首次周期复核必须完整重建；即使消息游标已到最新，内容本身也必须触发提炼，模型返回“无需更新”不能跳过。达到指导密度后恢复栏目级增量更新。Soul 输出解析或字段校验失败时允许一次同模型格式修复，失败、内容拦截、上下文拒绝和写入错误必须分别报告，且都不得推进消息游标。
- Soul 周期复核使用 `soul_turns_per_refresh`；旧 `soul_turns_per_condense` 只在设置读取边界迁移，不作为新配置写回。
- 长期记忆与 Soul 都按已完成回合数触发刷新，并分别用 `memory_runtime.json` 中的消息指纹游标增量取材；禁止重新引入 `condensation_days`、自然日窗口或日期日记取材。旧角色首次刷新从 token 上限内的最近已完成消息建立锚点，后续只处理各自游标之后的消息。
- 已完成复核但文档不变时仍提交对应游标；没有尚未复核消息属于成功的最新状态。聊天历史必须先落盘，再推进本轮刷新计数，避免周期任务漏读刚完成的回合。
- 真实系统日期、时钟和聊天技术时间戳不进入 Momo、World、MemoryAgent 或 SoulAgent，不参与故事时间、关系和里程碑推断。

## 生图配置与传输

- 生图地址、工作流、模型和覆盖参数统一读取 `config/settings.json.comfyui`。`base_url` 为空才回退环境变量或 `http://127.0.0.1:8188`。
- 保存新地址后下一次图片任务必须重建 HTTP 客户端。
- `root_dir` 指向本地 ComfyUI 根目录，工作流读取 `<root_dir>/ComfyUI/user/default/workflows`。
- 前端空值表示继承工作流节点默认值。存在 `config/workflow_adapters/<workflow-stem>.json` 时只能修改映射节点。
- 任务通过同一 `client_id` 的 `/ws` 等待完成，不恢复固定轮询 `/history`；完成后只读一次 `/history/{prompt_id}`，再 `/view` 下载。

## 已废弃、禁止重新引入的方案

- 禁止恢复“聊天 Agent 先生成完整回复，再由独立视觉导演猜回复含义”的双语义中心主链。
- 禁止恢复固定的一次 Momo + 一次视觉导演流水线；工具步骤应由 Momo 根据 Observation 自主决定。
- 禁止让后端 NLP/状态机从自然语言自动判断“这句话是否脱了衣服”。World 只执行结构化操作。
- 禁止在模型失败后追加 state-only、图片兜底或另一个模型调用去猜未验证状态。
- 禁止让 SoulAgent 进入当前回合、重写 Momo 回复或替 Momo 决定接受与拒绝；它只能更新后续回合使用的 Soul。
- 禁止把完整质量词、外貌锚点、服饰或裸露事实交给模型重复维护；这些由后端可靠拼接。
- 禁止让后台图片任务重新读取最新 World，否则会破坏创建时冻结语义。

## 性能基线

- 一轮内复用已装配的持久化聊天历史和最终提示上下文，避免重复读取和重复组装。
- 每个 Momo 步骤对实际 `messages + tools` 请求体做一次本地 token 估算，安全结束后以 `context_usage` 推送最后一步的窗口占用和触顶后的目标水位；这是前端观测指标，不替代供应商精确 usage。压缩调度使用相同估算口径计算首步完整请求。
- 用户消息与角色回复批量写入；聊天、向量、记忆计数和图片历史落盘不阻塞主事件循环。
- ImageJob 在低优先级记忆和向量任务之前排队。
- VectorStore 按角色复用，写入使用每角色单队列和批量落库；待写内容也参与临时召回。
- 向量清理每累计 50 条写入运行一次；压缩和定期记忆沉淀均保持每角色单个在途任务。
- `settings.json` 和知识 Markdown 按文件修改时间缓存，编辑后自动失效重读。

## 修改前后检查

- 先读本文、`docs/ARCHITECTURE_INDEX.md` 和仓库 `AGENTS.md`。
- 删除机制时直接删除旧提示词职责，不用反向“禁止”句继续占用上下文。
- 搜索旧字段和调用点；只允许已有角色数据的读取迁移，运行时旧入口和旧协议必须清零。
- 不修改角色 `identity.md`，不污染 `characters/*/images`、向量、聊天和运行状态。
- 涉及主链时运行架构、World、ReAct、服饰、事务、运行时、记忆、工作流和 ComfyUI 探针。
- 提交前检查 `git diff --check` 和 `git status --short`，保留用户已有改动。
