# Image Generation Skill

本能力只在同一个 Momo 发布回复、完成 World 对账并调用 `image_request` 后，由后台 Image Director 使用。

输入是不可修改的 `action`、`speech` 和创建时冻结的最终 World。只设计这一张图片的镜头语义：

- `render_intent`：既定回复要呈现的画面意义，不直接进入最终 prompt。
- `camera.view`：部位焦点或景别二选一。
- `camera.angle`：最多一个角度，无需角度时为 `null`。
- `camera.pov`：玩家是否通过 POV 关系出现。
- `action.tags`：少量准确可见的英文动作、姿势和表情。
- `action.text`：不超过 25 个英文词的接触或空间关系，可为 `null`。
- `environment`：不超过 18 个英文词的补充氛围。

不得重新决定是否生图，不得修改回复或 World，不得添加人物外貌、性别人数、服饰、裸露、质量、负面、工作流或模型字段。最终固定事实由后端从角色资料与冻结 World 按顺序拼接。
