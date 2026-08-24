# AI_gf_momo 项目级记忆

本文记录当前不可随意破坏的架构决策、历史教训和禁止恢复的方案。模块入口见 `docs/ARCHITECTURE_INDEX.md`。

## 当前主链：回复先交付的三阶段架构

```text
完整动态上下文 → Momo turn_respond → action/speech/image_intent → 前端立即显示
                                      ↓
固定 action/speech + 当前 World → World Projector → 原子提交 World
                                      ↓ image_intent=true
固定回复 + 冻结 World → Image Director → ImageJob → 后台 ComfyUI
```

- Momo 是唯一角色语义中心。它一次决定不可修改的动作、台词和是否需要图片；后续组件不得重写回复或改变生图决定。
- 普通聊天 action 与 speech 都必填且各只有一段。action 最多 160 字，speech 最多 180 字；开场和下一幕 action 可到 360 字。
- `image_intent` 只是布尔值。Momo 回复阶段不生成镜头、提示词或图片标签。
- 前端收到结构化 `reply` 后立即显示 action/speech，但整轮阶段提示保留到 `done`；用户可看到上下文准备、场景建立、回复生成、World 同步和生图阶段。
- 同一角色仍串行处理：下一轮可以在界面输入，但运行时必须等上一轮 World 投影和图片导演阶段结束后才开始读取上下文。

开场和下一幕是唯一的 World-first 特例：

```text
完整动态上下文 → 同一 Momo world_project → 原子提交舞台 → 重新装配新 World
                                                          ↓
                                                turn_respond → 前端显示
```

- 该特例避免根据已经显示但服饰信息不完整的 action 反向补造初始服饰，也避免转场回复描述旧场景。
- 开场必须完整建立五槽服饰与场景；转场必须建立新场景，无实际换装时保持原 wardrobe。
- `turn_respond` 失败或回复交付前异常时，开场恢复为未构建，转场恢复到旧 World。

## World 投影决策

- 普通聊天的 World Projector 是受限事实投影器，只读取固定 action/speech、更新前 World、交互模式和 `expected_version`。开场/转场预建立是唯一例外，使用同一个 Momo 的 Identity、Soul 和剧情上下文决定下一舞台，再把提交结果交回回复阶段。
- 初始化后的 `world_project` 对未变化的 wardrobe/scene 返回 null；变化时返回完整严格投影。未初始化必须一次返回完整五槽服饰和场景，下一幕必须返回新场景。
- 投影使用 required、enum、数量约束和 `additionalProperties=false`，不能恢复自由 operations 小语言。确定性 reducer 再做类别、槽位、版本和原子写入校验。
- `state_snapshot.json` 是结构化事实源，`status.md` 是同事务的模型可读投影。World reducer 不调用 LLM，也不理解自然语言。
- 回复已经交付后，投影格式或参数错误只允许用同一固定回复修复一次。最终失败时不写历史、不启动图片，World 保持提交前状态并明确报告同步失败。
- `persist_context=false` 不运行 World Projector、不写历史、不创建图片。

这一方案取代了旧的“先提交 World、再由 Momo finalize 回复”强事务。更改原因是用户可见文字被多个模型工具往返阻塞；新方案接受阶段一致性，以固定回复、角色串行锁、版本检查和失败可见性保护连续性。

## 全局生图能力开关

- `config/settings.json.image_generation.enabled` 是服务端全局持久配置，不属于角色数据、World 或浏览器偏好；旧配置缺失默认启用。
- 每轮开始读取并冻结，回合中保存新值只影响后续回合。
- 关闭时 `turn_respond.image_intent` schema 强制为 false；World、历史、记忆和 Soul 正常工作，已经创建的后台 ImageJob 不取消。
- 开启时 Momo 根据完整上下文判断：明确观看请求被角色接受、服饰或场景变化、亲密或色情剧情出现新的可视发展时为 true；普通寒暄和无新增视觉内容时为 false。不得实现为后端关键词路由。

## Image Director 与提示词

- `image_intent=true` 且 World 成功后才调用 Image Director。它加载 Image Skill 和蒸馏视觉手册，只生成 `render_intent + camera/action/environment`。
- Image Director 不读取完整对话和长期记忆，不重新决定剧情、是否生图或 World；固定 action 是主要动作事实，speech 只补充情绪和互动意味。
- 图片导演失败不能回滚或丢失已经完成的回复与 World；本轮取消图片并报告错误。
- ImageJob 必须携带导演执行时冻结的状态快照，后台禁止重读最新 World。
- 最终 prompt 顺序固定：质量 → 唯一角色性别人数 → role/body/appearance → 冻结服饰与裸露 → 镜头 → 动作 → 环境。
- Momo 和 Image Director 都不重复维护人物外貌、人数、实际服饰、裸露、质量、负面、工作流或模型；这些由后端固定拼装或全局配置决定。
- 构图中景别与部位焦点二选一，角度最多一个。动作文本不超过 25 个英文词，环境不超过 18 个；约 40 个语义单元是编辑目标而非硬截断。
- 角色始终是唯一主体，玩家只通过 POV、局部身体或动作关系出现。
- 不提供自由 prompt 生图旁路。历史重绘只复用原图片冻结的最终 prompt。

## 服饰、裸露与场景

- 服饰固定使用 `upper/lower/legwear/footwear/accessories` 五槽，每槽从内到外排序。内衣属于 upper/lower 的内层类别，legwear 与 footwear 独立。
- 每件衣物从状态建模起只使用一个精简短语；颜色、材质和类型不能拆成多个独立事实。连体衣物以相同 ID 占多个槽位。
- 四个衣物槽全空时只投影 `completely_nude`；上/下空分别为 `topless/bottomless`；legwear 和 footwear 都空才为 `barefoot`。`no_bra/no_panties` 不进入前端或最终图片 prompt。
- 未知旧标签保留在 `legacy_visible`，不能据此激进推断裸露。
- 场景结构为 `story_time/location/visual_environment`。前两者只服务故事连续性，只有最多三个英文可视环境短语进入图片。
- 心情不属于持久 World，不写 `status.md/state_snapshot.json`，不在前端状态栏展示。
- 新角色和清空记录后必须 `initialized=false`；未构建不等于裸体、空场景或默认服饰。初始模板保存在 profile，编辑模板不改变当前剧情。

## 结构化聊天历史

- 新 assistant 回合保存为 `type=reply`，含 `action/speech`，同时保存 `[动作]/[台词]` 的 content 投影供摘要、MemoryAgent、SoulAgent 和向量索引复用。
- 旧 `type=text/content` 只在读取边界兼容，不回写、不批量迁移角色数据。
- 历史必须在一个安全完成回合后先落盘，再推进长期记忆和 Soul 的完成回合计数。
- “故事开始”和“新场景”仍用 scene_divider；普通聊天中的场景变化不产生分幕线。

## Soul、长期记忆与上下文

- Momo System Prompt 只缓存 Agent 协议、Identity 和 Soul。Identity 定义角色是谁；Soul 只总结深层自我认知、对用户情感、说话语气、请求总体倾向和底线。
- `long_term.md`、摘要、窗口对话和向量召回每轮动态读取，不能覆盖 Identity、Soul 或当前 World。手工保存 Identity/Soul 后立即按角色失效缓存。
- SoulAgent 不参与当前回合，不改回复、World、生图意图或镜头。它只审核 `soul_candidate`，并以旧内容哈希和原子替换保护手工编辑。
- MemoryAgent 只在周期或手动刷新中依据新增对话和现有活跃记忆产生少量 add/revise/merge/archive 操作，不返回整份 long_term 覆盖旧记录。
- `long_term.md` 默认 5000 tokens 是软目标，重要或受保护记忆不能为达标删除；旧内容进入 archive，结构索引与变更日志分别保存。
- 长期记忆与 Soul 按已完成回合数触发并维护独立消息指纹游标；有材料但无稳定变化也推进游标，没有新消息是“已是最新状态”。
- 完整 Momo 首阶段达到 `context.max_tokens` 前保留全部未压缩对话；触顶时滚动合并最旧完整对话对，使上下文回落到约 `max_tokens * compress_at`。World 和图片阶段不重复加载这些上下文。
- 真实系统日期、时钟和聊天技术时间不进入 Momo、World、MemoryAgent 或 SoulAgent。

## 角色设置、清除与用户数据

- 保存 Identity 或 Soul 成功后立即失效对应 Momo System Prompt 缓存。保存 profile 后前端只使用后端规范化成功响应更新共享状态；失败不得伪装成功。
- 角色数据只存放在 `characters/<角色>/`，根目录 data 是通用资料，不得由角色管理扫描或删除。
- `characters/*/images`、vector、聊天和状态属于用户数据，测试不得污染。
- 清除记录必须取得角色运行锁，等待登记的后台写入结束，并在文件操作前后失效图库与聊天缓存；前端以接口成功为准，图库请求禁用浏览器缓存。
- 图库缓存问题不得通过改变 VectorStore 生命周期或角色数据删除顺序解决。

## 配置与传输

- ComfyUI 地址、工作流、模型与覆盖参数统一来自全局 comfyui 设置；base_url 为空才回退环境变量或本机默认值，保存新地址后下一任务重建客户端。
- 工作流只从 `<root_dir>/ComfyUI/user/default/workflows` 读取，复杂工作流只能修改 adapter 映射节点。
- ComfyUI 通过同 client_id 的 WebSocket 等待完成，不恢复固定轮询 history；完成后只读取一次结果并下载。
- 后端端口唯一来源是根目录 `.env` 的 `SERVER_PORT`。生产与开发启动脚本只使用根目录 `.venv`，锁定 FastAPI、Starlette 和 Uvicorn 兼容版本。

## 已废弃、禁止恢复

- 禁止恢复 Momo 在回复前循环调用 `world.* → skill.load → image.create → turn.finalize` 的 ReAct 主链和 `AgentLoop`。
- 禁止把 action/speech 与 World 操作重新塞回同一次模型输出，依赖 Momo 自觉提交状态；历史上模型会省略 World。
- 禁止让 World Projector 读取完整动态上下文、重新决定角色行为或修改已经交付的回复。
- 禁止让 Image Director 重新判断是否生图、改写剧情或重新读取最新 World。
- 禁止让后端关键词、正则或固定路由代替 Momo 作出生图决定。
- 禁止恢复自由 operations World 小语言、自然语言直接写状态、state-only 兜底或模型失败后猜测未验证状态。
- 禁止让 SoulAgent 进入当前回合，或让 MemoryAgent 读写 Soul。
- 禁止把完整标签表或 `data/sex_tag` 整表注入提示词。

## 性能基线

- 普通聊天的用户可见首回复只等待一次 Momo 调用。开场/转场为保证舞台一致性，先等待一次 World 建立调用，再等待回复调用。reply 到达后文字立即展示，阶段提示继续到 `done`，但不遮挡已经到达的文字。
- 无图普通回合是 Momo + World Projector 两次模型调用；有图回合再增加一次 Image Director。World Projector 与 Image Director 使用独立小上下文和独立输出额度。
- 一轮内复用装配好的历史；聊天、向量、记忆计数和图片历史写入不阻塞事件循环。ImageJob 优先于低优先级记忆任务排队。
- VectorStore 按角色复用，待写内容参与临时召回；压缩和周期刷新每角色只允许一个在途任务。

## 修改检查

- 修改前阅读本文、架构索引和 AGENTS.md；删除机制时删除旧职责，不保留反向兼容提示词。
- 搜索旧字段和调用点，只允许旧用户数据的读取兼容。
- 不修改角色 identity，不污染角色图片、向量、聊天或运行状态。
- 涉及主链时运行架构、World、回复阶段、事务、历史记忆、运行时、生图设置、工作流与传输探针。
- 提交前运行 `git diff --check` 和 `git status --short`，保留用户已有改动。
