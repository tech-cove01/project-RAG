import { defineStore } from 'pinia'
import { API_BASE } from '@/api'

export interface ChatMessage {
  type: 'user' | 'assistant' | 'system'
  content: string
  timestamp: string
  streaming?: boolean
}

export interface ChatHistory {
  id: string
  title: string
  messages: ChatMessage[]
  createdAt: string
  updatedAt: string
}

const HISTORY_KEY = 'chatHistories'
const MAX_HISTORY = 50

function genSessionId(): string {
  return 'session_' + Math.random().toString(36).substr(2, 9) + '_' + Date.now()
}

function loadHistories(): ChatHistory[] {
  try {
    const stored = localStorage.getItem(HISTORY_KEY)
    return stored ? JSON.parse(stored) : []
  } catch {
    return []
  }
}

export const useChatStore = defineStore('chat', {
  state: () => ({
    mode: 'quick' as 'quick' | 'thinking',
    sessionId: genSessionId(),
    messages: [] as ChatMessage[],
    histories: loadHistories(),
    input: '',
    isStreaming: false,
    isCurrentFromHistory: false,
    isDemoRunning: false,
    // 标记：进入 AIOps 页面后自动开始诊断
    autoStartAIOps: false
  }),
  actions: {
    /** 当前对话是否为空 */
    hasMessages(): boolean {
      return this.messages.length > 0
    },

    addMessage(msg: ChatMessage) {
      this.messages.push(msg)
    },

    updateLastMessage(content: string) {
      const last = this.messages[this.messages.length - 1]
      if (last) last.content = content
    },

    removeLast() {
      this.messages.pop()
    },

    /** 新建对话 */
    newChat() {
      // 若当前有内容，先保存
      if (this.messages.length > 0) {
        if (this.isCurrentFromHistory) this.updateCurrentHistory()
        else this.saveCurrentChat()
      }
      this.isStreaming = false
      this.messages = []
      this.isCurrentFromHistory = false
      this.sessionId = genSessionId()
      this.mode = 'quick'
      this.input = ''
    },

    /** 保存当前对话为新历史 */
    saveCurrentChat() {
      if (this.messages.length === 0) return
      if (this.histories.findIndex((h) => h.id === this.sessionId) !== -1) {
        this.updateCurrentHistory()
        return
      }
      const first = this.messages.find((m) => m.type === 'user')
      const title = first
        ? first.content.substring(0, 30) + (first.content.length > 30 ? '...' : '')
        : '新对话'
      this.histories.unshift({
        id: this.sessionId,
        title,
        messages: [...this.messages],
        createdAt: new Date().toISOString(),
        updatedAt: new Date().toISOString()
      })
      if (this.histories.length > MAX_HISTORY) {
        this.histories = this.histories.slice(0, MAX_HISTORY)
      }
      this.persist()
    },

    /** 更新当前对话历史 */
    updateCurrentHistory() {
      const idx = this.histories.findIndex((h) => h.id === this.sessionId)
      if (idx === -1) {
        this.saveCurrentChat()
        return
      }
      const h = this.histories[idx]
      h.messages = [...this.messages]
      h.updatedAt = new Date().toISOString()
      const first = this.messages.find((m) => m.type === 'user')
      if (first) {
        const newTitle = first.content.substring(0, 30) + (first.content.length > 30 ? '...' : '')
        if (h.title !== newTitle) h.title = newTitle
      }
      this.persist()
    },

    /** 加载指定历史对话 */
    async loadHistory(id: string) {
      // 先保存当前对话
      if (this.messages.length > 0 && this.sessionId !== id) {
        if (this.isCurrentFromHistory) this.updateCurrentHistory()
        else this.saveCurrentChat()
      }
      this.sessionId = id
      this.isCurrentFromHistory = true
      this.messages = []

      try {
        const res = await fetch(`${API_BASE}/chat/session/${id}`)
        if (res.ok) {
          const data = await res.json()
          const backendHistory = data.history || []
          if (backendHistory.length > 0) {
            backendHistory.forEach((msg: { role: string; content: string }) => {
              const type = msg.role === 'user' ? 'user' : 'assistant'
              this.messages.push({ type, content: msg.content, timestamp: new Date().toISOString() })
            })
            return
          }
        }
      } catch {
        /* 后端失败回退 localStorage */
      }
      const local = this.histories.find((h) => h.id === id)
      if (local) this.messages = [...local.messages]
    },

    /** 删除历史对话 */
    async deleteHistory(id: string) {
      try {
        await fetch(`${API_BASE}/chat/clear`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ session_id: id })
        })
      } catch {
        /* 忽略后端错误，仍从本地删除 */
      }
      this.histories = this.histories.filter((h) => h.id !== id)
      this.persist()
      if (this.sessionId === id) {
        this.messages = []
        this.sessionId = genSessionId()
      }
    },

    persist() {
      try {
        localStorage.setItem(HISTORY_KEY, JSON.stringify(this.histories))
      } catch {
        /* 忽略存储错误 */
      }
    }
  }
})
