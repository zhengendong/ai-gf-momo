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
      :context-progress="contextProgress"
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
        :image-generation-loaded="imageGenerationLoaded"
        :image-generation-error="imageGenerationError"
        :world-tracking-status="characterState?.world_tracking?.status"
        :latest-turn-revision="latestTurnRevision"
        @send="onSendMessage"
        @regenerate="onRegenerateImage"
        @regenerate-turn="onRegenerateTurn"
        @delete-turn="onDeleteTurn"
        @toggle-image-generation="onToggleImageGeneration"
      />
      <div class="right-side">
        <StatePanel
          v-if="characterState?.world_tracking?.effective"
          :character-state="characterState"
        />
        <SceneTransitionPanel
          :disabled="!isConnected || isLoading"
          :character-id="activeCharId"
          :story-started="characterState?.story_started"
          :world-tracking-status="characterState?.world_tracking?.status"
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
    <SettingsPanel
      :image-generation-enabled="imageGenerationEnabled"
      :image-generation-saving="imageGenerationSaving"
      :image-generation-loaded="imageGenerationLoaded"
      :image-generation-error="imageGenerationError"
      :world-tracking-enabled="worldTrackingEnabled"
      :world-tracking-saving="worldTrackingSaving"
      :world-tracking-loaded="worldTrackingLoaded"
      :world-tracking-error="worldTrackingError"
      :world-tracking-status="characterState?.world_tracking?.status"
      @toggle-image-generation="onToggleImageGeneration"
      @image-generation-loaded="onImageGenerationLoaded"
      @toggle-world-tracking="onToggleWorldTracking"
      @world-tracking-loaded="onWorldTrackingLoaded"
    />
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
  imageStatus, statusUpdate, characterState, contextUsage, contextProgress, turnStage,
  turnRevisionToken, latestTurnRevision,
  sendMessage, refreshMemory, syncCharacter, loadHistory,
} = useWebSocket()

const { profile, characters, activeCharId, loadAll, loadProfile, switchCharacter } = useCharacter()

onMounted(async () => {
  await loadAll()
  await loadHistory(activeCharId.value)
  syncCharacter(activeCharId.value)
  await loadImageGenerationSetting()
  window.addEventListener('character-records-cleared', onCharacterRecordsCleared)
})

onUnmounted(() => {
  window.removeEventListener('character-records-cleared', onCharacterRecordsCleared)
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
const imageGenerationEnabled = ref(false)
const imageGenerationSaving = ref(false)
const imageGenerationLoaded = ref(false)
const imageGenerationError = ref('')
const worldTrackingEnabled = ref(true)
const worldTrackingSaving = ref(false)
const worldTrackingLoaded = ref(false)
const worldTrackingError = ref('')

async function loadImageGenerationSetting() {
  imageGenerationLoaded.value = false
  imageGenerationError.value = ''
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), 10000)
  try {
    const response = await fetch('/api/settings', { signal: controller.signal })
    if (!response.ok) throw new Error('settings unavailable')
    const data = await response.json()
    if (typeof data.image_generation?.enabled !== 'boolean') {
      throw new Error('invalid image generation setting')
    }
    onImageGenerationLoaded(data.image_generation.enabled)
    if (typeof data.world_tracking?.enabled !== 'boolean') {
      throw new Error('invalid World tracking setting')
    }
    onWorldTrackingLoaded(data.world_tracking.enabled)
  } catch (error) {
    imageGenerationError.value = error?.name === 'AbortError'
      ? '读取自动生图设置超时；打开设置窗口可重新读取。'
      : '无法读取自动生图设置；打开设置窗口可重新读取。'
    statusUpdate.value = imageGenerationError.value
    worldTrackingError.value = '无法读取剧情状态追踪设置；打开设置窗口可重新读取。'
  } finally {
    window.clearTimeout(timeout)
  }
}

function onWorldTrackingLoaded(enabled) {
  if (typeof enabled !== 'boolean') return
  worldTrackingEnabled.value = enabled
  worldTrackingLoaded.value = true
  worldTrackingError.value = ''
}

async function onToggleWorldTracking(enabled) {
  if (worldTrackingSaving.value || !worldTrackingLoaded.value) return
  worldTrackingSaving.value = true
  try {
    const response = await fetch('/api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ world_tracking: { enabled: Boolean(enabled) } }),
    })
    const data = await response.json().catch(() => ({}))
    if (!response.ok || typeof data.world_tracking?.enabled !== 'boolean') {
      throw new Error(data.detail || '保存失败')
    }
    onWorldTrackingLoaded(data.world_tracking.enabled)
    statusUpdate.value = data.world_tracking.enabled
      ? '剧情状态追踪已开启；当前角色将在进入下一幕后恢复状态与自动生图。'
      : '剧情状态追踪已关闭；从下一回合起进入纯文本模式。'
    syncCharacter(activeCharId.value)
  } catch (error) {
    statusUpdate.value = `保存剧情状态追踪失败：${error.message || '请稍后重试'}`
  } finally {
    worldTrackingSaving.value = false
  }
}

function onImageGenerationLoaded(enabled) {
  if (typeof enabled !== 'boolean') return
  imageGenerationEnabled.value = enabled
  imageGenerationLoaded.value = true
  imageGenerationError.value = ''
}

async function onToggleImageGeneration(enabled) {
  if (imageGenerationSaving.value || !imageGenerationLoaded.value) return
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
    const worldStatus = characterState.value?.world_tracking?.status
    let enabledMessage = '自动生图已开启，将从下一回合生效。'
    if (worldStatus === 'paused') {
      enabledMessage = '自动生图已开启。请先开启剧情状态追踪，再进入下一幕。'
    } else if (worldStatus === 'awaiting_rebuild') {
      enabledMessage = '自动生图已开启，将在进入下一幕并重建剧情状态后生效。'
    }
    statusUpdate.value = data.image_generation.enabled
      ? enabledMessage
      : '自动生图已关闭，从下一回合起停止自动生成图片。'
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
  if (stage?.blocking === true) {
    isLoading.value = true
  } else if (stage?.phase === 'state_ready' && stage?.blocking === false) {
    isLoading.value = false
  }
})

watch(turnRevisionToken, () => {
  imageHistoryRefreshToken.value += 1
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
    pendingInitial: characterState.value?.story_started === false,
  })
  sendMessage({ type: 'text', character_id: characterId, content: text })
}

const onRegenerateTurn = () => {
  if (!isConnected.value || isLoading.value) return
  isLoading.value = true
  statusUpdate.value = '正在撤销最新回复并重新生成...'
  sendMessage({
    type: 'regenerate_latest_turn',
    character_id: activeCharId.value,
  })
}

const onDeleteTurn = () => {
  if (!isConnected.value || isLoading.value) return
  isLoading.value = true
  statusUpdate.value = '正在删除最新一轮并恢复剧情状态...'
  sendMessage({
    type: 'delete_latest_turn',
    character_id: activeCharId.value,
  })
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
