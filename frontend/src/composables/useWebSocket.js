import { ref, onMounted, onUnmounted } from 'vue'

export function useWebSocket() {
  const isConnected = ref(false)
  const messages = ref([])
  const lastMessage = ref(null)
  const imageStatus = ref('idle')
  const currentImage = ref(null)
  const statusUpdate = ref(null)
  const characterState = ref(null)
  const contextUsage = ref(null)
  const contextProgress = ref(null)
  const turnStage = ref(null)
  const turnRevisionToken = ref(0)
  const latestTurnRevision = ref(null)

  let socket = null
  let reconnectTimer = null
  let heartbeatTimer = null
  let pendingImageId = null
  let syncedCharacter = ''

  const sessionId = `session_${Date.now()}_${Math.random().toString(36).substr(2, 9)}`

  const connect = () => {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    const url = `${protocol}//${window.location.host}/ws/${sessionId}`

    socket = new WebSocket(url)

    socket.onopen = () => {
      isConnected.value = true
      startHeartbeat()
    }

    socket.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data)

        if (data.type === 'scene_divider') {
          const divider = {
            id: `scene_${Date.now()}`,
            role: 'system',
            type: 'scene_divider',
            content: data.content || '新场景',
            timestamp: new Date(),
            completed: true
          }
          if (data.content === '故事开始') {
            const pendingIndex = messages.value.findIndex(m => m.pendingInitial)
            if (pendingIndex >= 0) {
              messages.value.splice(pendingIndex, 0, divider)
              delete messages.value[pendingIndex + 1].pendingInitial
            } else {
              messages.value.push(divider)
            }
          } else {
            messages.value.push(divider)
          }

        } else if (data.type === 'reply' && data.content) {
          let reply = {}
          try {
            reply = JSON.parse(data.content)
          } catch (e) {
            console.error('解析结构化回复失败:', e)
          }
          if (typeof reply.reply === 'string' && reply.reply) {
            const pendingUser = [...messages.value].reverse().find(
              msg => msg.role === 'user' && !msg.turn_id
            )
            if (pendingUser && reply.turn_id) pendingUser.turn_id = reply.turn_id
            messages.value.push({
              id: `reply_${Date.now()}`,
              role: 'assistant',
              type: 'reply',
              turn_id: reply.turn_id || '',
              content: reply.reply,
              timestamp: new Date(),
              completed: false
            })
            lastMessage.value = data
          }

        } else if (data.type === 'text' && data.content) {
          const lastMsg = messages.value[messages.value.length - 1]
          if (lastMsg && lastMsg.role === 'assistant' && lastMsg.type === 'text' && !lastMsg.completed) {
            lastMsg.content += data.content
          } else {
            messages.value.push({
              id: Date.now(),
              role: 'assistant',
              type: 'text',
              content: data.content,
              timestamp: new Date(),
              completed: false
            })
          }
          lastMessage.value = data

        } else if (data.type === 'image' && data.url) {
          const imageMessage = {
            id: pendingImageId || `image_${Date.now()}`,
            role: 'assistant',
            type: 'image',
            imageUrl: data.url,
            content: data.content || '',
            timestamp: new Date(),
            completed: true
          }
          const pending = messages.value.find(m => m.id === pendingImageId)
          if (pending) Object.assign(pending, imageMessage)
          else messages.value.push(imageMessage)
          pendingImageId = null
          currentImage.value = null
          imageStatus.value = 'done'

        } else if (data.type === 'image_status') {
          if (data.content === 'directing' || data.content === 'generating') {
            imageStatus.value = 'generating'
            const progressText = data.content === 'directing' ? '正在设计画面...' : '正在生成图片...'
            if (!pendingImageId) {
              pendingImageId = `image_pending_${Date.now()}`
              messages.value.push({
                id: pendingImageId,
                role: 'assistant',
                type: 'image_pending',
                content: progressText,
                timestamp: new Date(),
                completed: false
              })
            } else {
              const pending = messages.value.find(m => m.id === pendingImageId)
              if (pending) pending.content = progressText
            }
          } else if (data.content === 'error') {
            imageStatus.value = 'error'
            const pending = messages.value.find(m => m.id === pendingImageId)
            if (pending) {
              pending.type = 'image_error'
              pending.content = data.message || '图片生成失败'
              pending.completed = true
            }
            pendingImageId = null
          } else if (data.content === 'done') {
            if (imageStatus.value !== 'done') imageStatus.value = 'idle'
          }

        } else if (data.type === 'turn_stage') {
          try {
            turnStage.value = JSON.parse(data.content || '{}')
            if (turnStage.value?.label) statusUpdate.value = turnStage.value.label
          } catch (e) {
            console.error('解析回合阶段失败:', e)
          }

        } else if (data.type === 'status_update') {
          statusUpdate.value = data.content
          const content = String(data.content || '')
          if (typeof window !== 'undefined' && (content.includes('记忆') || content.includes('灵魂'))) {
            window.dispatchEvent(new CustomEvent('memory-status-update', { detail: data.content }))
          }

        } else if (data.type === 'memory_updated') {
          if (typeof window !== 'undefined') {
            window.dispatchEvent(new CustomEvent('memory-updated', {
              detail: {
                character: data.character || '',
                targets: String(data.content || '').split(',').filter(Boolean)
              }
            }))
          }

        } else if (data.type === 'memory_sync_progress') {
          try {
            const progress = JSON.parse(data.content || '{}')
            if (typeof window !== 'undefined') {
              window.dispatchEvent(new CustomEvent('memory-sync-progress', {
                detail: {
                  character: data.character || '',
                  ...progress
                }
              }))
            }
          } catch (e) {
            console.error('解析记忆补录进度失败:', e)
          }

        } else if (data.type === 'done') {
          const lastMsg = [...messages.value].reverse().find(
            msg => msg.role === 'assistant' && msg.type !== 'image_pending'
          )
          if (lastMsg) lastMsg.completed = true
          lastMessage.value = data

        } else if (data.type === 'state_update') {
          try {
            characterState.value = JSON.parse(data.content)
          } catch (e) {
            console.error('解析状态数据失败:', e)
          }
        } else if (data.type === 'context_usage') {
          try {
            const usage = JSON.parse(data.content)
            if (
              Number.isFinite(Number(usage.used_tokens))
            ) {
              contextUsage.value = usage
            }
          } catch (e) {
            console.error('解析上下文占用失败:', e)
          }
        } else if (data.type === 'context_progress') {
          try {
            const progress = JSON.parse(data.content)
            if (
              Number.isInteger(Number(progress.completed_turns)) &&
              Number.isInteger(Number(progress.trigger_turns)) &&
              Number(progress.trigger_turns) > 0
            ) {
              contextProgress.value = progress
            }
          } catch (e) {
            console.error('解析对话压缩进度失败:', e)
          }
        } else if (data.type === 'turn_retracted') {
          try {
            const payload = JSON.parse(data.content || '{}')
            const turnId = String(payload.turn_id || '')
            const ids = new Set((payload.message_ids || []).map(value => String(value)))
            const oldUser = [...messages.value].reverse().find(
              msg => msg.role === 'user' && String(msg.turn_id || '') === turnId
            )
            messages.value = messages.value.filter(msg => (
              !ids.has(String(msg.id || '')) && String(msg.turn_id || '') !== turnId
            ))
            if (payload.regenerating && oldUser) {
              messages.value.push({
                ...oldUser,
                id: `regenerating_user_${Date.now()}`,
                turn_id: '',
                completed: true,
              })
            }
            latestTurnRevision.value = null
            turnRevisionToken.value += 1
          } catch (e) {
            console.error('解析回合撤销结果失败:', e)
          }
        } else if (data.type === 'history_reload') {
          if (syncedCharacter) loadHistory(syncedCharacter)
          turnRevisionToken.value += 1
        } else if (data.type === 'turn_revision_state') {
          try {
            const revision = JSON.parse(data.content || 'null')
            latestTurnRevision.value = revision?.turn_id && revision?.user_message_id
              ? revision
              : null
          } catch (e) {
            latestTurnRevision.value = null
            console.error('解析最新回合修订状态失败:', e)
          }
        }
      } catch (error) {
        console.error('解析消息失败:', error)
      }
    }

    socket.onclose = (event) => {
      isConnected.value = false
      statusUpdate.value = event.code === 1000 ? '连接已关闭。' : '连接已断开，正在尝试重连...'
      stopHeartbeat()
      if (event.code !== 1000) scheduleReconnect()
    }

    socket.onerror = (error) => {
      console.error('WebSocket 错误:', error)
    }
  }

  const sendMessage = (message) => {
    if (socket && socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify(message))
    }
  }

  const refreshMemory = (characterId = '', target = 'all') => {
    sendMessage({ type: 'refresh_memory', character_id: characterId, target })
  }

  const syncCharacter = (characterId = '') => {
    syncedCharacter = characterId
    contextProgress.value = null
    contextUsage.value = null
    latestTurnRevision.value = null
    sendMessage({ type: 'sync_character', character_id: characterId })
  }

  const loadHistory = async (character, limit = 500) => {
    if (!character) return
    try {
      const r = await fetch(`/api/characters/${character}/chat-history?limit=${limit}`)
      if (!r.ok) return
      const data = await r.json()
      latestTurnRevision.value = data.latest_revision?.turn_id && data.latest_revision?.user_message_id
        ? data.latest_revision
        : null
      messages.value = (data.messages || []).map((msg, index) => ({
        id: msg.id || `${character}_${index}`,
        role: msg.role || 'assistant',
        type: msg.type || 'text',
        content: msg.content || '',
        turn_id: msg.turn_id || '',
        imageUrl: msg.imageUrl || msg.image_url || '',
        timestamp: msg.timestamp ? new Date(msg.timestamp) : new Date(),
        completed: msg.completed !== false
      }))
      pendingImageId = null
      imageStatus.value = 'idle'
      currentImage.value = null
    } catch (e) {
      console.error('加载聊天历史失败:', e)
    }
  }

  const startHeartbeat = () => {
    stopHeartbeat()
    heartbeatTimer = setInterval(() => {
      sendMessage({ type: 'ping' })
    }, 30000)
  }

  const stopHeartbeat = () => {
    if (heartbeatTimer) {
      clearInterval(heartbeatTimer)
      heartbeatTimer = null
    }
  }

  const scheduleReconnect = () => {
    if (reconnectTimer) return
    reconnectTimer = setTimeout(() => {
      reconnectTimer = null
      connect()
    }, 3000)
  }

  const disconnect = () => {
    if (socket) {
      socket.close(1000)
      socket = null
    }
    stopHeartbeat()
    if (reconnectTimer) clearInterval(reconnectTimer)
  }

  onMounted(() => connect())
  onUnmounted(() => disconnect())

  return {
    isConnected, messages, lastMessage,
    imageStatus, currentImage, statusUpdate, characterState, contextUsage, contextProgress, turnStage,
    turnRevisionToken, latestTurnRevision,
    sendMessage, refreshMemory, syncCharacter, loadHistory,
    disconnect, reconnect: connect
  }
}
