<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { useChatStore } from '@/stores/chat'
import ChatMessage from '@/components/ChatMessage.vue'
import UploadButton from '@/components/UploadButton.vue'
import { API_BASE, THINKING_SUPPORTED } from '@/api'

const chat = useChatStore()

const chatMessagesEl = ref<HTMLElement | null>(null)
const modeOpen = ref(false)

const centered = computed(() => chat.messages.length === 0)

function scrollToBottom() {
  nextTick(() => {
    if (chatMessagesEl.value) {
      chatMessagesEl.value.scrollTop = chatMessagesEl.value.scrollHeight
    }
  })
}

async function send() {
  const q = chat.input.trim()
  if (!q || chat.isStreaming) return
  chat.input = ''
  chat.addMessage({ type: 'user', content: q, timestamp: new Date().toISOString() })
  chat.isStreaming = true
  chat.saveCurrentChat()

  try {
    // 快速 / 思考 模式均走非流式接口（思考暂未接真实思考模型，后续可区分）
    const isThinking = chat.mode === 'thinking'
    const res = await fetch(`${API_BASE}/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ Id: chat.sessionId, Question: q, Thinking: isThinking })
    })
    const data = await res.json()
    if (data.code === 200 || data.message === 'success') {
      const answer = data.data?.answer || data.data?.errorMessage || '（无回复内容）'
      chat.addMessage({ type: 'assistant', content: answer, timestamp: new Date().toISOString() })
    } else {
      throw new Error(data.message || '请求失败')
    }
  } catch (e) {
    const msg = e instanceof Error ? e.message : '发送失败'
    chat.addMessage({ type: 'assistant', content: `抱歉，发送消息时出现错误：${msg}`, timestamp: new Date().toISOString() })
  } finally {
    chat.isStreaming = false
    scrollToBottom()
  }
}

function switchMode(mode: 'quick' | 'thinking') {
  if (chat.isStreaming) return
  chat.mode = mode
  modeOpen.value = false
}
</script>

<template>
  <div class="chat-container" :class="{ centered }">
    <div class="main-topbar">
      <div class="main-brand">
        <span class="brand-dot"></span>
        <span class="brand-text">智能助手工作台</span>
      </div>
    </div>

    <div ref="chatMessagesEl" class="chat-messages">
      <div v-if="centered" class="welcome-greeting">
        <p>你好！我是企业智能助手，可以问答知识库、诊断运维问题</p>
      </div>
      <ChatMessage v-for="(msg, i) in chat.messages" :key="i" :msg="msg" />
    </div>

    <div class="chat-input-container">
      <div class="input-group-wrapper">
        <div class="input-wrapper">
          <input
            v-model="chat.input"
            type="text"
            placeholder="问问企业智能助手"
            maxlength="1000"
            class="message-input"
            @keydown.enter.prevent="send"
          />
          <div class="input-bottom-bar">
            <UploadButton />
            <div class="right-actions">
              <div class="mode-selector-wrapper" :class="{ active: modeOpen }">
                <button class="mode-selector-btn" @click="modeOpen = !modeOpen">
                  <span>{{ chat.mode === 'quick' ? '快速' : '思考' }}</span>
                  <svg class="dropdown-arrow" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
                    <path d="M6 9L12 15L18 9" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
                  </svg>
                </button>
                <div class="mode-dropdown" @click.stop>
                  <div class="dropdown-header">选择对话方式</div>
                  <div class="dropdown-item" :class="{ active: chat.mode === 'quick' }" @click="switchMode('quick')">
                    <div class="dropdown-item-main"><span>快速</span></div>
                    <div class="dropdown-item-sub">快速回答，响应更快</div>
                  </div>
                  <div v-if="THINKING_SUPPORTED" class="dropdown-item" :class="{ active: chat.mode === 'thinking' }" @click="switchMode('thinking')">
                    <div class="dropdown-item-main"><span>思考</span></div>
                    <div class="dropdown-item-sub">深度思考，答案更深入</div>
                  </div>
                </div>
              </div>
              <button class="send-btn-circle" title="发送" :disabled="chat.isStreaming" @click="send">
                <svg viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
                  <path d="M22 2L11 13M22 2L15 22L11 13M22 2L2 9L11 13" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
                </svg>
              </button>
            </div>
          </div>
        </div>
      </div>
      <div class="upload-format-hint">
        <span class="hint-label">支持格式</span>
        <span class="hint-tag">TXT</span>
        <span class="hint-tag">MD</span>
        <span class="hint-tag">PDF</span>
        <span class="hint-tag">PNG</span>
        <span class="hint-tag">JPG</span>
        <span class="hint-tag">JPEG</span>
        <span class="hint-tag">BMP</span>
        <span class="hint-tag">GIF</span>
        <span class="hint-tag">WEBP</span>
        <span class="hint-note">PDF 自动清洗结构化，图片自动 OCR / 视觉描述</span>
      </div>
    </div>
  </div>
</template>
