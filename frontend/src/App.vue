<template>
  <div class="app">
    <StatusBar
      :is-connected="isConnected"
      :image-status="imageStatus"
      :status-update="statusUpdate"
      :character-name="profile.name"
      :character-avatar="profile.avatar"
      :characters="characters"
      :active-char-id="activeCharId"
      :context-usage="contextUsage"
      @refresh-memory="onRefreshMemory"
      @switch-character="switchCharacter"
    />
    <div class="main-area">
      <CharacterDirectory />
      <ChatArea
        :messages="messages"
        :is-loading="isLoading"
        :is-connected="isConnected"
        :status-update="statusUpdate"
        :character-name="profile.name"
        :character-avatar="profile.avatar"
        :regenerating-image-url="regeneratingImageUrl"
        :regeneration-error="regenerationError"
        :image-generation-enabled="imageGenerationEnabled"
        :image-generation-saving="imageGenerationSaving"
        @send="onSendMessage"
        @regenerate="onRegenerateImage"
        @toggle-image-generation="onToggleImageGeneration"
      />
      <div class="right-side">
        <StatePanel :character-state="characterState" />
        <SceneTransitionPanel
          :disabled="!isConnected || isLoading"
          :character-id="activeCharId"
          :initialized="characterState?.initialized"
          @transition="onSceneTransition"
          @initialize="onInitialScene"
          @saved="onInitialSceneSaved"
        />
        <ImageGallery
          :character-name="profile.name"
          :active-char-id="activeCharId"
          :image-status="imageStatus"
          :refresh-token="imageHistoryRefreshToken"
        />
      </div>
    </div>
    <SettingsPanel />
  </div>
</template>

<script setup>
import { ref, watch, onMounted, onUnmounted } from 'vue'
import { useWebSocket } from './composables/useWebSocket'
import { useCharacter } from './composables/useCharacter.js'
import ChatArea from './components/ChatArea.vue'
import ImageGallery from './components/ImageGallery.vue'
import CharacterDirectory from './components/CharacterDirectory.vue'
import StatusBar from './components/StatusBar.vue'
import SettingsPanel from './components/SettingsPanel.vue'
import StatePanel from './components/StatePanel.vue'
import SceneTransitionPanel from './components/SceneTransitionPanel.vue'

const {
  isConnected, messages, lastMessage,
  imageStatus, statusUpdate, characterState, contextUsage, turnStage,
  sendMessage, refreshMemory, syncCharacter, loadHistory,
} = useWebSocket()

const { profile, characters, activeCharId, loadAll, loadProfile, switchCharacter } = useCharacter()

onMounted(async () => {
  await loadAll()
  await loadHistory(activeCharId.value)
  syncCharacter(activeCharId.value)
  await loadImageGenerationSetting()
  window.addEventListener('character-records-cleared', onCharacterRecordsCleared)
  window.addEventListener('image-generation-setting-changed', onImageGenerationSettingChanged)
})

onUnmounted(() => {
  window.removeEventListener('character-records-cleared', onCharacterRecordsCleared)
  window.removeEventListener('image-generation-setting-changed', onImageGenerationSettingChanged)
})

watch(() => profile.name, (name) => {
  if (name) document.title = `${name} ${profile.avatar}`
})

watch(isConnected, (connected) => {
  if (connected && activeCharId.value) syncCharacter(activeCharId.value)
  if (!connected && isLoading.value) isLoading.value = false
})

const isLoading = ref(false)
const regeneratingImageUrl = ref('')
const regenerationError = ref(null)
const imageHistoryRefreshToken = ref(0)
const imageGenerationEnabled = ref(true)
const imageGenerationSaving = ref(false)

async function loadImageGenerationSetting() {
  try {
    const response = await fetch('/api/settings')
    if (!response.ok) throw new Error('settings unavailable')
    const data = await response.json()
    imageGenerationEnabled.value = Boolean(data.image_generation?.enabled ?? true)
  } catch (error) {
    statusUpdate.value = '无法读取生图设置，暂按开启处理。'
  }
}

function onImageGenerationSettingChanged(event) {
  imageGenerationEnabled.value = Boolean(event.detail?.enabled ?? true)
}

async function onToggleImageGeneration(enabled) {
  if (imageGenerationSaving.value) return
  imageGenerationSaving.value = true
  try {
    const response = await fetch('/api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ image_generation: { enabled: Boolean(enabled) } }),
    })
    const data = await response.json().catch(() => ({}))
    if (!response.ok || typeof data.image_generation?.enabled !== 'boolean') {
      throw new Error(data.detail || '保存失败')
    }
    imageGenerationEnabled.value = data.image_generation.enabled
    window.dispatchEvent(new CustomEvent('image-generation-setting-changed', {
      detail: { enabled: data.image_generation.enabled },
    }))
    statusUpdate.value = data.image_generation.enabled
      ? '自动生图已开启，将从下一回合生效。'
      : '自动生图已关闭，将从下一回合进入仅对话模式。'
  } catch (error) {
    statusUpdate.value = `保存生图设置失败：${error.message || '请稍后重试'}`
  } finally {
    imageGenerationSaving.value = false
  }
}

watch(lastMessage, (msg) => {
  if (msg?.type === 'done') isLoading.value = false
})

watch(turnStage, (stage) => {
  if (stage?.phase === 'state_ready' && stage?.blocking === false) {
    isLoading.value = false
  }
})

watch(messages, () => {
  const last = messages.value[messages.value.length - 1]
  if (last && last.role === 'user') isLoading.value = true
}, { deep: true })

const onSendMessage = (text) => {
  if (!isConnected.value || isLoading.value) return
  const characterId = activeCharId.value
  isLoading.value = true
  statusUpdate.value = '正在连接模型并准备对话...'
  messages.value.push({
    id: Date.now(),
    role: 'user',
    content: text,
    timestamp: new Date(),
    pendingInitial: characterState.value?.initialized === false,
  })
  sendMessage({ type: 'text', character_id: characterId, content: text })
}

const onInitialScene = () => {
  if (!isConnected.value || isLoading.value) return
  isLoading.value = true
  statusUpdate.value = '正在准备故事开场...'
  sendMessage({
    type: 'initial_scene',
    character_id: activeCharId.value,
  })
}

const onInitialSceneSaved = async () => {
  if (activeCharId.value) await loadProfile(activeCharId.value)
}

const onRegenerateImage = async (imageUrl) => {
  if (!imageUrl || regeneratingImageUrl.value) return
  regenerationError.value = null
  regeneratingImageUrl.value = imageUrl
  try {
    const response = await fetch('/api/image/regenerate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ image_url: imageUrl, character: activeCharId.value }),
    })
    const result = await response.json().catch(() => ({}))
    if (!response.ok || !result.image_url) {
      throw new Error(result.detail || '重新生成失败')
    }
    for (const message of messages.value) {
      if ((message.imageUrl || message.image_url) === imageUrl) {
        message.imageUrl = result.image_url
        delete message.image_url
      }
    }
    imageHistoryRefreshToken.value += 1
    statusUpdate.value = '图片已重新生成 ✓'
  } catch (error) {
    const message = error.message || '请稍后重试'
    regenerationError.value = { imageUrl, message }
    statusUpdate.value = `重新生成失败：${message}`
  } finally {
    regeneratingImageUrl.value = ''
  }
}

async function onCharacterRecordsCleared(event) {
  if (event.detail?.character !== activeCharId.value) return
  isLoading.value = false
  imageHistoryRefreshToken.value += 1
  await loadHistory(activeCharId.value)
  syncCharacter(activeCharId.value)
}

const onSceneTransition = ({ mode, concept }) => {
  if (!isConnected.value || isLoading.value) return
  isLoading.value = true
  statusUpdate.value = '正在准备下一幕...'
  sendMessage({
    type: 'scene_transition',
    character_id: activeCharId.value,
    mode,
    concept,
  })
}

const onRefreshMemory = () => {
  refreshMemory(activeCharId.value)
}
</script>

<style>
* { margin: 0; padding: 0; box-sizing: border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; background: var(--bg-lighter); }
.app { height: 100vh; height: 100dvh; display: flex; flex-direction: column; max-width: 1320px; margin: 0 auto; }
.main-area { flex: 1; display: flex; overflow: hidden; min-height: 0; }
.right-side {
  width: 320px; display: flex; flex-direction: column;
  overflow: hidden; flex-shrink: 0;
}
</style>
