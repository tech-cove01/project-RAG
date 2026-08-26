<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useChatStore } from '@/stores/chat'
import { useSSE } from '@/composables/useSSE'
import ChatMessage from '@/components/ChatMessage.vue'
import { API_BASE } from '@/api'

const chat = useChatStore()
const { connect } = useSSE()

const loading = ref(false)
const loadingText = ref('分析中...')
const running = ref(false)

// 用于流式显示诊断过程的纯文本
const processText = ref('')
const done = ref(false)

async function triggerAIOps() {
  if (running.value) return

  // 新建对话
  chat.newChat()
  chat.isStreaming = true
  running.value = true
  loading.value = true
  loadingText.value = '分析中...'
  done.value = false
  processText.value = ''

  const parts: string[] = []

  await connect(`${API_BASE}/aiops`, (type, evt) => {
    loading.value = false
    if (type === 'error') {
      loadingText.value = String(evt.data || '智能运维分析失败')
      return
    }
    const t = evt.type as string
    const msg = evt.message as string

    if (t === 'plan') parts.push(`\n\n## 📋 执行计划\n${msg}\n\n`)
    else if (t === 'step_complete') parts.push(`\n✅ ${msg}\n`)
    else if (t === 'status') parts.push(`\n⏳ ${msg}\n`)
    else if (t === 'report') parts.push(`\n\n## 🎯 诊断报告\n\n${evt.report || ''}\n`)
    else if (t === 'content') parts.push(String(evt.data || ''))

    processText.value = parts.join('')
  }, { body: { session_id: chat.sessionId } })

  done.value = true
  // 写入最终消息到会话
  chat.addMessage({ type: 'assistant', content: processText.value, timestamp: new Date().toISOString() })
  chat.saveCurrentChat()
  chat.isStreaming = false
  running.value = false
  loading.value = false
}

// 从侧边栏点击进入时，自动开始诊断（无需再点一次"开始诊断"）
onMounted(() => {
  if (chat.autoStartAIOps) {
    chat.autoStartAIOps = false
    triggerAIOps()
  }
})
</script>

<template>
  <div class="chat-container">
    <div class="main-topbar">
      <div class="main-brand">
        <span class="brand-dot" style="background:#ff9800;box-shadow:0 0 0 4px rgba(255,152,0,.15)"></span>
        <span class="brand-text">智能运维诊断</span>
      </div>
      <div class="topbar-actions">
        <button class="ai-ops-top-btn" :disabled="running" @click="triggerAIOps">
          <svg viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
            <path d="M12 2L2 7L12 12L22 7L12 2Z" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
            <path d="M2 17L12 22L22 17" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
            <path d="M2 12L12 17L22 12" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
          <span>{{ running ? '诊断中...' : '开始诊断' }}</span>
        </button>
      </div>
    </div>

    <div class="chat-messages">
      <div v-if="loading" class="message assistant">
        <div class="message-avatar">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
            <path d="M12 2L15.09 8.26L22 9.27L17 14.14L18.18 21.02L12 17.77L5.82 21.02L7 14.14L2 9.27L8.91 8.26L12 2Z" fill="white"/>
          </svg>
        </div>
        <div class="message-content-wrapper">
          <div class="message-content loading-message-content">
            <span>{{ loadingText }}</span>
            <span class="loading-spinner-icon">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
                <path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm0 18c-4.41 0-8-3.59-8-8s3.59-8 8-8 8 3.59 8 8-3.59 8-8 8z" fill="currentColor" opacity="0.2"/>
                <path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10c1.54 0 3-.36 4.28-1l-1.5-2.6C13.64 19.62 12.84 20 12 20c-4.41 0-8-3.59-8-8s3.59-8 8-8c.84 0 1.64.38 2.18 1l1.5-2.6C13 2.36 12.54 2 12 2z" fill="currentColor"/>
              </svg>
            </span>
          </div>
        </div>
      </div>

      <template v-if="processText && !loading">
        <ChatMessage :msg="{ type: 'assistant', content: processText, timestamp: new Date().toISOString() }" />
      </template>

      <div v-if="!loading && !processText && chat.messages.length === 0" class="welcome-greeting" style="opacity:1;visibility:visible">
        <p>点击「开始诊断」，自动执行 告警 → 指标 → 日志 → 诊断 全流程</p>
      </div>
    </div>
  </div>
</template>
