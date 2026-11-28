<template>
  <button class="settings-launcher" type="button" @click="openSettings" aria-label="打开设置">
    <span class="settings-launcher__icon">⚙</span><span>设置</span>
  </button>

  <Teleport to="body">
    <div v-if="isOpen" class="settings-overlay" @mousedown.self="closeSettings">
      <section class="settings-dialog" role="dialog" aria-modal="true" aria-labelledby="settings-title">
        <header class="dialog-header">
          <div>
            <div class="eyebrow">MOMO CONTROL CENTER</div>
            <h1 id="settings-title">设置</h1>
          </div>
          <button class="icon-btn" type="button" @click="closeSettings" aria-label="关闭设置">×</button>
        </header>

        <div class="dialog-layout">
          <nav class="settings-nav" aria-label="设置分类">
            <button
              v-for="section in sections"
              :key="section.id"
              type="button"
              :class="{ active: activeSection === section.id }"
              @click="selectSection(section.id)"
            >
              <span class="nav-icon">{{ section.icon }}</span>
              <span><strong>{{ section.label }}</strong><small>{{ section.summary }}</small></span>
            </button>
          </nav>

          <main class="settings-content">
            <div class="page-heading">
              <div>
                <h2>{{ currentSection.label }}</h2>
                <p>{{ currentSection.description }}</p>
              </div>
              <span v-if="activeCharId && ['character', 'memory'].includes(activeSection)" class="character-chip">
                {{ profile.avatar }} {{ profile.name || activeCharId }}
              </span>
            </div>

            <div v-if="notice.text" class="notice" :class="`notice--${notice.type}`" role="status">
              <span>{{ notice.type === 'error' ? '!' : notice.type === 'success' ? '✓' : 'i' }}</span>
              <p>{{ notice.text }}</p>
              <button type="button" @click="notice.text = ''" aria-label="关闭提示">×</button>
            </div>
            <div v-if="sectionLoading" class="loading-state">正在读取设置…</div>

            <div v-else-if="activeSection === 'general'" class="section-stack">
              <SettingsCard title="剧情状态追踪" description="维护角色服饰、故事时间、地点与可视环境的结构化连续性。">
                <template #actions><span class="status-badge" :class="props.worldTrackingStatus === 'active' ? 'status-badge--on' : (props.worldTrackingStatus === 'awaiting_rebuild' ? 'status-badge--warn' : '')">{{ worldTrackingStatusLabel }}</span></template>
                <SettingsSwitch
                  :model-value="props.worldTrackingEnabled"
                  title="记录服饰与场景连续性"
                  :description="props.worldTrackingError || '开启后每轮回复都会更新结构化剧情状态，并支持自动生图。关闭后进入更快的纯文本模式；已有 World 会保留，但不再参与对话。'"
                  :disabled="props.worldTrackingSaving || !props.worldTrackingLoaded"
                  @update:model-value="onWorldTrackingToggle"
                />
                <p v-if="props.worldTrackingStatus === 'awaiting_rebuild'" class="field-hint">当前角色的旧 World 已失效。进入下一幕后会重新建立服饰与场景并恢复追踪。</p>
              </SettingsCard>

              <SettingsCard title="对话上下文" description="按已完成的剧情回合滚动整理较早对话，最近的对话会继续保留全文。">
                <div class="form-grid form-grid--two">
                  <div class="form-field">
                    <label for="compression-trigger-turns">达到多少轮开始压缩</label>
                    <div class="input-suffix"><input id="compression-trigger-turns" v-model.number="settings.context.history_turns_before_compression" type="number" min="2" step="1" /><span>轮</span></div>
                  </div>
                  <div class="form-field">
                    <label for="compression-keep-turns">压缩后保留完整对话</label>
                    <div class="input-suffix"><input id="compression-keep-turns" v-model.number="settings.context.history_turns_to_keep" type="number" min="1" step="1" /><span>轮</span></div>
                  </div>
                </div>
                <p class="field-hint">达到 {{ settings.context.history_turns_before_compression }} 个已完成回合后，整理最远的 {{ turnsRemovedOnCompression }} 轮，并保留最近 {{ settings.context.history_turns_to_keep }} 轮全文。故事开场和“下一幕”各算一轮。</p>
                <template #footer><button class="primary-btn" type="button" @click="saveGeneral">保存通用设置</button></template>
              </SettingsCard>
            </div>

            <div v-else-if="activeSection === 'character'" class="section-stack">
              <div class="card-grid">
                <SettingsCard title="角色资料" description="角色的公开名称、头像和参与剧情时使用的性别事实。">
                  <div class="form-grid form-grid--two">
                    <div class="form-field"><label>角色 ID</label><input :value="activeCharId" disabled /></div>
                    <div class="form-field"><label>显示名称</label><input v-model="profile.name" /></div>
                    <div class="form-field"><label>性别</label><select v-model="profile.gender"><option value="">未设置</option><option value="female">女性</option><option value="male">男性</option><option value="other">其他</option></select></div>
                    <div class="form-field"><label>头像 Emoji</label><input v-model="profile.avatar" /></div>
                  </div>
                  <template #footer><button class="primary-btn" type="button" @click="onSaveProfile">保存角色资料</button></template>
                </SettingsCard>
                <SettingsCard title="玩家资料" description="角色理解和称呼玩家时使用的稳定基础信息。">
                  <div class="form-grid form-grid--two">
                    <div class="form-field"><label>玩家性别</label><select v-model="userProfile.gender"><option value="">未设置</option><option value="female">女性</option><option value="male">男性</option><option value="other">其他</option></select></div>
                    <div class="form-field"><label>当前称呼</label><input v-model="userProfile.user_pet_name" :placeholder="`${profile.name || activeCharId}对你的称呼`" /></div>
                  </div>
                  <div class="form-field"><label>玩家身份描述</label><textarea v-model="userProfile.identity" rows="3" placeholder="描述玩家是谁、处在什么角色和关系位置"></textarea></div>
                  <div class="form-grid form-grid--two">
                    <div class="form-field"><label>沟通偏好</label><textarea v-model="userProfile.communication_style" rows="3" placeholder="例如：喜欢直接一点"></textarea></div>
                    <div class="form-field"><label>备注</label><textarea v-model="userProfile.notes" rows="3" placeholder="只记录稳定的基础信息"></textarea></div>
                  </div>
                  <template #footer><button class="primary-btn" type="button" @click="saveUserProfile">保存玩家资料</button></template>
                </SettingsCard>
              </div>

              <SettingsCard title="角色视觉锚点" description="只描述角色长期稳定的外貌，不要填写当前服装、场景或动作。">
                <SkinTagAssistant @apply="applySkinMapping" />
                <div class="form-field"><label>角色标签</label><textarea v-model="profile.visual_anchor.role_tags" rows="2" placeholder="角色名或稳定识别标签"></textarea></div>
                <div class="form-grid form-grid--two">
                  <div class="form-field"><label>体型标签</label><textarea v-model="profile.visual_anchor.body_tags" rows="3" placeholder="petite, slim"></textarea></div>
                  <div class="form-field"><label>外貌标签</label><textarea v-model="profile.visual_anchor.appearance_tags" rows="3" placeholder="pink hair, blue eyes"></textarea></div>
                </div>
                <template #footer><button class="primary-btn" type="button" @click="saveSkin">保存视觉锚点</button></template>
              </SettingsCard>

              <SettingsCard title="Identity 身份设定" description="这是角色不可被记忆覆盖的核心身份。保存后下一回合立即生效。">
                <div class="form-field"><label>identity.md</label><textarea v-model="identityContent" class="document-editor" rows="16"></textarea></div>
                <template #footer><button class="primary-btn" type="button" @click="saveIdentity">保存身份设定</button></template>
              </SettingsCard>
            </div>

            <div v-else-if="activeSection === 'memory'" class="section-stack">
              <SettingsCard title="永久聊天档案" description="每个角色独立保存的追加式完整记录，为剧情摘要、向量记忆和长期记忆提供可恢复的数据源。">
                <template #actions><span class="status-badge status-badge--on">{{ archiveMessageCount }} 条消息</span></template>
                <p class="field-hint">聊天界面仍只加载最近消息；永久档案由后端在每轮提交时自动记录，不受向量或 Long-term 开关影响。</p>
              </SettingsCard>

              <SettingsCard title="长期记忆" description="可选的长期锚点，只沉淀用户喜好、关系里程碑、重要事件以及事实与约定。">
                <template #actions><span class="status-badge" :class="settings.memory.long_term_memory_enabled ? 'status-badge--on' : ''">{{ settings.memory.long_term_memory_enabled ? '已开启' : '已关闭' }}</span></template>
                <SettingsSwitch
                  :model-value="settings.memory.long_term_memory_enabled"
                  title="启用长期记忆"
                  description="关闭后不再装入对话上下文，也不执行自动或手动复核；已有 long_term.md 会完整保留。剧情摘要、最近对话、Soul 和 World 不受影响。"
                  :disabled="longTermMemorySaving"
                  @update:model-value="onLongTermMemoryToggle"
                />
                <div v-if="settings.memory.long_term_memory_enabled" class="advanced-block">
                  <div class="form-grid form-grid--two">
                    <div class="form-field"><label>复核间隔</label><div class="input-suffix"><input v-model.number="settings.memory.long_term_turns_per_refresh" type="number" min="0" /><span>轮</span></div></div>
                    <div class="form-field"><label>软容量</label><div class="input-suffix"><input v-model.number="longTermCapacityK" type="number" min="1" max="50" /><span>K tokens</span></div></div>
                  </div>
                  <p class="field-hint">周期只是检查机会，设为 0 可关闭自动复核。当前约 {{ longTermUsedK }}K / {{ longTermCapacityK }}K（{{ longTermUsagePercent }}%），重要记忆不会为了容量目标被强制删除。</p>
                  <p v-if="memorySync.long_term === 'syncing'" class="field-hint">正在从永久档案补充梳理关闭期间的长期记忆…</p>
                  <button class="secondary-btn" type="button" @click="saveMemorySettings">保存长期记忆策略</button>
                </div>
              </SettingsCard>

              <SettingsCard title="向量记忆" description="按需找回长期记忆和摘要之外的历史细节。它是增强能力，不是角色连续性的基础。">
                <template #actions><span class="status-badge" :class="settings.memory.vector_memory_enabled ? 'status-badge--on' : ''">{{ settings.memory.vector_memory_enabled ? '已开启' : '已关闭' }}</span></template>
                <SettingsSwitch
                  :model-value="settings.memory.vector_memory_enabled"
                  title="启用向量记忆"
                  description="关闭后不再加载、查询或写入向量库；最近对话、剧情摘要、长期记忆、Soul 和 World 不受影响。已有索引会保留。"
                  :disabled="vectorMemorySaving"
                  @update:model-value="onVectorMemoryToggle"
                />
                <div v-if="settings.memory.vector_memory_enabled" class="advanced-block">
                  <div class="form-grid form-grid--two">
                    <div class="form-field"><label>最多召回条数</label><input v-model.number="settings.memory.vector_top_k" type="number" min="1" max="20" /></div>
                    <div class="form-field"><label>最大语义距离</label><input v-model.number="settings.memory.vector_max_distance" type="number" min="0" max="2" step="0.05" /></div>
                  </div>
                  <p class="field-hint">只有用户询问较早的具体细节、且长期记忆没有直接答案时才会触发召回。</p>
                  <p v-if="memorySync.vector === 'syncing'" class="field-hint">正在从永久档案补录向量记录，剩余约 {{ memorySync.vectorRemaining }} 轮。</p>
                  <button class="secondary-btn" type="button" @click="saveMemorySettings">保存高级参数</button>
                </div>
              </SettingsCard>

              <SettingsCard title="Soul 周期复核" description="周期只是低频兜底检查，不代表每次都会改变 Soul；设置为 0 可关闭自动复核。">
                <div class="form-grid form-grid--two">
                  <div class="form-field"><label>复核间隔</label><div class="input-suffix"><input v-model.number="settings.memory.soul_turns_per_refresh" type="number" min="0" /><span>轮</span></div></div>
                </div>
                <template #footer><button class="primary-btn" type="button" @click="saveMemorySettings">保存 Soul 策略</button></template>
              </SettingsCard>

              <div class="card-grid">
                <SettingsCard title="long_term.md" :description="settings.memory.long_term_memory_enabled ? '按四个栏目保存少量长期锚点，可随时手工编辑。' : '能力已关闭，文件仍然保留并可手工编辑，但不会参与对话。'">
                  <template #actions><button class="secondary-btn secondary-btn--small" type="button" :disabled="!settings.memory.long_term_memory_enabled" @click="triggerLongTermCondense">立即复核</button></template>
                  <div class="form-field"><label>long_term.md</label><textarea v-model="longTermContent" class="document-editor" rows="16"></textarea></div>
                  <template #footer><button class="primary-btn" type="button" @click="saveLongTerm">保存长期记忆</button></template>
                </SettingsCard>
                <SettingsCard title="Soul" description="定义深层自我认知、稳定关系倾向、语气基调、请求倾向和底线。">
                  <template #actions><button class="secondary-btn secondary-btn--small" type="button" @click="triggerSoulRefresh">立即复核</button></template>
                  <div class="form-field"><label>soul.md</label><textarea v-model="soulContent" class="document-editor" rows="16"></textarea></div>
                  <template #footer><button class="primary-btn" type="button" @click="saveSoul">保存 Soul</button></template>
                </SettingsCard>
              </div>
            </div>

            <div v-else-if="activeSection === 'image'" class="section-stack">
              <SettingsCard title="自动生图" description="由 Momo 根据已经发布的动作与剧情决定是否为新回合创建图片。">
                <SettingsSwitch
                  :model-value="props.imageGenerationEnabled"
                  title="允许新回合自动生成图片"
                  :description="props.imageGenerationError || (props.worldTrackingStatus === 'paused' ? '当前剧情状态追踪已关闭，自动生图会暂停；开启偏好和历史图片都会保留。' : (props.worldTrackingStatus === 'awaiting_rebuild' ? '当前角色将在进入下一幕并重建 World 后恢复自动生图。' : '关闭后停止为新回合自动生图；已有图片仍可手动重新生成。设置从下一回合生效。'))"
                  :disabled="props.imageGenerationSaving || !props.imageGenerationLoaded"
                  @update:model-value="onImageGenerationToggle"
                />
              </SettingsCard>

              <SettingsCard title="ComfyUI 连接与工作流" description="配置本地生图服务和当前使用的工作流。Momo 不会选择工作流或模型。">
                <div class="form-field"><label>服务地址</label><input v-model="settings.comfyui.base_url" placeholder="http://127.0.0.1:8188" /><p class="field-hint">支持反向代理地址和路径前缀。</p></div>
                <div class="form-field"><label>ComfyUI 根目录</label><input v-model="settings.comfyui.root_dir" @change="loadWorkflows" placeholder="D:\\ComfyUI" /><p class="field-hint">从 &lt;根目录&gt;\\ComfyUI\\user\\default\\workflows 读取工作流。</p></div>
                <div class="form-field"><label>工作流</label><select v-model="settings.comfyui.workflow" :disabled="workflowLoading"><option v-if="workflowOptions.length === 0" :value="settings.comfyui.workflow">{{ workflowLoading ? '正在读取工作流…' : (settings.comfyui.workflow || '未找到工作流') }}</option><option v-for="workflow in workflowOptions" :key="workflow" :value="workflow">{{ workflow }}</option></select><p class="field-hint">{{ workflowOptions.length ? `已读取 ${workflowOptions.length} 个工作流文件。` : '没有找到 JSON 工作流时，请检查根目录。' }}</p></div>
                <details class="advanced-details">
                  <summary>高级生成参数 <span>留空时继承工作流默认值</span></summary>
                  <div class="advanced-details__content">
                    <div class="form-field"><label>负面提示词</label><textarea v-model="settings.comfyui.negative_prompt" rows="3" placeholder="继承工作流默认值"></textarea></div>
                    <div class="form-grid form-grid--two">
                      <div class="form-field"><label>采样器</label><input v-model="settings.comfyui.sampler" placeholder="继承" /></div><div class="form-field"><label>调度器</label><input v-model="settings.comfyui.scheduler" placeholder="继承" /></div>
                      <div class="form-field"><label>步数</label><input v-model.number="settings.comfyui.steps" type="number" placeholder="继承" /></div><div class="form-field"><label>CFG</label><input v-model.number="settings.comfyui.cfg" type="number" step="0.5" placeholder="继承" /></div>
                      <div class="form-field"><label>宽度</label><input v-model.number="settings.comfyui.width" type="number" placeholder="继承" /></div><div class="form-field"><label>高度</label><input v-model.number="settings.comfyui.height" type="number" placeholder="继承" /></div>
                    </div>
                    <button class="secondary-btn" type="button" @click="resetComfyuiOverrides">恢复工作流默认参数</button>
                  </div>
                </details>
                <template #footer><button class="primary-btn" type="button" @click="saveComfyui">保存生图设置</button></template>
              </SettingsCard>
            </div>

            <div v-else-if="activeSection === 'models'" class="section-stack">
              <SettingsCard title="当前模型" description="选择 Momo 和后台能力当前使用的模型配置。">
                <div class="inline-control"><select v-model="activeProfileName" @change="onSwitchProfile"><option v-for="item in llmProfiles" :key="item.name" :value="item.name">{{ item.name }} · {{ item.model }}</option></select><button class="secondary-btn" type="button" @click="editProfile(activeProfileName)">编辑配置</button><button class="primary-btn" type="button" @click="newProfile">新增模型</button></div>
              </SettingsCard>

              <SettingsCard title="供应商密钥" description="密钥由后端保存，前端只显示是否已配置，不会回显明文。">
                <div v-if="providers.length === 0" class="empty-state">暂无供应商。创建模型配置后会在这里出现。</div>
                <div v-for="provider in providers" :key="provider.name" class="provider-row">
                  <strong>{{ provider.name }}</strong><span class="status-badge" :class="provider.has_key ? 'status-badge--on' : 'status-badge--warn'">{{ provider.has_key ? '已配置' : '未配置' }}</span><button class="secondary-btn secondary-btn--small" type="button" @click="editingProviderKey = editingProviderKey === provider.name ? null : provider.name; newProviderKey = ''">{{ editingProviderKey === provider.name ? '取消' : provider.has_key ? '修改' : '设置' }}</button>
                </div>
                <div v-if="editingProviderKey" class="inline-control provider-key"><input v-model="newProviderKey" type="password" :placeholder="`${editingProviderKey} API Key`" autocomplete="new-password" /><button class="primary-btn" type="button" @click="saveProviderKey(editingProviderKey)">保存密钥</button></div>
              </SettingsCard>

              <SettingsCard v-if="editingProfile" title="模型配置" description="供应商差异由后端适配层处理；这里仅配置接口和生成参数。">
                <div class="form-grid form-grid--two"><div class="form-field"><label>配置名称</label><input v-model="editingProfile.name" /></div><div class="form-field"><label>Provider</label><input v-model="editingProfile.provider" /></div></div>
                <div class="form-field"><label>Model</label><div class="inline-control"><input v-model="editingProfile.model" list="model-list" /><datalist id="model-list"><option v-for="model in fetchedModels" :key="model" :value="model" /></datalist><button class="secondary-btn" type="button" @click="fetchModels">获取模型列表</button></div></div>
                <div class="form-field"><label>Base URL</label><input v-model="editingProfile.base_url" /></div>
                <div class="form-grid form-grid--two"><div class="form-field"><label>Temperature</label><input v-model.number="editingProfile.temperature" type="number" step="0.1" /></div><div class="form-field"><label>Max Tokens</label><input v-model.number="editingProfile.max_tokens" type="number" /></div></div>
                <template #footer><button v-if="llmProfiles.length > 1" class="danger-btn" type="button" @click="deleteProfile">删除配置</button><button class="secondary-btn" type="button" @click="editingProfile = null">取消</button><button class="primary-btn" type="button" @click="saveProfileEdit">保存模型配置</button></template>
              </SettingsCard>
            </div>
          </main>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onUnmounted, watch } from 'vue'
import { useCharacter } from '../composables/useCharacter.js'
import SkinTagAssistant from './SkinTagAssistant.vue'
import SettingsCard from './settings/SettingsCard.vue'
import SettingsSwitch from './settings/SettingsSwitch.vue'

const props = defineProps({
  imageGenerationEnabled: { type: Boolean, default: false },
  imageGenerationSaving: { type: Boolean, default: false },
  imageGenerationLoaded: { type: Boolean, default: false },
  imageGenerationError: { type: String, default: '' },
  worldTrackingEnabled: { type: Boolean, default: true },
  worldTrackingSaving: { type: Boolean, default: false },
  worldTrackingLoaded: { type: Boolean, default: false },
  worldTrackingError: { type: String, default: '' },
  worldTrackingStatus: { type: String, default: 'uninitialized' },
})
const emit = defineEmits([
  'toggle-image-generation', 'image-generation-loaded',
  'toggle-world-tracking', 'world-tracking-loaded',
])

const { profile, activeCharId, saveProfile } = useCharacter()

const API = '/api'
const isOpen = ref(false)
const activeSection = ref('general')
const sectionLoading = ref(false)
const settingsLoaded = ref(false)
const vectorMemorySaving = ref(false)
const longTermMemorySaving = ref(false)
const archiveMessageCount = ref(0)
const memorySync = reactive({
  vector: 'idle',
  vectorRemaining: 0,
  long_term: 'idle',
  longTermRemaining: 0
})
const notice = reactive({ type: 'info', text: '' })
const sections = [
  { id: 'general', icon: '⌁', label: '通用', summary: '上下文与运行方式', description: '调整对话上下文和系统运行的基础行为。' },
  { id: 'character', icon: '◇', label: '角色与玩家', summary: '身份、资料与视觉锚点', description: '管理当前角色、玩家资料和不可被记忆覆盖的角色设定。' },
  { id: 'memory', icon: '◎', label: '记忆', summary: '长期记忆、Soul 与向量', description: '分别管理剧情连续性、稳定人格和可选的历史细节召回。' },
  { id: 'image', icon: '▣', label: '生图', summary: '自动生图与 ComfyUI', description: '控制自动生图，并配置本地 ComfyUI 服务和工作流。' },
  { id: 'models', icon: '⌘', label: '模型与接口', summary: '模型配置与供应商密钥', description: '选择模型配置并安全管理各供应商的接口凭据。' },
]
const currentSection = computed(() => sections.find(item => item.id === activeSection.value) || sections[0])
const worldTrackingStatusLabel = computed(() => ({
  active: '运行中',
  paused: '已关闭',
  awaiting_rebuild: '等待下一幕重建',
  uninitialized: '故事尚未开始',
}[props.worldTrackingStatus] || '读取中'))
const identityContent = ref('')
const longTermContent = ref('')
const soulContent = ref('')
const userProfile = reactive({ gender: '', user_pet_name: '', identity: '', communication_style: '', notes: '' })

const llmProfiles = ref([])
const activeProfileName = ref('')
const editingProfile = ref(null)
const fetchedModels = ref([])
const providers = ref([])
const editingProviderKey = ref(null)
const newProviderKey = ref('')
const workflowOptions = ref([])
const workflowLoading = ref(false)

const settings = reactive({
  context: { history_turns_before_compression: 50, history_turns_to_keep: 20 },
  world_tracking: { enabled: true, revision: 1 },
  comfyui: {
    base_url: 'http://127.0.0.1:8188',
    root_dir: 'D:\\ComfyUI',
    workflow: 'waiNSFWIllustrious_v140.json',
    negative_prompt: null,
    sampler: null,
    scheduler: null,
    steps: null,
    cfg: null,
    width: null,
    height: null
  },
  memory: {
    retention_days: 30,
    long_term_memory_enabled: false,
    long_term_turns_per_refresh: 15,
    long_term_max_tokens: 5000,
    soul_turns_per_refresh: 15,
    vector_memory_enabled: false,
    vector_top_k: 5,
    vector_max_distance: 0.55
  },
})

const turnsRemovedOnCompression = computed(() => Math.max(
  0,
  Number(settings.context.history_turns_before_compression || 0)
    - Number(settings.context.history_turns_to_keep || 0)
))

const longTermCapacityK = computed({
  get: () => Math.max(1, Math.round((Number(settings.memory.long_term_max_tokens) || 5000) / 1000)),
  set: (val) => {
    settings.memory.long_term_max_tokens = Math.round((Number(val) || 5) * 1000)
  }
})

const estimateTextTokens = (text) => {
  const value = String(text || '')
  const chinese = (value.match(/[\u3400-\u4dbf\u4e00-\u9fff]/g) || []).length
  return Math.floor(chinese * 1.5 + (value.length - chinese) * 0.3)
}

const longTermUsedTokens = computed(() => estimateTextTokens(longTermContent.value))
const longTermUsedK = computed(() => Math.round(longTermUsedTokens.value / 100) / 10)
const longTermUsagePercent = computed(() => Math.round(
  longTermUsedTokens.value / Math.max(1, Number(settings.memory.long_term_max_tokens) || 5000) * 100
))

let noticeTimer
const showNotice = (text, type = 'success') => {
  notice.type = type
  notice.text = text
  clearTimeout(noticeTimer)
  noticeTimer = setTimeout(() => { notice.text = '' }, type === 'error' ? 7000 : 3500)
}

const requestJson = async (url, options, fallbackMessage = '请求失败') => {
  const requestOptions = { ...(options || {}) }
  const controller = requestOptions.signal ? null : new AbortController()
  const timeout = controller ? window.setTimeout(() => controller.abort(), 10000) : null
  if (controller) requestOptions.signal = controller.signal
  try {
    const response = await fetch(url, requestOptions)
    const data = await response.json().catch(() => ({}))
    if (!response.ok) {
      throw new Error(data.detail || response.statusText || fallbackMessage)
    }
    return data
  } catch (error) {
    if (error?.name === 'AbortError') throw new Error(`${fallbackMessage}：请求超时`)
    throw error
  } finally {
    if (timeout) window.clearTimeout(timeout)
  }
}

const runSave = async (action, fallbackMessage = '保存失败') => {
  try {
    await action()
    showNotice('已保存并生效')
    return true
  } catch (error) {
    showNotice(`${fallbackMessage}：${error?.message || '无法连接后端'}`, 'error')
    return false
  }
}

const loadProviders = async () => {
  try {
    const r = await fetch(`${API}/llm/providers`).then(r => r.json())
    providers.value = r.providers || []
  } catch (e) { /* ignore */ }
}

const saveProviderKey = async (providerName) => {
  await runSave(async () => {
    await requestJson(`${API}/llm/providers/${encodeURIComponent(providerName)}/key`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ key: newProviderKey.value })
    }, '保存接口密钥失败')
    newProviderKey.value = ''
    editingProviderKey.value = null
    await loadProviders()
  })
}

const fetchModels = async () => {
  if (!editingProfile.value || !editingProfile.value.base_url) return
  const p = editingProfile.value
  const params = `base_url=${encodeURIComponent(p.base_url)}&provider=${encodeURIComponent(p.provider || '')}`
  try {
    const r = await fetch(`${API}/llm/models?${params}`)
    if (r.ok) fetchedModels.value = (await r.json()).models || []
  } catch (e) { fetchedModels.value = [] }
}

const loadProfiles = async () => {
  try {
    const r = await fetch(`${API}/llm/profiles`).then(r => r.json())
    llmProfiles.value = r.profiles || []
    activeProfileName.value = r.active || ''
  } catch (e) { /* ignore */ }
}

const onSwitchProfile = async () => {
  await runSave(async () => {
    await requestJson(`${API}/llm/profiles/active`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: activeProfileName.value })
    }, '切换模型配置失败')
  })
}

const editProfile = (name) => {
  const p = llmProfiles.value.find(p => p.name === name)
  if (p) editingProfile.value = { ...p }
}

const newProfile = () => {
  editingProfile.value = { name: '', provider: '', model: '', base_url: '', temperature: 0.8, max_tokens: 2048 }
}

const saveProfileEdit = async () => {
  if (!editingProfile.value || !editingProfile.value.name) return
  const clean = { ...editingProfile.value }
  delete clean.api_key
  const nextProfiles = llmProfiles.value.map(p => ({ ...p }))
  const existing = nextProfiles.find(p => p.name === clean.name)
  if (!existing) nextProfiles.push({ ...clean })
  else Object.assign(existing, clean)
  const nextActive = activeProfileName.value || clean.name
  const profiles = nextProfiles.map(p => { const { api_key, ...rest } = p; return rest })
  await runSave(async () => {
    await requestJson(`${API}/llm/profiles`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ active: nextActive, profiles })
    }, '保存模型配置失败')
    editingProfile.value = null
    await loadProfiles()
    await loadProviders()
  })
}

const deleteProfile = async () => {
  if (!editingProfile.value || llmProfiles.value.length <= 1) return
  const deletedName = editingProfile.value.name
  const nextProfiles = llmProfiles.value.filter(p => p.name !== deletedName)
  const nextActive = activeProfileName.value === deletedName
    ? nextProfiles[0]?.name || ''
    : activeProfileName.value
  await runSave(async () => {
    await requestJson(`${API}/llm/profiles`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ active: nextActive, profiles: nextProfiles })
    }, '删除模型配置失败')
    editingProfile.value = null
    await loadProfiles()
  })
}

const loadCharacterProfileDocs = async () => {
  const char = activeCharId.value
  if (!char) return
  const encodedChar = encodeURIComponent(char)
  try {
    const r = await fetch(`${API}/characters/${encodedChar}/identity`)
    if (r.ok) identityContent.value = (await r.json()).content
  } catch (e) { /* ignore */ }
  try {
    const r = await fetch(`${API}/characters/${encodedChar}/user-profile`)
    if (r.ok) Object.assign(userProfile, { gender: '', user_pet_name: '', identity: '', communication_style: '', notes: '' }, await r.json())
  } catch (e) { /* ignore */ }
}

const loadMemoryDocs = async () => {
  const char = activeCharId.value
  if (!char) return
  const encodedChar = encodeURIComponent(char)
  try {
    const r = await fetch(`${API}/characters/${encodedChar}/long-term`)
    if (r.ok) longTermContent.value = (await r.json()).content
  } catch (e) { /* ignore */ }
  try {
    const r = await fetch(`${API}/characters/${encodedChar}/soul`)
    if (r.ok) soulContent.value = (await r.json()).content
  } catch (e) { /* ignore */ }
  try {
    const r = await fetch(`${API}/memory/status?character=${encodedChar}`)
    if (r.ok) {
      const data = await r.json()
      archiveMessageCount.value = Number(data.archive?.message_count || 0)
    }
  } catch (e) { /* ignore */ }
}

const loadSettings = async () => {
  if (settingsLoaded.value) return
  const data = await requestJson(`${API}/settings`, undefined, '加载设置失败')
  const {
    image_generation: imageGeneration,
    world_tracking: worldTracking,
    ...panelSettings
  } = data
  Object.assign(settings, panelSettings)
  normalizeMemorySettings()
  if (typeof imageGeneration?.enabled === 'boolean') {
    emit('image-generation-loaded', imageGeneration.enabled)
  }
  if (typeof worldTracking?.enabled === 'boolean') {
    settings.world_tracking = worldTracking
    emit('world-tracking-loaded', worldTracking.enabled)
  }
  settingsLoaded.value = true
}

const loadActiveSection = async () => {
  sectionLoading.value = true
  notice.text = ''
  try {
    await loadSettings()
    if (activeSection.value === 'character') await loadCharacterProfileDocs()
    if (activeSection.value === 'memory') await loadMemoryDocs()
    if (activeSection.value === 'image') await loadWorkflows()
    if (activeSection.value === 'models') await Promise.all([loadProfiles(), loadProviders()])
  } catch (error) {
    showNotice(`读取设置失败：${error?.message || '无法连接后端'}`, 'error')
  } finally {
    sectionLoading.value = false
  }
}

const openSettings = async () => {
  isOpen.value = true
  document.body.classList.add('settings-modal-open')
  window.addEventListener('keydown', onSettingsKeydown)
  await loadActiveSection()
}

const closeSettings = () => {
  isOpen.value = false
  document.body.classList.remove('settings-modal-open')
  window.removeEventListener('keydown', onSettingsKeydown)
}

const onSettingsKeydown = (event) => {
  if (event.key === 'Escape') closeSettings()
}

const selectSection = async (sectionId) => {
  if (sectionId === activeSection.value) return
  activeSection.value = sectionId
  await loadActiveSection()
}

const loadWorkflows = async () => {
  workflowLoading.value = true
  try {
    const rootDir = String(settings.comfyui?.root_dir || '').trim()
    const query = rootDir ? `?root_dir=${encodeURIComponent(rootDir)}` : ''
    const response = await fetch(`${API}/settings/comfyui/workflows${query}`)
    if (!response.ok) throw new Error('workflow list unavailable')
    const data = await response.json()
    workflowOptions.value = Array.isArray(data.workflows) ? data.workflows : []
  } catch (e) {
    workflowOptions.value = []
  } finally {
    workflowLoading.value = false
  }
}

onMounted(() => {
  window.addEventListener('memory-status-update', onMemoryStatusUpdate)
  window.addEventListener('memory-updated', onMemoryUpdated)
  window.addEventListener('memory-sync-progress', onMemorySyncProgress)
})

onUnmounted(() => {
  clearTimeout(noticeTimer)
  document.body.classList.remove('settings-modal-open')
  window.removeEventListener('keydown', onSettingsKeydown)
  window.removeEventListener('memory-status-update', onMemoryStatusUpdate)
  window.removeEventListener('memory-updated', onMemoryUpdated)
  window.removeEventListener('memory-sync-progress', onMemorySyncProgress)
})

watch(activeCharId, () => {
  if (!isOpen.value) return
  if (activeSection.value === 'character') loadCharacterProfileDocs()
  if (activeSection.value === 'memory') loadMemoryDocs()
})

const onMemoryStatusUpdate = () => {
  if (isOpen.value && activeSection.value === 'memory') loadMemoryDocs()
}

const onMemoryUpdated = (event) => {
  const character = event?.detail?.character
  if (character && character !== activeCharId.value) return
  if (isOpen.value && activeSection.value === 'memory') loadMemoryDocs()
}

const onMemorySyncProgress = (event) => {
  const detail = event?.detail || {}
  if (detail.character && detail.character !== activeCharId.value) return
  if (detail.target === 'vector') {
    memorySync.vector = detail.status || 'idle'
    memorySync.vectorRemaining = Number(detail.remaining || 0)
  } else if (detail.target === 'long_term') {
    memorySync.long_term = detail.status || 'idle'
    memorySync.longTermRemaining = Number(detail.remaining || 0)
  }
  if (detail.status === 'complete' && isOpen.value && activeSection.value === 'memory') {
    loadMemoryDocs()
  }
}

const normalizeMemorySettings = () => {
  const legacy = Number(settings.memory.turns_per_condense || 0)
  if (settings.memory.long_term_turns_per_refresh === undefined || settings.memory.long_term_turns_per_refresh === null) {
    if (Object.prototype.hasOwnProperty.call(settings.memory, 'long_term_turns_per_condense')) {
      settings.memory.long_term_turns_per_refresh = Number(settings.memory.long_term_turns_per_condense || 0)
    } else {
      settings.memory.long_term_turns_per_refresh = legacy || 15
    }
  }
  settings.memory.long_term_max_tokens = Math.min(
    50000,
    Math.max(1000, Number(settings.memory.long_term_max_tokens) || 5000)
  )
  if (settings.memory.soul_turns_per_refresh === undefined || settings.memory.soul_turns_per_refresh === null) {
    if (Object.prototype.hasOwnProperty.call(settings.memory, 'soul_turns_per_condense')) {
      settings.memory.soul_turns_per_refresh = Number(settings.memory.soul_turns_per_condense || 0)
    } else if (Object.prototype.hasOwnProperty.call(settings.memory, 'turns_per_condense')) {
      settings.memory.soul_turns_per_refresh = legacy
    } else {
      settings.memory.soul_turns_per_refresh = 15
    }
  }
  if (!settings.memory.retention_days) settings.memory.retention_days = 30
  if (typeof settings.memory.long_term_memory_enabled !== 'boolean') {
    settings.memory.long_term_memory_enabled = true
  }
  if (typeof settings.memory.vector_memory_enabled !== 'boolean') {
    settings.memory.vector_memory_enabled = settings.memory.vector_recall_enabled === true
  }
  delete settings.memory.vector_recall_enabled
  settings.memory.vector_top_k = Math.min(20, Math.max(1, Number(settings.memory.vector_top_k) || 5))
  const vectorDistance = Number(settings.memory.vector_max_distance)
  settings.memory.vector_max_distance = Math.min(2, Math.max(0, Number.isFinite(vectorDistance) ? vectorDistance : 0.55))
}

const onSaveProfile = async () => {
  const result = await saveProfile()
  if (result?.ok) showNotice('角色资料已保存')
  else showNotice(`保存角色失败：${result?.error || '无法连接后端'}`, 'error')
}

const applySkinMapping = (item) => {
  if (!profile.visual_anchor) {
    profile.visual_anchor = { role_tags: '', body_tags: '', appearance_tags: '' }
  }
  profile.visual_anchor.role_tags = item.role_tags || ''
  profile.visual_anchor.body_tags = item.body_tags || ''
  profile.visual_anchor.appearance_tags = item.appearance_tags || ''
}

const saveSkin = async () => {
  // visual_anchor.* 已由 v-model 直接绑定，无需重新构造。
  // saveProfile() 会从 profile.visual_anchor 读取并序列化。
  const result = await saveProfile()
  if (result?.ok) showNotice('视觉锚点已保存')
  else showNotice(`保存视觉锚点失败：${result?.error || '无法连接后端'}`, 'error')
}

const saveIdentity = async () => {
  const char = encodeURIComponent(activeCharId.value)
  await runSave(async () => {
    await requestJson(`${API}/characters/${char}/identity`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content: identityContent.value })
    }, '保存身份设定失败')
  })
}

const saveUserProfile = async () => {
  const char = encodeURIComponent(activeCharId.value)
  await runSave(async () => {
    const savedProfile = await requestJson(`${API}/characters/${char}/user-profile`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(userProfile)
    }, '保存用户信息失败')
    Object.assign(userProfile, { gender: '', user_pet_name: '', identity: '', communication_style: '', notes: '' }, savedProfile)
  })
}

const saveLongTerm = async () => {
  const char = encodeURIComponent(activeCharId.value)
  await runSave(async () => {
    await requestJson(`${API}/characters/${char}/long-term`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content: longTermContent.value })
    }, '保存长期记忆失败')
  })
}

const saveSoul = async () => {
  const char = encodeURIComponent(activeCharId.value)
  await runSave(async () => {
    await requestJson(`${API}/characters/${char}/soul`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content: soulContent.value })
    }, '保存 Soul 失败')
  })
}

const saveGeneral = async () => {
  const triggerTurns = Number(settings.context.history_turns_before_compression)
  const keepTurns = Number(settings.context.history_turns_to_keep)
  if (!Number.isInteger(triggerTurns) || triggerTurns < 2) {
    showNotice('压缩触发轮数必须是大于等于 2 的整数。', 'error')
    return
  }
  if (!Number.isInteger(keepTurns) || keepTurns < 1 || keepTurns >= triggerTurns) {
    showNotice('保留轮数必须是正整数，并且小于压缩触发轮数。', 'error')
    return
  }
  const context = {
    history_turns_before_compression: triggerTurns,
    history_turns_to_keep: keepTurns,
  }
  await runSave(async () => {
    await requestJson(`${API}/settings`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ context })
    }, '保存通用设置失败')
    Object.assign(settings.context, context)
  })
}

const saveComfyui = async () => {
  const comfyui = normalizeComfyuiOverrides()
  return runSave(async () => {
    await requestJson(`${API}/settings`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ comfyui })
    }, '保存 ComfyUI 设置失败')
    Object.assign(settings.comfyui, comfyui)
  })
}

const onImageGenerationToggle = (enabled) => {
  emit('toggle-image-generation', Boolean(enabled))
}

const onWorldTrackingToggle = (enabled) => {
  emit('toggle-world-tracking', Boolean(enabled))
}

const normalizeComfyuiOverrides = () => {
  const source = settings.comfyui || {}
  const optionalText = (value) => String(value ?? '').trim() || null
  const optionalNumber = (value) => {
    if (value === '' || value === null || value === undefined) return null
    const number = Number(value)
    return Number.isFinite(number) ? number : null
  }
  return {
    base_url: optionalText(source.base_url) || 'http://127.0.0.1:8188',
    root_dir: optionalText(source.root_dir) || 'D:\\ComfyUI',
    workflow: optionalText(source.workflow) || 'waiNSFWIllustrious_v140.json',
    negative_prompt: optionalText(source.negative_prompt),
    sampler: optionalText(source.sampler),
    scheduler: optionalText(source.scheduler),
    steps: optionalNumber(source.steps),
    cfg: optionalNumber(source.cfg),
    width: optionalNumber(source.width),
    height: optionalNumber(source.height)
  }
}

const resetComfyuiOverrides = async () => {
  Object.assign(settings.comfyui, {
    negative_prompt: null,
    sampler: null,
    scheduler: null,
    steps: null,
    cfg: null,
    width: null,
    height: null
  })
  await saveComfyui()
}

const saveMemorySettings = async () => {
  const memory = {
    ...settings.memory,
    long_term_memory_enabled: settings.memory.long_term_memory_enabled === true,
    long_term_turns_per_refresh: Number(settings.memory.long_term_turns_per_refresh || 0),
    long_term_max_tokens: Math.min(
      50000,
      Math.max(1000, Number(settings.memory.long_term_max_tokens) || 5000)
    ),
    soul_turns_per_refresh: Number(settings.memory.soul_turns_per_refresh || 0)
  }
  delete memory.turns_per_condense
  delete memory.long_term_turns_per_condense
  delete memory.soul_turns_per_condense
  delete memory.condensation_days
  delete memory.vector_recall_enabled
  await runSave(async () => {
    const savedSettings = await requestJson(`${API}/settings`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ memory })
    }, '保存记忆设置失败')
    settings.memory = savedSettings.memory
  })
}

const onVectorMemoryToggle = async (enabled) => {
  if (vectorMemorySaving.value) return
  const previous = settings.memory.vector_memory_enabled
  vectorMemorySaving.value = true
  settings.memory.vector_memory_enabled = Boolean(enabled)
  try {
    const memory = { ...settings.memory, vector_memory_enabled: Boolean(enabled) }
    delete memory.vector_recall_enabled
    const savedSettings = await requestJson(`${API}/settings`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ memory })
    }, '保存向量记忆开关失败')
    settings.memory = savedSettings.memory
    if (enabled) {
      try {
        const backfill = await requestJson(
          `${API}/memory/backfill?character=${encodeURIComponent(activeCharId.value)}`,
          { method: 'POST' },
          '启动向量补录失败'
        )
        memorySync.vector = backfill.targets?.includes('vector') ? 'syncing' : 'complete'
      } catch (error) {
        showNotice(`向量记忆已开启，但补录任务启动失败：${error?.message || '请稍后重试'}`, 'error')
        return
      }
    }
    showNotice(enabled
      ? '向量记忆已开启，正在后台补录关闭期间的记录。'
      : '向量记忆已关闭，已有索引已保留。')
  } catch (error) {
    settings.memory.vector_memory_enabled = previous
    showNotice(`保存向量记忆开关失败：${error?.message || '无法连接后端'}`, 'error')
  } finally {
    vectorMemorySaving.value = false
  }
}

const onLongTermMemoryToggle = async (enabled) => {
  if (longTermMemorySaving.value) return
  const previous = settings.memory.long_term_memory_enabled
  longTermMemorySaving.value = true
  settings.memory.long_term_memory_enabled = Boolean(enabled)
  try {
    const memory = {
      ...settings.memory,
      long_term_memory_enabled: Boolean(enabled)
    }
    const savedSettings = await requestJson(`${API}/settings`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ memory })
    }, '保存长期记忆开关失败')
    settings.memory = savedSettings.memory
    if (enabled) {
      try {
        const backfill = await requestJson(
          `${API}/memory/backfill?character=${encodeURIComponent(activeCharId.value)}`,
          { method: 'POST' },
          '启动长期记忆补录失败'
        )
        memorySync.long_term = backfill.targets?.includes('long_term') ? 'syncing' : 'complete'
      } catch (error) {
        showNotice(`长期记忆已开启，但补录任务启动失败：${error?.message || '请稍后重试'}`, 'error')
        return
      }
    }
    showNotice(enabled
      ? '长期记忆已开启，正在后台补充梳理关闭期间的记录。'
      : '长期记忆已关闭，已有内容已保留。')
  } catch (error) {
    settings.memory.long_term_memory_enabled = previous
    showNotice(`保存长期记忆开关失败：${error?.message || '无法连接后端'}`, 'error')
  } finally {
    longTermMemorySaving.value = false
  }
}

const triggerCondenseTarget = async (target) => {
  const char = activeCharId.value
  if (!char) {
    showNotice('当前角色还没加载完成', 'error')
    return
  }
  const r = await fetch(`${API}/memory/condense?character=${activeCharId.value}&target=${target}`, { method: 'POST' })
  const data = await r.json().catch(() => ({}))
  await loadMemoryDocs()
  if (!r.ok) {
    showNotice('复核失败，请稍后重试。', 'error')
    return
  }
  if (data.status === 'unchanged') {
    showNotice(target === 'soul'
      ? 'Soul 重新评估完成，当前人格与关系立场保持不变'
      : '长期记忆复核完成，没有需要沉淀的稳定变化', 'info')
    return
  }
  if (data.status === 'current') {
    showNotice(target === 'soul'
      ? 'Soul 已是最新状态，没有尚未复核的对话'
      : '长期记忆已是最新状态，没有尚未复核的对话', 'info')
    return
  }
  const result = data.result || {}
  if (result.soul || result.long_term) {
    const changed = [
      result.long_term ? '长期记忆' : '',
      result.soul ? 'Soul 人格与关系立场' : ''
    ].filter(Boolean).join('、')
    showNotice(`复核完成，已刷新：${changed}`)
  } else {
    const reason = result.reason || ''
    const messages = {
      invalid_output: target === 'soul'
        ? '刷新失败：模型连续两次没有返回符合 Soul 结构的结果'
        : '刷新失败：模型没有返回有效的长期记忆增量操作',
      invalid_operations: '刷新失败：模型返回的长期记忆操作未通过安全校验',
      content_blocked: '刷新失败：对话材料被当前模型的安全策略拒绝',
      context_rejected: '刷新失败：对话材料超过当前模型的上下文限制',
      request_timed_out: '刷新失败：模型响应超时，请稍后重试',
      rate_limited: '刷新失败：模型服务当前限流，请稍后重试',
      authentication_failed: '刷新失败：模型接口鉴权失败，请检查模型配置',
      connection_failed: '刷新失败：无法连接模型服务',
      provider_unavailable: '刷新失败：模型服务暂时不可用',
      write_error: '刷新失败：Soul 文件写入失败',
      stale_cursor: '刷新结果已过期，没有覆盖更新后的状态，请重试',
      stale_long_term: '刷新期间长期记忆已被手工修改，旧结果没有覆盖新内容，请重试',
      disabled: '长期记忆已关闭；已有内容仍然保留。',
      error: '刷新失败：后台处理长期记忆时发生异常'
    }
    showNotice(messages[reason] || '刷新失败：模型服务返回异常，请稍后重试', 'error')
  }
}

const triggerLongTermCondense = () => triggerCondenseTarget('long_term')
const triggerSoulRefresh = () => triggerCondenseTarget('soul')
</script>

<style scoped>
:global(body.settings-modal-open) { overflow: hidden; }
.settings-launcher {
  position: fixed;
  right: 20px;
  bottom: 20px;
  z-index: 60;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 42px;
  padding: 0 16px;
  border: 1px solid rgba(99, 102, 241, 0.24);
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.94);
  color: var(--text-dark);
  box-shadow: 0 12px 35px rgba(43, 50, 86, 0.17);
  backdrop-filter: blur(12px);
  cursor: pointer;
  font-size: 13px;
  font-weight: 650;
  transition: transform var(--transition-fast), box-shadow var(--transition-fast), color var(--transition-fast);
}
.settings-launcher:hover { color: var(--primary); transform: translateY(-2px); box-shadow: 0 16px 40px rgba(43, 50, 86, 0.22); }
.settings-launcher__icon { font-size: 16px; }
.settings-overlay {
  position: fixed;
  inset: 0;
  z-index: 1000;
  display: grid;
  place-items: center;
  padding: 28px;
  background: rgba(28, 31, 43, 0.54);
  backdrop-filter: blur(8px);
}
.settings-dialog {
  display: flex;
  flex-direction: column;
  width: min(1120px, 100%);
  height: min(860px, calc(100vh - 56px));
  height: min(860px, calc(100dvh - 56px));
  overflow: hidden;
  border: 1px solid rgba(255, 255, 255, 0.55);
  border-radius: 22px;
  background: #f7f8fb;
  box-shadow: 0 32px 90px rgba(16, 20, 36, 0.32);
}
.dialog-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 82px;
  padding: 16px 22px 15px 28px;
  border-bottom: 1px solid var(--border-light);
  background: rgba(255, 255, 255, 0.88);
}
.dialog-header h1 { margin: 2px 0 0; color: #30323b; font-size: 24px; letter-spacing: -0.02em; }
.eyebrow { color: var(--primary); font-size: 10px; font-weight: 750; letter-spacing: 0.14em; }
.icon-btn {
  display: grid;
  width: 38px;
  height: 38px;
  place-items: center;
  border: 1px solid var(--border-light);
  border-radius: 50%;
  background: var(--white);
  color: var(--text-light);
  cursor: pointer;
  font-size: 24px;
  line-height: 1;
}
.icon-btn:hover { color: var(--text-dark); background: var(--bg-lighter); }
.dialog-layout { display: grid; grid-template-columns: 242px minmax(0, 1fr); min-height: 0; flex: 1; }
.settings-nav {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 20px 14px;
  border-right: 1px solid var(--border-light);
  background: rgba(255, 255, 255, 0.72);
}
.settings-nav button {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  padding: 11px 12px;
  border: 1px solid transparent;
  border-radius: 11px;
  background: transparent;
  color: var(--text-light);
  cursor: pointer;
  text-align: left;
  transition: background var(--transition-fast), border-color var(--transition-fast), color var(--transition-fast);
}
.settings-nav button:hover { color: var(--text-dark); background: rgba(99, 102, 241, 0.055); }
.settings-nav button.active { border-color: rgba(99, 102, 241, 0.16); background: rgba(99, 102, 241, 0.1); color: var(--primary); }
.settings-nav button > span:last-child { display: flex; min-width: 0; flex-direction: column; }
.settings-nav strong { font-size: 13px; font-weight: 700; }
.settings-nav small { margin-top: 3px; color: inherit; font-size: 10px; opacity: 0.72; white-space: nowrap; }
.nav-icon { display: grid; width: 28px; height: 28px; flex: 0 0 auto; place-items: center; border-radius: 8px; background: rgba(99, 102, 241, 0.08); font-size: 16px; }
.settings-content { min-width: 0; overflow-y: auto; padding: 28px 30px 50px; }
.page-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 20px; margin-bottom: 22px; }
.page-heading h2 { margin: 0; color: #30323b; font-size: 22px; letter-spacing: -0.02em; }
.page-heading p { max-width: 620px; margin: 7px 0 0; color: var(--text-light); font-size: 12px; line-height: 1.65; }
.character-chip { padding: 7px 11px; border: 1px solid var(--border-light); border-radius: 999px; background: var(--white); color: var(--text-light); font-size: 11px; white-space: nowrap; }
.section-stack { display: flex; flex-direction: column; gap: 18px; }
.card-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px; align-items: start; }
.form-grid { display: grid; gap: 14px; }
.form-grid--two { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.form-grid--three { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.form-field { display: flex; min-width: 0; flex-direction: column; gap: 7px; margin-bottom: 14px; }
.form-field:last-child { margin-bottom: 0; }
.form-field label { color: #5d606b; font-size: 11px; font-weight: 650; letter-spacing: 0.01em; }
.form-field input, .form-field textarea, .form-field select, .inline-control input, .inline-control select {
  width: 100%;
  min-height: 40px;
  padding: 9px 11px;
  border: 1px solid #dfe2e9;
  border-radius: 9px;
  outline: none;
  background: #fafbfc;
  color: var(--text-dark);
  font: inherit;
  font-size: 12px;
  transition: border-color var(--transition-fast), box-shadow var(--transition-fast), background var(--transition-fast);
}
.form-field textarea { resize: vertical; line-height: 1.6; }
.form-field input:focus, .form-field textarea:focus, .form-field select:focus, .inline-control input:focus, .inline-control select:focus { border-color: var(--primary); background: #fff; box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.11); }
.form-field input:disabled { color: #9da1aa; background: #f0f1f4; }
.document-editor { min-height: 260px; font-family: ui-monospace, SFMono-Regular, Consolas, monospace !important; font-size: 12px !important; }
.field-hint { margin: 0; color: var(--text-light); font-size: 11px; line-height: 1.65; }
.input-suffix { display: flex; align-items: stretch; }
.input-suffix input { border-radius: 9px 0 0 9px; }
.input-suffix span { display: flex; align-items: center; padding: 0 10px; border: 1px solid #dfe2e9; border-left: 0; border-radius: 0 9px 9px 0; background: #f1f2f5; color: var(--text-light); font-size: 10px; white-space: nowrap; }
.primary-btn, .secondary-btn, .danger-btn {
  min-height: 36px;
  padding: 8px 15px;
  border-radius: 9px;
  cursor: pointer;
  font-size: 12px;
  font-weight: 650;
  transition: transform var(--transition-fast), box-shadow var(--transition-fast), background var(--transition-fast);
}
.primary-btn { border: 0; background: linear-gradient(135deg, var(--gradient-start), var(--gradient-end)); color: #fff; box-shadow: 0 6px 16px rgba(99, 102, 241, 0.18); }
.primary-btn:hover { transform: translateY(-1px); box-shadow: 0 9px 22px rgba(99, 102, 241, 0.24); }
.secondary-btn { border: 1px solid var(--border-light); background: #fff; color: #656873; }
.secondary-btn:hover { background: var(--bg-lighter); color: var(--text-dark); }
.secondary-btn--small { min-height: 30px; padding: 5px 10px; font-size: 10px; }
.danger-btn { margin-right: auto; border: 1px solid #fecaca; background: #fff; color: #dc2626; }
.primary-btn:disabled, .secondary-btn:disabled, .danger-btn:disabled { cursor: not-allowed; opacity: 0.55; transform: none; }
.notice { display: flex; align-items: flex-start; gap: 10px; margin-bottom: 18px; padding: 11px 13px; border: 1px solid #dbe2ff; border-radius: 10px; background: #f4f6ff; color: #525b81; }
.notice > span { display: grid; width: 20px; height: 20px; flex: 0 0 auto; place-items: center; border-radius: 50%; background: rgba(99, 102, 241, 0.12); font-size: 11px; font-weight: 800; }
.notice p { flex: 1; margin: 1px 0 0; font-size: 11px; line-height: 1.6; }
.notice button { border: 0; background: transparent; color: inherit; cursor: pointer; }
.notice--success { border-color: #bbf7d0; background: #f0fdf4; color: #287044; }
.notice--error { border-color: #fecaca; background: #fff5f5; color: #b4232d; }
.loading-state, .empty-state { padding: 30px; border: 1px dashed var(--border-light); border-radius: var(--radius-md); color: var(--text-light); text-align: center; font-size: 12px; }
.status-badge { display: inline-flex; align-items: center; min-height: 24px; padding: 3px 9px; border-radius: 999px; background: #eef0f4; color: #7a7e87; font-size: 9px; font-weight: 750; white-space: nowrap; }
.status-badge--on { background: #e9f9ef; color: #24804a; }
.status-badge--warn { background: #fff7df; color: #aa7212; }
.advanced-block { margin-top: 20px; padding-top: 18px; border-top: 1px solid var(--border-light); }
.advanced-block .secondary-btn { margin-top: 13px; }
.advanced-details { margin-top: 14px; border: 1px solid var(--border-light); border-radius: 10px; background: #fafbfc; }
.advanced-details summary { padding: 13px 14px; color: #5e626d; cursor: pointer; font-size: 12px; font-weight: 700; }
.advanced-details summary span { margin-left: 8px; color: var(--text-light); font-size: 10px; font-weight: 400; }
.advanced-details__content { padding: 5px 14px 16px; }
.inline-control { display: flex; align-items: center; gap: 10px; }
.inline-control > input, .inline-control > select { min-width: 0; flex: 1; }
.provider-row { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: center; gap: 10px; min-height: 45px; border-bottom: 1px solid var(--border-light); }
.provider-row:last-of-type { border-bottom: 0; }
.provider-row strong { color: var(--text-dark); font-size: 12px; }
.provider-key { margin-top: 14px; padding-top: 14px; border-top: 1px solid var(--border-light); }
@media (max-width: 900px) {
  .settings-overlay { padding: 16px; }
  .settings-dialog { height: calc(100dvh - 32px); }
  .dialog-layout { grid-template-columns: 82px minmax(0, 1fr); }
  .settings-nav { padding: 16px 10px; }
  .settings-nav button { justify-content: center; padding: 10px 6px; }
  .settings-nav button > span:last-child { display: none; }
  .card-grid, .form-grid--three { grid-template-columns: 1fr; }
}
@media (max-width: 640px) {
  .settings-launcher { right: 12px; bottom: 12px; width: 42px; padding: 0; justify-content: center; }
  .settings-launcher > span:last-child { display: none; }
  .settings-overlay { padding: 0; }
  .settings-dialog { width: 100%; height: 100dvh; border: 0; border-radius: 0; }
  .dialog-header { min-height: 68px; padding: 12px 15px 10px 18px; }
  .dialog-header h1 { font-size: 20px; }
  .dialog-layout { display: flex; flex-direction: column; }
  .settings-nav { flex-direction: row; flex: 0 0 auto; overflow-x: auto; padding: 8px 10px; border-right: 0; border-bottom: 1px solid var(--border-light); }
  .settings-nav button { width: auto; min-width: 50px; }
  .settings-nav button > span:last-child { display: none; }
  .settings-content { padding: 20px 14px 40px; }
  .page-heading { margin-bottom: 16px; }
  .page-heading h2 { font-size: 19px; }
  .character-chip { display: none; }
  .form-grid--two { grid-template-columns: 1fr; }
  .inline-control { align-items: stretch; flex-direction: column; }
  .inline-control > button { width: 100%; }
}
</style>
