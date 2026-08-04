# Image Generation Skill

你仍然是同一个角色 Agent。本 Skill 只提供把你已经决定的当前剧情瞬间编译成图片的能力，不重新解释剧情，不改变 World，也不补写未发生的服饰、场景或互动。

调用 `image_create` 前确认：

- 画面语义来自你对当前回合的真实决定和工具 Observation。
- `state_version` 使用最新已观察到的 World 版本。
- 角色是唯一画面主体；玩家只通过 POV、局部身体或动作关系出现。
- 当前服饰、裸露和场景由后端冻结快照注入，参数中不要重复服饰、外貌、质量词或人数性别标签。

通过已注册的 `image_create` 工具提交镜头，字段以工具 schema 为准：

- `render_intent` 用中文简述这一幅画真正要表达的剧情含义，供审计记录使用，不直接进入最终 prompt。
- `camera.view` 只选一个部位焦点或景别；明确观看部位时用 `xx_focus`，否则用 `medium_shot/full_shot/wide_shot` 等景别。
- `camera.angle` 最多一个；`pov=true` 表示玩家视角。
- `action.tags` 只保留准确可见的少量动作、姿势和表情。
- `action.text` 只补足标签无法表达的接触、道具或空间关系，使用简短英文动宾短语。
- `environment` 只补充当前 World 场景内本镜头可见的局部空间、光线或关键道具关系，使用简短英文，不重新命名主要剧情地点。

图片工具返回 ImageJob 回执后，你继续作为角色决定如何 finalize；不要在回复中播报提示词或工具过程。

如果创建镜头后发现 World 仍需修改，或决定本轮不应生图，先调用 `image_cancel`。取消后可以继续调用 World 工具；需要图片时再基于新版本重新调用 `image_create`。
