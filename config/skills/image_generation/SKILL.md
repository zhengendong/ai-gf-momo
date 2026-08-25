# Image Generation Skill

本能力分两段使用：生图开关开启时，本文件作为能力知识随 Momo 的单次回复请求加载，由 Momo 在 `reply_publish.image_intent` 中决定是否交付图片；World 对账完成后，Runtime 把固定回复和冻结 World 交给后台 Image Director 生成画面语义。

## 上游调用边界

Momo 应在以下任一情况把 `image_intent.requested` 设为 `true`：

- 用户明确要求看见角色、部位或当前情景，角色已经答应，并且固定 `action` 已经实际展示；角色拒绝、推迟、只用台词调侃或尚未展示时不调用。
- 角色主动完成有意义的可视变化，例如穿衣、脱衣、换装或进入明显不同的可视场景。
- 亲密或色情剧情已经出现新的、可被画面呈现的发展；只有语言暗示或重复既有画面时不调用。
- 开场或场景切换已经建立完整新舞台时必须请求图片。

服饰变化只有在固定 action 已经呈现完成后的最终状态时才请求图片；停在开始、正在、准备穿脱等中间过程时不请求，也不提前改变 World。`image_intent.reason` 简短说明可视发展，不在回复阶段生成镜头或 prompt。Image Director 接到请求后不得重新判断、否决或扩大这一决定。

输入是不可修改的 `action`、`speech` 和创建时冻结的最终 World。只设计这一张图片的镜头语义：

- `render_intent`：既定回复要呈现的画面意义，不直接进入最终 prompt。
- `camera.view`：部位焦点或景别二选一。
- `camera.angle`：最多一个角度，无需角度时为 `null`。
- `camera.pov`：玩家是否通过 POV 关系出现。
- `action.tags`：少量准确可见的英文动作、姿势和表情。
- `action.text`：不超过 25 个英文词的接触或空间关系，可为 `null`。
- `environment`：不超过 18 个英文词的补充氛围。

不得重新决定是否生图，不得修改回复或 World，不得添加人物外貌、性别人数、服饰、裸露、质量、负面、工作流或模型字段。最终固定事实由后端从角色资料与冻结 World 按顺序拼接。
