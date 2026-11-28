# AI GF Momo — 沉浸式 AI 伴侣

本地运行的多角色聊天与 ComfyUI 生图应用。每个角色拥有独立身份、用户资料、剧情历史、长期记忆、World 状态、向量索引和图片。

## 核心架构

```text
用户输入
  ↓
Momo ReAct Agent（唯一语义中心与 workflow 控制者）
  ├─ world.initialize / wardrobe.* / scene.set → 确定性虚拟世界
  ├─ skill.load(image_generation) → 按需加载生图能力
  ├─ image.create / image.cancel → 冻结或撤销画面任务
  └─ turn.finalize → 提交回复、Soul 变化线索和依据回执
        ↓
历史与记忆后台任务 / 冻结 ImageJob / ComfyUI
```

Momo 基于角色、用户、剧情、记忆和可选 World，一次发布结构化动作、台词及轻量能力决定。文字立即显示；World 有效时由独立投影器依据固定回复更新状态，图片、Soul 和记忆在提交后异步工作。

World reducer 不理解自然语言，只原子执行经过 WorldProjector 投影的服饰和场景操作。`state_snapshot.json` 是版本化事实源，`status.md` 是同步的人类可读投影。剧情状态追踪可以在设置中关闭；关闭后旧 World 保留但不参与对话，重新开启后在下一幕完整重建。

未开场时只向 Momo 注册严格的 `world_initialize`；初始化成功后普通聊天与“下一幕”任务都可使用 `scene_set`，前者随实际剧情实时更新环境，后者额外建立新的分幕。每个工具完整声明合法字段、槽位、类别和数量约束，底层再转换为统一的原子 World 事务。

场景在 World 中按 `story_time/location/visual_environment` 保存。时间和地点维持剧情连续性，不直接加入图片提示词；只有可直接呈现的视觉环境进入生图。

生图 Skill 默认不占用上下文。用户明确想看、服饰或场景变化、亲密剧情出现新的可视发展时，Momo 按完整语境加载 `config/skills/image_generation/SKILL.md` 并创建图片；普通寒暄不生图。该判断属于 Momo，不是后端关键词路由。ImageJob 冻结创建时的角色、回复、状态版本、服饰、场景和镜头，后台不会读取更新后的状态。

详细契约见 [架构索引](docs/ARCHITECTURE_INDEX.md) 和 [项目级记忆](docs/PROJECT_MEMORY.md)。

## 快速启动（Windows）

双击 `启动.bat`。脚本会安装缺失依赖、启动后端与前端并打开浏览器。后端端口只读取根目录 `.env` 的 `SERVER_PORT`。

手动启动：

```powershell
pip install -r requirements.txt
py -3.14 -m backend.main

cd frontend
npm install
npm run dev
```

需要 Python 3.14+、Node.js 18+ 和本地 ComfyUI。

## 主要能力

- 多角色独立身份、用户资料、可选 World、记忆、向量和图片。
- 可切换 OpenAI 兼容 LLM 配置。
- 单一 Momo ReAct Agent 自主控制聊天、状态工具和按需 Skills。
- 分层服饰 World：`upper/lower/legwear/footwear/accessories`。
- 冻结快照的 ComfyUI 生图与 WebSocket 完成事件等待。
- 完整对话窗口、滚动剧情摘要、长期记忆和向量细节召回。
- 向量记忆可在设置页完整关闭；关闭不影响最近对话、剧情摘要、长期记忆、Soul 或 World，也不会删除已有索引。
- 剧情状态追踪可在设置页关闭，进入只调用一次 Momo 的纯文本模式；重新开启后由下一幕恢复服饰、场景和自动生图。
- 初始场景、下一幕、图片历史与原图重绘。

## 目录结构

```text
backend/
  agents/
    momo.py                 单一 ReAct Agent
    memory.py               后台记忆审核与沉淀
  core/
    agent_loop.py           工具循环、Observation、回执和回滚
    world.py                确定性 World 工具
    state.py                快照、版本和 status.md 投影
    wardrobe.py             分层服饰 reducer
    image_job.py            冻结 ImageJob
    runtime.py              WebSocket 回合事务与后台调度
  services/
    llm.py                  OpenAI 兼容消息传输
    llm_compat.py           DeepSeek/MiniMax 等能力适配
    image_pipeline.py       被动执行冻结 ImageJob
    comfyui.py              ComfyUI 传输与受控工作流注入
  tools/image_tool.py       ImageJob 到 ComfyUI workflow

config/
  agent.md                  Momo 工具协议
  skills/image_generation/  按需生图 Skill
  knowledge/visual_prompting.md
  settings.json
  workflow_adapters/

characters/<角色>/
  identity.md               用户维护的人格与身份
  profile.json              角色资料与视觉锚点
  user.json                 玩家资料
  memory/                   World、历史、摘要和长期记忆
  vector/                   角色向量索引
  images/                   图片与生成历史
```

## 上下文与事实优先级

Momo 的稳定 System Prompt 包含通用工具协议、`identity.md` 和 `soul.md`。每个步骤的动态上下文包含：

1. 角色与玩家客观资料。
2. World Observation 和 `status.md` 投影。
3. `long_term.md` 稳定长期记忆参考。
4. 窗口外连续剧情摘要。
5. 窗口内完整对话。
6. 按需向量召回细节。
7. 当前用户消息或界面任务。
8. 本回合原生 assistant tool call 与 Tool Observation 消息链。

`identity.md` 决定人格；World 决定服饰和场景客观事实。历史与记忆不能覆盖 World。
Momo 每步使用模型原生 `tools/tool_calls` 选择一个工具；生图工具只在它按需加载 Image Skill 后动态注册。
DeepSeek 与 MiniMax 的 `tool_choice`、thinking/reasoning 差异由能力适配层处理，不改变 Momo、World 或 Image Skill 的业务协议。

## 生图 Prompt

最终顺序为：质量词 → 唯一角色人数性别标签 → 角色体型与外貌 → 冻结服饰/裸露 → 构图 → 动作 → 冻结场景与环境补充。

角色始终是唯一主体；玩家只通过 POV、局部身体或动作关系出现。工作流、模型和覆盖参数由 `config/settings.json.comfyui` 与 `config/workflow_adapters/` 控制，不由 Momo 选择。

## 配置

1. 复制 `.env.example` 为 `.env`，配置 `SERVER_PORT` 和所需环境变量。
2. 按 `config/llm_profiles.example.json` 配置模型。
3. 在设置页配置 ComfyUI 根目录、服务地址和工作流。
4. 修改架构前先阅读 `AGENTS.md`、架构索引和项目级记忆。

## 验证

核心离线检查：

```powershell
py scripts/architecture_smoke.py
py scripts/world_tool_probe.py
py scripts/momo_reply_publish_probe.py
py scripts/wardrobe_layer_probe.py
py scripts/turn_transaction_probe.py
py scripts/runtime_conversation_probe.py
py scripts/backend_smoke.py
```

完整清单见 `docs/ARCHITECTURE_INDEX.md`。

## 用户数据

`characters/*/images/`、`characters/*/vector/`、聊天记录、记忆和运行状态属于本地用户数据。开发探针使用隔离临时目录，不应修改这些内容。
