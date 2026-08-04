import { ref, reactive } from 'vue'

const API = '/api'

// 模块级单例 — 所有调用者共享同一份数据
const characters = ref([])
const activeCharId = ref('')
const profile = reactive({
  name: '',
  gender: '',
  avatar: '',
  initial_scene: {
    concept: '',
    opening_mode: 'character_first',
    revision: 1
  },
  visual_anchor: {
    role_tags: '',
    body_tags: '',
    appearance_tags: ''
  }
})
const loading = ref(false)

const emptyProfile = () => ({
  name: '',
  gender: '',
  avatar: '',
  initial_scene: {
    concept: '',
    opening_mode: 'character_first',
    revision: 1
  },
  visual_anchor: {
    role_tags: '',
    body_tags: '',
    appearance_tags: ''
  }
})

const normalizeVisual = (raw) => ({
  role_tags: '',
  body_tags: '',
  appearance_tags: '',
  ...(raw || {})
})

const applyProfile = (raw = {}) => {
  const visual = normalizeVisual(
    raw.visual_anchor ||
      (raw.avatar_role || raw.body_type || raw.appearance
        ? {
            role_tags: raw.avatar_role || '',
            body_tags: raw.body_type || '',
            appearance_tags: raw.appearance || ''
          }
        : null)
  )
  const normalized = {
    name: raw.name || '',
    gender: raw.gender || '',
    avatar: raw.avatar || '',
    initial_scene: {
      concept: raw.initial_scene?.concept || '',
      opening_mode: raw.initial_scene?.opening_mode || 'character_first',
      revision: raw.initial_scene?.revision || 1
    },
    visual_anchor: visual
  }
  Object.assign(profile, emptyProfile(), normalized)
  return normalized
}

export function useCharacter() {
  const loadAll = async () => {
    loading.value = true
    try {
      const res = await fetch(`${API}/characters`).then(r => r.json())
      characters.value = res.characters || []
      if (res.active) {
        activeCharId.value = res.active
        await loadProfile(res.active)
      }
    } catch (e) {
      console.error('加载角色列表失败:', e)
    } finally {
      loading.value = false
    }
  }

  const loadProfile = async (charId) => {
    try {
      const res = await fetch(`${API}/characters/${encodeURIComponent(charId)}/profile`)
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data.detail || res.statusText || '加载角色资料失败')
      return applyProfile(data)
    } catch (e) {
      console.error('加载角色资料失败:', e)
      return null
    }
  }

  const switchCharacter = async (name) => {
    await fetch(`${API}/characters/switch?name=${name}`, { method: 'POST' })
    window.location.reload()
  }

  const saveProfile = async () => {
    const charId = activeCharId.value
    if (!charId) {
      return { ok: false, error: '无法保存：未知角色 ID' }
    }
    const payload = {
      name: profile.name,
      gender: profile.gender,
      avatar: profile.avatar,
      initial_scene: {
        concept: profile.initial_scene?.concept || '',
        opening_mode: profile.initial_scene?.opening_mode || 'character_first',
        revision: profile.initial_scene?.revision || 1,
      },
      visual_anchor: {
        role_tags: profile.visual_anchor?.role_tags || '',
        body_tags: profile.visual_anchor?.body_tags || '',
        appearance_tags: profile.visual_anchor?.appearance_tags || ''
      }
    }
    try {
      const res = await fetch(`${API}/characters/${encodeURIComponent(charId)}/profile`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        return { ok: false, error: data.detail || res.statusText || '保存角色资料失败' }
      }
      const savedProfile = applyProfile(data.profile || payload)
      window.dispatchEvent(new CustomEvent('character-profile-updated', {
        detail: { character: charId, profile: savedProfile }
      }))
      return { ok: true, profile: savedProfile }
    } catch (error) {
      return { ok: false, error: error?.message || '无法连接后端' }
    }
  }

  const createCharacter = async (name, fields = {}) => {
    const { name: displayName, ...rest } = fields
    const res = await fetch(`${API}/characters/create`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, display_name: displayName, ...rest })
    })
    if (res.ok) characters.value.push(name)
  }

  const deleteCharacter = async (name) => {
    const res = await fetch(`${API}/characters/${encodeURIComponent(name)}`, { method: 'DELETE' })
    if (res.ok) {
      characters.value = characters.value.filter(c => c !== name)
      if (activeCharId.value === name) await loadAll()
    }
    const err = res.ok ? {} : await res.json().catch(() => ({}))
    return { ok: res.ok, error: err.detail || res.statusText || '删除失败' }
  }

  const clearCharacterRecords = async (name) => {
    try {
      const res = await fetch(`${API}/characters/${encodeURIComponent(name)}/memory/reset`, { method: 'POST' })
      const data = await res.json().catch(() => ({}))
      return {
        ok: res.ok,
        error: data.detail || res.statusText || '清除记录失败'
      }
    } catch (error) {
      return {
        ok: false,
        error: error?.message || '无法连接后端'
      }
    }
  }

  return {
    characters,
    profile,
    activeCharId,
    loading,
    loadAll,
    loadProfile,
    switchCharacter,
    saveProfile,
    createCharacter,
    deleteCharacter,
    clearCharacterRecords
  }
}
