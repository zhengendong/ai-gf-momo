<template>
  <div class="chat-area">
    <div class="chat-header">
      <div class="header-identity">
        <span class="name">{{ characterAvatar }} {{ characterName }}</span>
        <span class="world-badge">{{ worldTrackingLabel }}</span>
      </div>
      <div class="header-actions">
        <button
          class="image-generation-btn"
          :class="{ enabled: imageGenerationLoaded && imageGenerationEnabled }"
          :disabled="imageGenerationSaving || !imageGenerationLoaded"
          :aria-pressed="imageGenerationLoaded ? imageGenerationEnabled : undefined"
          @click="emit('toggle-image-generation', !imageGenerationEnabled)"
          :title="imageGenerationButtonTitle"
        >
          {{ imageGenerationButtonText }}
        </button>
        <button class="image-visibility-btn" @click="imagesVisible = !imagesVisible">
          {{ imagesVisible ? '隐藏图片' : '显示图片' }}
        </button>
        <span class="status" :class="{ online: isConnected }">
          {{ isConnected ? '在线' : '离线' }}
        </span>
      </div>
    </div>
    <div class="messages" ref="msgList">
      <div v-if="messages.length === 0" class="welcome">
        <div class="welcome-icon">🌸</div>
        <p>你好呀～有什么想和{{ characterName }}说的吗？</p>
      </div>
      <div v-for="msg in messages" :key="msg.id" class="msg" :class="msg.role">
        <div v-if="msg.type === 'scene_divider'" class="scene-divider">
          <span>{{ msg.content || '新场景' }}</span>
        </div>
        <template v-else>
          <div
            v-if="msg.content && msg.id === latestRevisableUserMessageId"
            class="user-turn-shell"
          >
            <div class="turn-menu-wrap">
              <button
                class="turn-menu-trigger"
                type="button"
                title="回复操作"
                aria-label="回复操作"
                aria-haspopup="menu"
                :aria-expanded="openTurnMenu === msg.id"
                :disabled="isLoading || !isConnected"
                @click.stop="toggleTurnMenu(msg.id)"
              >⋯</button>
              <div
                v-if="openTurnMenu === msg.id"
                class="turn-menu"
                role="menu"
                @click.stop
              >
                <button type="button" role="menuitem" @click="regenerateTurn">重新生成回复</button>
                <button type="button" role="menuitem" class="danger" @click="requestDeleteTurn(msg.id)">删除本轮</button>
              </div>
            </div>
            <div class="bubble">{{ msg.content }}</div>
          </div>
          <div v-else-if="isImage(msg)" class="image-bubble">
            <template v-if="imagesVisible">
              <img :src="imageSrc(msg)" :alt="`${characterName}的照片`" />
            </template>
            <div v-else class="image-hidden">图片已隐藏</div>
            <button
              class="regenerate-btn"
              :disabled="regeneratingImageUrl === imageSrc(msg)"
              @click="emit('regenerate', imageSrc(msg))"
            >
              {{ regeneratingImageUrl === imageSrc(msg) ? '重新生成中…' : '重新生成' }}
            </button>
            <p v-if="regenerationError?.imageUrl === imageSrc(msg)" class="regenerate-error">
              {{ regenerationError.message }}
            </p>
            <p v-if="msg.content">{{ msg.content }}</p>
          </div>
          <div v-else-if="msg.type === 'image_pending'" class="image-pending">
            <div class="typing"><span></span><span></span><span></span></div>
            <p>{{ msg.content || '正在生成图片...' }}</p>
          </div>
          <div v-else-if="msg.type === 'image_error'" class="image-error">
            {{ msg.content || '图片生成失败' }}
          </div>
          <div class="bubble" v-else-if="msg.content">{{ msg.content }}</div>
          <div class="time">{{ formatTime(msg.timestamp) }}</div>
        </template>
      </div>
      <div v-if="isLoading" class="msg assistant">
        <div class="interaction-progress" role="status" aria-live="polite">
          <div class="typing"><span></span><span></span><span></span></div>
          <span class="interaction-progress-text">{{ loadingText }}</span>
        </div>
      </div>
    </div>
    <div class="input-area">
      <textarea
        v-model="inputText"
        @keydown.enter.prevent="onSend"
        :placeholder="placeholder"
        rows="1"
        ref="inputRef"
      ></textarea>
      <button @click="onSend" :disabled="!inputText.trim() || !isConnected || isLoading" class="send-btn">{{ characterAvatar || '💕' }}</button>
    </div>
  </div>

  <div v-if="confirmingDelete" class="turn-confirm-mask" @click.self="cancelDeleteTurn">
    <div class="turn-confirm-card" role="dialog" aria-modal="true" aria-labelledby="turn-delete-title">
      <h3 id="turn-delete-title">删除最新一轮对话？</h3>
      <p>这会删除本轮双方消息，并同步恢复到发送本轮消息之前的剧情状态与记忆。</p>
      <div class="turn-confirm-actions">
        <button type="button" class="danger" :disabled="isLoading" @click="confirmDeleteTurn">
          {{ isLoading ? '处理中…' : '删除本轮' }}
        </button>
        <button type="button" :disabled="isLoading" @click="cancelDeleteTurn">取消</button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, nextTick, onMounted, onUnmounted, watch } from 'vue'

const props = defineProps({
  messages: Array,
  isLoading: Boolean,
  isConnected: Boolean,
  statusUpdate: { type: String, default: '' },
  characterName: { type: String, default: '...' },
  characterAvatar: String,
  regeneratingImageUrl: { type: String, default: '' },
  regenerationError: { type: Object, default: null },
  imageGenerationEnabled: { type: Boolean, default: true },
  imageGenerationSaving: { type: Boolean, default: false },
  imageGenerationLoaded: { type: Boolean, default: false },
  imageGenerationError: { type: String, default: '' },
  worldTrackingStatus: { type: String, default: 'uninitialized' },
  latestTurnRevision: { type: Object, default: null },
})
const emit = defineEmits([
  'send', 'regenerate', 'toggle-image-generation', 'regenerate-turn', 'delete-turn',
])

const inputText = ref('')
const msgList = ref(null)
const inputRef = ref(null)
const imagesVisible = ref(true)
const openTurnMenu = ref('')
const confirmingDelete = ref('')
const latestRevisableUserMessageId = computed(() => {
  const messages = props.messages || []
  const persistedId = String(props.latestTurnRevision?.user_message_id || '')
  const turnId = String(props.latestTurnRevision?.turn_id || '')
  if (!persistedId || !turnId) return ''
  const persistedMessage = messages.find(message => (
    String(message?.id || '') === persistedId && message?.role === 'user'
  ))
  if (persistedMessage) return String(persistedMessage.id)
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (
      messages[index]?.role === 'user'
      && String(messages[index]?.turn_id || '') === turnId
    ) {
      return String(messages[index].id || '')
    }
  }
  return ''
})

const toggleTurnMenu = (messageId) => {
  if (props.isLoading || !props.isConnected) return
  openTurnMenu.value = openTurnMenu.value === messageId ? '' : messageId
}

const regenerateTurn = () => {
  openTurnMenu.value = ''
  emit('regenerate-turn')
}

const requestDeleteTurn = (messageId) => {
  openTurnMenu.value = ''
  confirmingDelete.value = messageId
}

const cancelDeleteTurn = () => {
  if (props.isLoading) return
  confirmingDelete.value = ''
}

const confirmDeleteTurn = () => {
  confirmingDelete.value = ''
  emit('delete-turn')
}

const closeTurnMenu = () => {
  openTurnMenu.value = ''
}

const onWindowKeydown = (event) => {
  if (event.key !== 'Escape' || props.isLoading) return
  openTurnMenu.value = ''
  confirmingDelete.value = ''
}

const placeholder = computed(() => {
  if (!props.isConnected) return '连接已断开，正在等待重连…'
  if (props.isLoading) return '可继续输入，本轮处理完成后即可发送…'
  return `跟${props.characterName}说点什么吧～`
})
const loadingText = computed(() => props.statusUpdate || '正在连接模型并准备回复...')
const worldTrackingLabel = computed(() => ({
  active: '剧情状态：运行中',
  paused: '剧情状态：已关闭',
  awaiting_rebuild: '剧情状态：待重建',
  uninitialized: '剧情状态：未构建',
}[props.worldTrackingStatus] || '剧情状态：读取中'))
const imageGenerationButtonText = computed(() => {
  if (props.imageGenerationSaving) return '自动生图：保存中…'
  if (props.imageGenerationError) return '自动生图：读取失败'
  if (!props.imageGenerationLoaded) return '自动生图：读取中…'
  if (!props.imageGenerationEnabled) return '自动生图：关'
  if (props.worldTrackingStatus === 'paused') return '自动生图：开（暂停）'
  if (props.worldTrackingStatus === 'awaiting_rebuild') return '自动生图：开（待重建）'
  return '自动生图：开'
})
const imageGenerationButtonTitle = computed(() => {
  if (props.imageGenerationError) return props.imageGenerationError
  if (!props.imageGenerationLoaded) return '正在读取服务端自动生图设置'
  if (props.worldTrackingStatus === 'paused') return '可切换自动生图开关。开启剧情状态追踪并进入下一幕后，开启的自动生图才会生效。'
  if (props.worldTrackingStatus === 'awaiting_rebuild') return '可切换自动生图开关。进入下一幕重建剧情状态后，开启的自动生图才会生效。'
  return props.imageGenerationEnabled
    ? '关闭后从下一回合停止自动生图；不影响 World 和已有图片的手动重新生成'
    : '开启后从下一回合恢复自动生图'
})

const onSend = () => {
  const text = inputText.value.trim()
  if (!text || !props.isConnected || props.isLoading) return
  emit('send', text)
  inputText.value = ''
}

const formatTime = (d) => {
  if (!d) return ''
  return new Date(d).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
}

const imageSrc = (msg) => msg.imageUrl || msg.image_url || msg.url || ''
const isImage = (msg) => msg?.type === 'image' && imageSrc(msg)

watch(() => [props.messages.length, props.isLoading, props.statusUpdate], async () => {
  await nextTick()
  if (msgList.value) msgList.value.scrollTop = msgList.value.scrollHeight
}, { deep: true })

watch(latestRevisableUserMessageId, () => {
  openTurnMenu.value = ''
  confirmingDelete.value = ''
})

onMounted(() => {
  document.addEventListener('click', closeTurnMenu)
  window.addEventListener('keydown', onWindowKeydown)
})

onUnmounted(() => {
  document.removeEventListener('click', closeTurnMenu)
  window.removeEventListener('keydown', onWindowKeydown)
})
</script>

<style scoped>
.chat-area {
  flex: 1; display: flex; flex-direction: column;
  background: var(--bg-lighter); border-right: 1px solid var(--border-light);
  min-width: 300px;
}
.chat-header {
  padding: 12px 16px; background: linear-gradient(135deg, var(--gradient-start), var(--gradient-end));
  color: #fff; display: flex; justify-content: space-between; align-items: center;
  box-shadow: 0 2px 8px rgba(99,102,241,0.2);
}
.name { font-size: 16px; font-weight: 600; }
.header-identity { display: flex; align-items: center; gap: 9px; min-width: 0; }
.world-badge {
  padding: 3px 7px; border: 1px solid rgba(255,255,255,.28); border-radius: 999px;
  background: rgba(255,255,255,.12); color: rgba(255,255,255,.9); font-size: 10px;
  white-space: nowrap;
}
.header-actions { display: flex; align-items: center; gap: 10px; }
.image-visibility-btn {
  border: 1px solid rgba(255,255,255,.42); border-radius: 6px;
  padding: 4px 8px; background: rgba(255,255,255,.14); color: #fff;
  font: inherit; font-size: 11px; cursor: pointer;
}
.image-visibility-btn:hover { background: rgba(255,255,255,.25); }
.image-generation-btn {
  border: 1px solid rgba(255,255,255,.42); border-radius: 6px;
  padding: 4px 8px; background: rgba(45,45,65,.20); color: #fff;
  font: inherit; font-size: 11px; cursor: pointer;
}
.image-generation-btn.enabled { background: rgba(34,197,94,.26); }
.image-generation-btn:hover:not(:disabled) { background: rgba(255,255,255,.25); }
.image-generation-btn:disabled { cursor: not-allowed; opacity: .65; }
.status { font-size: 12px; opacity: 0.8; }
.status.online { color: #4ade80; }
.messages { flex: 1; overflow-y: auto; padding: 16px; }
.welcome { text-align: center; padding: 40px 20px; color: #888; }
.welcome-icon { font-size: 48px; margin-bottom: 12px; }
.msg { margin-bottom: 12px; display: flex; flex-direction: column; }
.msg.user { align-items: flex-end; }
.msg.assistant { align-items: flex-start; }
.msg.system { align-items: stretch; }
.user-turn-shell { position: relative; max-width: 75%; }
.user-turn-shell .bubble { max-width: 100%; }
.turn-menu-wrap {
  position: absolute; right: calc(100% + 5px); bottom: 2px;
  z-index: 20; flex-shrink: 0;
}
.turn-menu-trigger {
  width: 28px; height: 28px; border: 0; border-radius: 7px;
  background: transparent; color: #aaa3b6; cursor: pointer;
  font-size: 20px; line-height: 1; opacity: .58;
  transition: opacity var(--transition-fast), background var(--transition-fast), color var(--transition-fast);
}
.user-turn-shell:hover .turn-menu-trigger,
.turn-menu-trigger:focus-visible,
.turn-menu-trigger[aria-expanded='true'] { opacity: 1; }
.turn-menu-trigger:hover:not(:disabled),
.turn-menu-trigger[aria-expanded='true'] { background: #ebe7f2; color: #665c7c; }
.turn-menu-trigger:disabled { cursor: not-allowed; opacity: .35; }
.turn-menu {
  position: absolute; right: 0; bottom: 34px; z-index: 30;
  min-width: 124px; padding: 6px; border: 1px solid var(--border-light);
  border-radius: 8px; background: #fff; box-shadow: 0 10px 28px rgba(0,0,0,.14);
}
.turn-menu button {
  width: 100%; padding: 8px 10px; border: 0; border-radius: 6px;
  background: transparent; color: var(--text-dark); cursor: pointer;
  font: inherit; font-size: 12px; text-align: left; white-space: nowrap;
}
.turn-menu button:hover { background: var(--bg-lighter); }
.turn-menu button.danger { color: #b91c1c; }
.turn-confirm-mask {
  position: fixed; inset: 0; z-index: 100; display: flex;
  align-items: center; justify-content: center; padding: 20px;
  background: rgba(0,0,0,.42);
}
.turn-confirm-card {
  width: min(360px, 100%); padding: 20px; border-radius: 10px;
  background: #fff; box-shadow: 0 12px 36px rgba(0,0,0,.16);
}
.turn-confirm-card h3 { margin: 0 0 10px; color: #991b1b; font-size: 17px; }
.turn-confirm-card p { margin: 0 0 14px; color: var(--text-dark); font-size: 13px; line-height: 1.6; }
.turn-confirm-actions { display: flex; gap: 8px; }
.turn-confirm-actions button {
  padding: 7px 10px; border: 1px solid var(--border-light); border-radius: 6px;
  background: var(--bg-lighter); color: var(--text-dark); cursor: pointer; font: inherit; font-size: 12px;
}
.turn-confirm-actions button.danger { border-color: #dc2626; background: #dc2626; color: #fff; }
.turn-confirm-actions button:disabled { cursor: not-allowed; opacity: .58; }
.scene-divider {
  width: 100%; display: flex; align-items: center; gap: 10px;
  color: #9a93ad; font-size: 11px; letter-spacing: .5px;
  padding: 7px 0;
}
.scene-divider::before, .scene-divider::after {
  content: ''; height: 1px; flex: 1; background: #ded9eb;
}
.scene-divider span { white-space: nowrap; }
.bubble {
  max-width: 75%; padding: 10px 14px; border-radius: 18px;
  font-size: 14px; line-height: 1.5; word-break: break-word;
  white-space: pre-wrap;
}
.msg.user .bubble { background: linear-gradient(135deg, var(--gradient-start), var(--gradient-end)); color: #fff; border-bottom-right-radius: 4px; }
.msg.assistant .bubble { background: #fff; color: #4a4a4a; border-bottom-left-radius: 4px; box-shadow: 0 2px 8px rgba(0,0,0,0.06); }
.image-bubble {
  max-width: min(75%, 360px); padding: 8px; border-radius: 18px;
  border-bottom-left-radius: 4px; background: #fff;
  box-shadow: 0 2px 8px rgba(0,0,0,0.06);
}
.image-bubble img {
  display: block; width: 100%; max-height: 520px;
  object-fit: contain; border-radius: 12px;
}
.image-hidden {
  min-width: 150px; padding: 28px 18px; border-radius: 12px;
  background: #f4f2fa; color: #867e98; font-size: 12px; text-align: center;
}
.regenerate-btn {
  margin-top: 8px; padding: 5px 8px; border: 1px solid #ded6f2;
  border-radius: 6px; background: #f7f4ff; color: #665589;
  font: inherit; font-size: 11px; cursor: pointer;
}
.regenerate-btn:hover:not(:disabled) { background: #eee9ff; }
.regenerate-btn:disabled { opacity: .58; cursor: wait; }
.regenerate-error { margin-top: 6px; color: #b45309 !important; }
.image-bubble p {
  margin-top: 6px; font-size: 12px; color: var(--text-light);
  white-space: pre-wrap;
}
.image-pending, .image-error {
  max-width: 75%; padding: 10px 14px; border-radius: 18px;
  border-bottom-left-radius: 4px; background: #fff;
  box-shadow: 0 2px 8px rgba(0,0,0,0.06);
}
.image-pending p { margin-top: 6px; font-size: 12px; color: #777; }
.image-error { color: #b91c1c; }
.time { font-size: 10px; color: #aaa; margin-top: 4px; padding: 0 4px; }
.typing { display: flex; gap: 4px; padding: 12px 16px; background: #fff; border-radius: 18px; }
.typing span { width: 7px; height: 7px; background: var(--primary); border-radius: 50%; animation: bounce 1.4s infinite ease-in-out both; }
.typing span:nth-child(1) { animation-delay: -0.32s; }
.typing span:nth-child(2) { animation-delay: -0.16s; }
@keyframes bounce {
  0%,80%,100% { transform: scale(0.6); opacity: 0.5; }
  40% { transform: scale(1); opacity: 1; }
}
.interaction-progress {
  display: flex; align-items: center; gap: 8px; max-width: 78%;
  padding: 2px 10px 2px 0; border-radius: 18px;
  background: rgba(255,255,255,.72); color: #8b8497;
  box-shadow: 0 2px 8px rgba(0,0,0,.035);
}
.interaction-progress .typing { box-shadow: none; background: transparent; padding-right: 4px; }
.interaction-progress-text { font-size: 12px; line-height: 1.4; white-space: nowrap; }
.input-area {
  display: flex; gap: 8px; padding: 12px; background: #fff;
  border-top: 1px solid var(--border-light); align-items: flex-end;
}
.input-area textarea {
  flex: 1; border: none; background: var(--bg-lighter); border-radius: 20px;
  padding: 10px 16px; resize: none; font-size: 14px; outline: none;
  font-family: inherit; max-height: 100px;
  transition: box-shadow var(--transition-fast);
}
.input-area textarea:focus {
  box-shadow: 0 0 0 3px rgba(99,102,241,0.1);
}
.send-btn {
  width: 40px; height: 40px; border-radius: 50%; border: none;
  background: linear-gradient(135deg, var(--gradient-start), var(--gradient-end)); color: #fff;
  cursor: pointer; font-size: 18px; flex-shrink: 0;
}
.send-btn:disabled { opacity: 0.5; cursor: not-allowed; }
</style>
