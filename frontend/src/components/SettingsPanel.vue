<template>
  <div class="settings-panel" :class="{ open: isOpen }">
    <div class="toggle" @click="isOpen = !isOpen">
      {{ isOpen ? '▼' : '▲' }} 设置
    </div>
    <div v-if="isOpen" class="content">
      <div class="tabs">
        <button v-for="t in tabs" :key="t" @click="activeTab = t" :class="{ active: activeTab === t }">{{ t }}</button>
      </div>
      <div v-if="saved" class="saved">已保存并生效</div>

      <div v-if="activeTab === '通用'" class="tab-content">
        <div class="form-field">
          <label>上下文窗口 (K)</label>
          <input v-model.number="contextWindowK" type="number" min="8" max="1024" step="1" />
        </div>
        <div class="form-field">
          <label>压缩后保留比例</label>
          <input v-model.number="settings.context.compress_at" type="number" step="0.05" min="0.5" max="0.95" />
          <div class="field-hint">上下文达到 {{ contextWindowK }}K 上限时压缩，完成后回落到约 {{ compressionTargetK }}K。</div>
        </div>
        <button @click="saveGeneral" class="save-btn">保存设置</button>
      </div>

      <div v-if="activeTab === '角色'" class="tab-content">
        <div class="form-card">
          <div class="form-row">
            <div class="form-field">
              <label>角色 ID</label>
              <input :value="activeCharId" disabled />
            </div>
            <div class="form-field">
              <label>名称</label>
              <input v-model="profile.name" />
            </div>
            <div class="form-field">
              <label>性别</label>
              <select v-model="profile.gender">
                <option value="">未设置</option>
                <option value="female">女性</option>
                <option value="male">男性</option>
                <option value="other">其他</option>
              </select>
            </div>
          </div>
          <div class="form-field">
            <label>头像 emoji</label>
            <input v-model="profile.avatar" />
          </div>
          <button @click="onSaveProfile" class="save-btn">保存角色</button>
        </div>
        <div class="form-card" v-if="identityContent !== undefined">
          <div class="form-field">
            <label>身份设定 (identity.md)</label>
            <textarea v-model="identityContent" rows="15" style="font-family:monospace;font-size:13px;"></textarea>
          </div>
          <button @click="saveIdentity" class="save-btn">保存身份设定</button>
        </div>
      </div>

      <div v-if="activeTab === '用户'" class="tab-content">
        <div class="form-card">
          <div class="form-field">
            <label>玩家性别</label>
            <select v-model="userProfile.gender">
              <option value="">未设置</option>
              <option value="female">女性</option>
              <option value="male">男性</option>
              <option value="other">其他</option>
            </select>
          </div>
          <div class="form-field">
            <label>当前称呼</label>
            <input v-model="userProfile.user_pet_name" :placeholder="`${profile.name || activeCharId}当前对用户的称呼`" />
          </div>
          <div class="form-field">
            <label>用户身份描述</label>
            <textarea v-model="userProfile.identity" rows="4" placeholder="描述用户是谁、处在什么角色和关系位置"></textarea>
          </div>
          <div class="form-field">
            <label>沟通偏好</label>
            <textarea v-model="userProfile.communication_style" rows="2" placeholder="例如：喜欢直接一点、喜欢被温柔提醒"></textarea>
          </div>
          <div class="form-field">
            <label>备注</label>
            <textarea v-model="userProfile.notes" rows="3" placeholder="只写稳定的基础信息；喜欢、不喜欢和重要事件会沉淀到长期记忆"></textarea>
          </div>
          <button @click="saveUserProfile" class="save-btn">保存用户信息</button>
        </div>
      </div>

      <div v-if="activeTab === '皮肤'" class="tab-content">
        <div class="form-card">
          <SkinTagAssistant @apply="applySkinMapping" />
          <div class="form-field">
            <label>角色锚点标签</label>
            <textarea v-model="profile.visual_anchor.role_tags" rows="2" placeholder="danbooru 角色名或稳定识别标签，例如 hatsune_miku, solo"></textarea>
          </div>
          <div class="form-field">
            <label>体型标签</label>
            <textarea v-model="profile.visual_anchor.body_tags" rows="2" placeholder="petite, small breasts, slim"></textarea>
          </div>
          <div class="form-field">
            <label>外貌标签</label>
            <textarea v-model="profile.visual_anchor.appearance_tags" rows="3" placeholder="green hair, twintails, blue eyes"></textarea>
          </div>
          <button @click="saveSkin" class="save-btn">保存皮肤</button>
        </div>
      </div>

      <div v-if="activeTab === '生图'" class="tab-content">
        <div class="form-field">
          <label class="checkbox-label">
            <input
              type="checkbox"
              :checked="settings.image_generation.enabled"
              @change="saveImageGeneration"
            />
            自动生成图片
          </label>
          <div class="field-hint">关闭后仅进行文字互动；剧情、服饰与场景仍会正常推进。新设置从下一回合生效。</div>
        </div>
        <div class="form-field">
          <label>ComfyUI 服务地址</label>
          <input v-model="settings.comfyui.base_url" placeholder="http://127.0.0.1:8188" />
          <div class="field-hint">填写 ComfyUI 实际 API 地址；支持反向代理地址和路径前缀。</div>
        </div>
        <div class="form-field">
          <label>ComfyUI 根目录</label>
          <input v-model="settings.comfyui.root_dir" @change="loadWorkflows" placeholder="D:\\ComfyUI" />
          <div class="field-hint">工作流将从 &lt;根目录&gt;\\ComfyUI\\user\\default\\workflows 读取。</div>
        </div>
        <div class="form-field">
          <label>工作流</label>
          <select v-model="settings.comfyui.workflow" :disabled="workflowLoading">
            <option v-if="workflowOptions.length === 0" :value="settings.comfyui.workflow">
              {{ workflowLoading ? '正在读取工作流…' : (settings.comfyui.workflow || '未找到工作流') }}
            </option>
            <option v-for="workflow in workflowOptions" :key="workflow" :value="workflow">{{ workflow }}</option>
          </select>
          <div class="field-hint" v-if="workflowOptions.length">已读取 {{ workflowOptions.length }} 个工作流文件。</div>
          <div class="field-hint" v-else-if="!workflowLoading">未在该目录找到 JSON 工作流，请检查根目录。</div>
        </div>
        <div class="form-field">
          <label>负面提示词</label>
          <textarea v-model="settings.comfyui.negative_prompt" rows="2" placeholder="留空则使用工作流默认值"></textarea>
        </div>
        <div class="form-row">
          <div class="form-field"><label>采样器</label><input v-model="settings.comfyui.sampler" placeholder="留空则使用工作流默认值" /></div>
          <div class="form-field"><label>调度器</label><input v-model="settings.comfyui.scheduler" placeholder="留空则使用工作流默认值" /></div>
        </div>
        <div class="form-row">
          <div class="form-field"><label>步数</label><input v-model.number="settings.comfyui.steps" type="number" placeholder="继承" /></div>
          <div class="form-field"><label>CFG</label><input v-model.number="settings.comfyui.cfg" type="number" step="0.5" placeholder="继承" /></div>
        </div>
        <div class="form-row">
          <div class="form-field"><label>宽度</label><input v-model.number="settings.comfyui.width" type="number" placeholder="继承" /></div>
          <div class="form-field"><label>高度</label><input v-model.number="settings.comfyui.height" type="number" placeholder="继承" /></div>
        </div>
        <p class="field-hint">除工作流外，留空表示继承所选工作流的节点默认值。</p>
        <button @click="resetComfyuiOverrides" class="cancel-btn">恢复工作流默认参数</button>
        <button @click="saveComfyui" class="save-btn">保存设置</button>
      </div>

      <div v-if="activeTab === '记忆'" class="tab-content">
        <div class="memory-grid">
          <div class="form-card memory-pane">
            <div class="pane-head">
              <div class="pane-title">长期记忆</div>
              <button @click="triggerLongTermCondense" class="save-btn">刷新记忆</button>
            </div>
            <div class="form-field">
              <label>每几轮刷新</label>
              <input v-model.number="settings.memory.long_term_turns_per_refresh" type="number" min="0" />
            </div>
            <div class="form-field">
              <label>长期记忆容量 (K Tokens)</label>
              <input v-model.number="longTermCapacityK" type="number" min="1" max="50" step="1" />
              <div class="field-hint">
                当前约 {{ longTermUsedK }}K / {{ longTermCapacityK }}K（{{ longTermUsagePercent }}%）。
                每次刷新会同时新增、合并和归档，重要记忆不会按长度强制删除。
              </div>
            </div>
            <button @click="saveMemorySettings" class="cancel-btn">保存设置</button>
            <div class="form-field">
              <label>long_term.md</label>
              <textarea v-model="longTermContent" rows="14" style="font-family:monospace;font-size:13px;"></textarea>
            </div>
            <button @click="saveLongTerm" class="save-btn">保存长期记忆</button>
          </div>
          <div class="form-card memory-pane">
            <div class="pane-head">
              <div class="pane-title">Soul：人格与关系立场</div>
              <button @click="triggerSoulRefresh" class="save-btn">重新评估 Soul</button>
            </div>
            <div class="form-field">
              <label>每几轮重新评估</label>
              <input v-model.number="settings.memory.soul_turns_per_refresh" type="number" min="0" />
            </div>
            <button @click="saveMemorySettings" class="cancel-btn">保存设置</button>
            <div class="form-field">
              <label>soul.md</label>
              <textarea v-model="soulContent" rows="14" style="font-family:monospace;font-size:13px;"></textarea>
            </div>
            <button @click="saveSoul" class="save-btn">保存灵魂</button>
          </div>
        </div>
      </div>

      <div v-if="activeTab === '模型'" class="tab-content">
        <div class="form-card">
          <div style="font-size:13px;font-weight:600;margin-bottom:8px;color:var(--text-dark);">供应商密钥</div>
          <div v-if="providers.length === 0" style="color:var(--text-light);font-size:12px;">暂无供应商，创建模型时会自动出现</div>
          <div v-for="pv in providers" :key="pv.name" style="display:flex;align-items:center;gap:8px;margin-bottom:6px;">
            <span style="font-size:13px;flex:1;">{{ pv.name }}</span>
            <span :style="{fontSize:'11px',color:pv.has_key?'#4ade80':'#f59e0b'}">{{ pv.has_key ? '已设置' : '未设置' }}</span>
            <button @click="editingProviderKey = (editingProviderKey === pv.name ? null : pv.name); newProviderKey = ''" class="cancel-btn" style="font-size:11px;padding:4px 10px;">
              {{ editingProviderKey === pv.name ? '取消' : pv.has_key ? '修改' : '设置' }}
            </button>
          </div>
          <div v-if="editingProviderKey" style="display:flex;gap:8px;margin-top:8px;">
            <input v-model="newProviderKey" type="password" :placeholder="editingProviderKey + ' 的 API Key'" style="flex:1;padding:6px 10px;border:1px solid var(--border-light);border-radius:var(--radius-sm);font-size:12px;" />
            <button @click="saveProviderKey(editingProviderKey)" class="save-btn" style="font-size:11px;padding:6px 14px;">保存密钥</button>
          </div>
        </div>

        <div class="form-field">
          <label>当前模型</label>
          <div style="display:flex;gap:8px;">
            <select v-model="activeProfileName" @change="onSwitchProfile" style="flex:1;">
              <option v-for="p in llmProfiles" :key="p.name" :value="p.name">{{ p.name }} - {{ p.model }}</option>
            </select>
            <button @click="editProfile(activeProfileName)" class="cancel-btn" style="white-space:nowrap;">编辑</button>
          </div>
        </div>
        <div v-if="editingProfile" class="form-card">
          <div class="form-row">
            <div class="form-field"><label>名称</label><input v-model="editingProfile.name" /></div>
            <div class="form-field"><label>Provider</label><input v-model="editingProfile.provider" /></div>
          </div>
          <div class="form-field">
            <label>Model</label>
            <div style="display:flex;gap:8px;">
              <input v-model="editingProfile.model" list="model-list" style="flex:1;" />
              <datalist id="model-list">
                <option v-for="m in fetchedModels" :key="m" :value="m" />
              </datalist>
              <button @click="fetchModels" class="cancel-btn" style="white-space:nowrap;">获取模型</button>
            </div>
          </div>
          <div class="form-field"><label>Base URL</label><input v-model="editingProfile.base_url" /></div>
          <div class="form-row">
            <div class="form-field"><label>Temperature</label><input v-model.number="editingProfile.temperature" type="number" step="0.1" /></div>
            <div class="form-field"><label>Max Tokens</label><input v-model.number="editingProfile.max_tokens" type="number" /></div>
          </div>
          <div style="display:flex;gap:12px;">
            <button @click="saveProfileEdit" class="save-btn">保存模型</button>
            <button @click="deleteProfile" class="cancel-btn">删除</button>
          </div>
        </div>
        <button @click="newProfile" class="save-btn">+ 新增模型</button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onUnmounted, watch } from 'vue'
import { useCharacter } from '../composables/useCharacter.js'
import SkinTagAssistant from './SkinTagAssistant.vue'

const { profile, activeCharId, saveProfile } = useCharacter()

const API = '/api'
const isOpen = ref(false)
const activeTab = ref('通用')
const tabs = ['通用', '角色', '用户', '皮肤', '生图', '记忆', '模型']
const saved = ref(false)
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
  context: { max_tokens: 16000, compress_at: 0.85 },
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
  image_generation: { enabled: true },
  memory: {
    retention_days: 30,
    long_term_turns_per_refresh: 15,
    long_term_max_tokens: 5000,
    soul_turns_per_refresh: 15,
    vector_recall_enabled: true,
    vector_top_k: 5,
    vector_max_distance: 0.55
  },
})

const contextWindowK = computed({
  get: () => Math.round(settings.context.max_tokens / 1000),
  set: (val) => { settings.context.max_tokens = Math.round(val * 1000) }
})

const compressionTargetK = computed(() => {
  const windowK = Number(contextWindowK.value) || 0
  const ratio = Number(settings.context.compress_at) || 0
  return Math.round(windowK * ratio * 10) / 10
})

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

const showSaved = () => {
  saved.value = true
  setTimeout(() => saved.value = false, 2000)
}

const requestJson = async (url, options, fallbackMessage = '请求失败') => {
  const response = await fetch(url, options)
  const data = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new Error(data.detail || response.statusText || fallbackMessage)
  }
  return data
}

const runSave = async (action, fallbackMessage = '保存失败') => {
  try {
    await action()
    showSaved()
    return true
  } catch (error) {
    alert(`${fallbackMessage}：${error?.message || '无法连接后端'}`)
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

const loadCharacterDocs = async () => {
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
  try {
    const r = await fetch(`${API}/characters/${encodedChar}/long-term`)
    if (r.ok) longTermContent.value = (await r.json()).content
  } catch (e) { /* ignore */ }
  try {
    const r = await fetch(`${API}/characters/${encodedChar}/soul`)
    if (r.ok) soulContent.value = (await r.json()).content
  } catch (e) { /* ignore */ }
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

onMounted(async () => {
  try {
    const s = await fetch(`${API}/settings`).then(r => r.json())
    Object.assign(settings, s)
    normalizeMemorySettings()
  } catch (e) { console.error('加载设置失败:', e) }
  await loadWorkflows()
  await loadCharacterDocs()
  await loadProfiles()
  await loadProviders()
  window.addEventListener('memory-status-update', onMemoryStatusUpdate)
  window.addEventListener('memory-updated', onMemoryUpdated)
})

onUnmounted(() => {
  window.removeEventListener('memory-status-update', onMemoryStatusUpdate)
  window.removeEventListener('memory-updated', onMemoryUpdated)
})

watch(activeCharId, loadCharacterDocs)
watch(activeTab, (tab) => {
  if (tab === '记忆') loadCharacterDocs()
})

const onMemoryStatusUpdate = () => {
  if (activeTab.value === '记忆') loadCharacterDocs()
}

const onMemoryUpdated = (event) => {
  const character = event?.detail?.character
  if (character && character !== activeCharId.value) return
  if (activeTab.value === '记忆') loadCharacterDocs()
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
}

const onSaveProfile = async () => {
  const result = await saveProfile()
  if (result?.ok) showSaved()
  else alert(`保存角色失败：${result?.error || '无法连接后端'}`)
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
  if (result?.ok) showSaved()
  else alert(`保存皮肤失败：${result?.error || '无法连接后端'}`)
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
  const maxK = Math.min(1024, Math.max(8, Number(contextWindowK.value) || 16))
  const compressAt = Math.min(0.95, Math.max(0.5, Number(settings.context.compress_at) || 0.85))
  const context = {
    max_tokens: Math.round(maxK * 1000),
    compress_at: compressAt,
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

const saveImageGeneration = async (event) => {
  const enabled = Boolean(event.target.checked)
  const previous = Boolean(settings.image_generation?.enabled)
  const savedSuccessfully = await runSave(async () => {
    const updated = await requestJson(`${API}/settings`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ image_generation: { enabled } })
    }, '保存生图开关失败')
    Object.assign(settings.image_generation, updated.image_generation)
    window.dispatchEvent(new CustomEvent('image-generation-setting-changed', {
      detail: { enabled: updated.image_generation.enabled }
    }))
  }, '保存生图开关失败')
  if (!savedSuccessfully) event.target.checked = previous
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
  await runSave(async () => {
    await requestJson(`${API}/settings`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ memory })
    }, '保存记忆设置失败')
    settings.memory = memory
  })
}

const triggerCondenseTarget = async (target) => {
  const char = activeCharId.value
  if (!char) {
    alert('当前角色还没加载完成')
    return
  }
  const r = await fetch(`${API}/memory/condense?character=${activeCharId.value}&target=${target}`, { method: 'POST' })
  const data = await r.json().catch(() => ({}))
  await loadCharacterDocs()
  if (!r.ok) {
    alert('沉淀失败')
    return
  }
  if (data.status === 'unchanged') {
    alert(target === 'soul'
      ? 'Soul 重新评估完成，当前人格与关系立场保持不变'
      : '长期记忆复核完成，没有需要沉淀的稳定变化')
    return
  }
  if (data.status === 'current') {
    alert(target === 'soul'
      ? 'Soul 已是最新状态，没有尚未复核的对话'
      : '长期记忆已是最新状态，没有尚未复核的对话')
    return
  }
  const result = data.result || {}
  if (result.soul || result.long_term) {
    const changed = [
      result.long_term ? '长期记忆' : '',
      result.soul ? 'Soul 人格与关系立场' : ''
    ].filter(Boolean).join('、')
    alert(`沉淀完成，已刷新：${changed}`)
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
      error: '刷新失败：后台处理长期记忆时发生异常'
    }
    alert(messages[reason] || '刷新失败：模型服务返回异常，请稍后重试')
  }
}

const triggerLongTermCondense = () => triggerCondenseTarget('long_term')
const triggerSoulRefresh = () => triggerCondenseTarget('soul')
</script>

<style scoped>
.settings-panel {
  background: var(--white);
  border-top: 1px solid var(--border-light);
  box-shadow: 0 -2px 12px rgba(0,0,0,0.04);
}
.toggle {
  padding: 10px 16px;
  cursor: pointer;
  font-size: 13px;
  color: var(--text-light);
  user-select: none;
  text-align: center;
  font-weight: 500;
  transition: background var(--transition-fast);
}
.toggle:hover { background: var(--bg-lighter); color: var(--primary); }
.content { padding: 16px; max-height: 380px; overflow-y: auto; }
.tabs {
  display: flex;
  gap: 0;
  border-bottom: 2px solid var(--border-light);
  margin-bottom: 16px;
}
.tabs button {
  border: none;
  background: none;
  padding: 8px 16px;
  cursor: pointer;
  font-size: 13px;
  color: var(--text-light);
  border-bottom: 2px solid transparent;
  margin-bottom: -2px;
  transition: all var(--transition-fast);
}
.tabs button.active {
  color: var(--primary);
  border-bottom-color: var(--primary);
  font-weight: 600;
}
.tabs button:not(.active):hover { color: var(--text-dark); }
.tab-content { display: flex; flex-direction: column; gap: 12px; }
.form-field { display: flex; flex-direction: column; gap: 4px; flex: 1; min-width: 0; }
.form-field label { font-size: 12px; font-weight: 500; color: var(--text-light); }
.form-field input, .form-field textarea, .form-field select {
  width: 100%;
  padding: 8px 12px;
  border: 1px solid var(--border-light);
  border-radius: var(--radius-sm);
  font-size: 13px;
  color: var(--text-dark);
  background: var(--bg-lighter);
  transition: border-color var(--transition-fast), box-shadow var(--transition-fast);
  font-family: inherit;
}
.form-field input:focus, .form-field textarea:focus {
  outline: none;
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(99,102,241,0.1);
  background: var(--white);
}
.form-field textarea { resize: vertical; min-height: 38px; }
.form-card { background: var(--bg-lighter); border-radius: var(--radius-sm); padding: 12px; }
.form-row { display: flex; gap: 12px; }
.memory-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.memory-pane { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.pane-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.pane-title { font-size: 13px; font-weight: 700; color: var(--text-dark); }
.save-btn {
  background: linear-gradient(135deg, var(--gradient-start), var(--gradient-end));
  color: #fff;
  border: none;
  padding: 8px 20px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  font-size: 13px;
  font-weight: 500;
  align-self: flex-start;
  box-shadow: var(--shadow-sm);
  transition: transform var(--transition-fast), box-shadow var(--transition-fast);
}
.save-btn:hover { transform: translateY(-1px); box-shadow: var(--shadow-md); }
.save-btn:active { transform: translateY(0); }
.save-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.saved { color: #4ade80; font-size: 13px; font-weight: 500; }
.cancel-btn {
  background: var(--bg-lighter);
  border: 1px solid var(--border-light);
  padding: 8px 20px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  font-size: 13px;
  color: var(--text-light);
}
@media (max-width: 860px) {
  .memory-grid { grid-template-columns: 1fr; }
}
</style>
