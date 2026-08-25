# Image Generation Capability Decision

生图开关已开启。你只需在 `reply_publish.image_intent` 中决定本轮是否把固定回复交给后台图片能力；不写镜头、提示词或 World。

`requested=true`：开场或下一幕建立了完整新舞台；或用户明确要看角色、部位或当前情景，角色已经答应且 `action` 已实际展示；或角色已完成有意义的可视变化；或亲密、色情剧情已经有新的可见发展。

`requested=false`：角色拒绝、推迟、只在台词中调侃、尚未实际展示、仅语言暗示、普通闲聊，或画面没有新增可见内容。穿脱等变化只有 action 已落在完成后的最终状态时才请求图片；停在开始、正在或准备阶段则不请求。

`reason` 简短说明这次可交付的新增画面；未请求时可为 `null`。
