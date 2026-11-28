<template>
  <div class="status-bar">
    <div class="left">
      <span class="dot" :class="{ online: isConnected }"></span>
      <span class="char-name">{{ characterAvatar }} {{ characterName }}</span>
      <span class="sep">|</span>
      <span v-if="statusUpdate" class="hint">{{ statusUpdate }}</span>
      <span v-else-if="imageStatus === 'generating'" class="hint">📷 拍照中...</span>
      <span v-else class="hint">在线</span>
    </div>
    <div class="right">
      <div
        v-if="contextProgress"
        class="context-usage"
        :class="{ warning: isNearCompression }"
        :title="contextTitle"
      >
        <span class="context-label">对话 {{ completedTurns }}/{{ triggerTurns }} 轮 · 上下文 {{ contextSizeLabel }}</span>
        <span class="context-track" aria-hidden="true">
          <span class="context-fill" :style="{ width: `${contextBarPercent}%` }"></span>
        </span>
        <span class="context-remaining">{{ progressTail }}</span>
      </div>
      <select class="char-switch" :value="activeCharId" @change="onSwitch">
        <option v-for="c in characters" :key="c" :value="c">{{ c }}</option>
      </select>
      <button @click="$emit('refresh-memory')" class="btn" title="刷新记忆">🧠</button>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  isConnected: Boolean,
  imageStatus: String,
  statusUpdate: String,
  characterName: String,
  characterAvatar: String,
  characters: Array,
  activeCharId: String,
  contextUsage: Object,
  contextProgress: Object,
})
const emit = defineEmits(['refresh-memory', 'switch-character'])

const completedTurns = computed(() => Math.max(0, Number(props.contextProgress?.completed_turns) || 0))
const triggerTurns = computed(() => Math.max(1, Number(props.contextProgress?.trigger_turns) || 1))
const keepTurns = computed(() => Math.max(0, Number(props.contextProgress?.keep_turns) || 0))
const remainingTurns = computed(() => Math.max(0, triggerTurns.value - completedTurns.value))
const contextBarPercent = computed(() => Math.min(
  100,
  Math.max(0, completedTurns.value / triggerTurns.value * 100)
))
const isNearCompression = computed(() => contextBarPercent.value >= 80)
const contextSizeLabel = computed(() => {
  const tokens = Number(props.contextUsage?.used_tokens)
  if (!Number.isFinite(tokens) || tokens < 0) return '--'
  if (tokens < 1000) return `${Math.round(tokens)}`
  return `${(tokens / 1000).toFixed(tokens >= 100000 ? 0 : 1)}K`
})
const progressTail = computed(() => remainingTurns.value > 0
  ? `还剩 ${remainingTurns.value} 轮`
  : '等待压缩'
)
const contextTitle = computed(() => {
  const tokenDetail = props.contextUsage
    ? ` 本轮模型输入估算 ${Number(props.contextUsage.used_tokens || 0).toLocaleString()} tokens。`
    : ''
  return `当前有 ${completedTurns.value} 轮完整对话，距离自动压缩还有 ${remainingTurns.value} 轮；压缩后保留最近 ${keepTurns.value} 轮全文。${tokenDetail}`
})

const onSwitch = (e) => {
  emit('switch-character', e.target.value)
}
</script>

<style scoped>
.status-bar {
  display: flex; justify-content: space-between; align-items: center;
  padding: 8px 16px; background: #fff; border-bottom: 1px solid var(--border-light);
  box-shadow: 0 1px 4px rgba(0,0,0,0.03);
  font-size: 13px;
}
.left { display: flex; align-items: center; gap: 8px; color: #888; }
.right { display: flex; gap: 4px; align-items: center; }
.dot { width: 8px; height: 8px; border-radius: 50%; background: #ccc; }
.dot.online { background: #4ade80; }
.char-name { font-weight: 600; color: #4a4a4a; }
.sep { color: #ddd; }
.hint { color: var(--primary); }
.context-usage {
  display: grid; grid-template-columns: auto 64px auto; align-items: center; gap: 6px;
  margin-right: 6px; color: #6d6483; font-size: 11px; white-space: nowrap;
}
.context-track {
  width: 64px; height: 6px; overflow: hidden; border-radius: 999px;
  background: #ece8f7;
}
.context-fill {
  display: block; height: 100%; border-radius: inherit;
  background: linear-gradient(90deg, #8b7fd1, #b39ddb);
  transition: width .25s ease;
}
.context-usage.warning .context-label,
.context-usage.warning .context-remaining { color: #c26a35; }
.context-usage.warning .context-fill {
  background: linear-gradient(90deg, #e6a15f, #df765f);
}
.char-switch {
  font-size: 12px; padding: 2px 6px;
  border: 1px solid var(--border-light); border-radius: 6px;
  background: #fff; color: #4a4a4a; cursor: pointer;
}
.btn {
  background: none; border: 1px solid var(--border-light); border-radius: 6px;
  padding: 4px 8px; cursor: pointer; font-size: 14px;
}
.btn:hover { background: var(--bg-lighter); }
</style>
