<script setup lang="ts">
import { ref } from 'vue'
import { API_BASE, ALLOWED_EXTENSIONS, MAX_FILE_SIZE } from '@/api'
import { useChatStore } from '@/stores/chat'

const chat = useChatStore()
const fileInput = ref<HTMLInputElement | null>(null)

function openFilePicker() {
  fileInput.value?.click()
}

function validateFile(file: File): string | null {
  const name = file.name.toLowerCase()
  if (!ALLOWED_EXTENSIONS.some((ext) => name.endsWith(ext))) {
    return '不支持的文件格式，请上传 TXT/MD/PDF/图片文件'
  }
  if (file.size > MAX_FILE_SIZE) {
    return '文件大小不能超过10MB'
  }
  return null
}

function formatSize(bytes: number): string {
  if (bytes === 0) return '0 Bytes'
  const k = 1024
  const sizes = ['Bytes', 'KB', 'MB', 'GB']
  const i = Math.floor(Math.log(bytes) / Math.log(k))
  return (Math.round((bytes / Math.pow(k, i)) * 100) / 100) + ' ' + sizes[i]
}

function extHint(ext: string): string {
  const map: Record<string, string> = {
    pdf: '📄 PDF 已自动清洗并结构化入库',
    png: '🖼️ 图片已自动 OCR / 视觉描述入库',
    jpg: '🖼️ 图片已自动 OCR / 视觉描述入库',
    jpeg: '🖼️ 图片已自动 OCR / 视觉描述入库',
    bmp: '🖼️ 图片已自动 OCR / 视觉描述入库',
    gif: '🖼️ 图片已自动 OCR / 视觉描述入库',
    webp: '🖼️ 图片已自动 OCR / 视觉描述入库'
  }
  return map[ext] || ''
}

async function onFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return

  const err = validateFile(file)
  if (err) {
    alert(err)
    return
  }

  chat.isStreaming = true
  chat.addMessage({ type: 'user', content: `📎 上传文件：${file.name}`, timestamp: new Date().toISOString() })

  try {
    const formData = new FormData()
    formData.append('file', file)
    const res = await fetch(`${API_BASE}/upload`, { method: 'POST', body: formData })
    const data = await res.json()

    if ((data.code === 200 || data.message === 'success') && data.data) {
      const ext = file.name.split('.').pop()?.toLowerCase() || ''
      const note = extHint(ext) ? `\n\n${extHint(ext)}` : ''
      chat.addMessage({
        type: 'assistant',
        content: `✅ ${file.name} 已上传到知识库（${formatSize(file.size)}）${note}`,
        timestamp: new Date().toISOString()
      })
    } else {
      throw new Error(data.message || '上传失败')
    }
  } catch (e) {
    const msg = e instanceof Error ? e.message : '上传失败'
    chat.addMessage({ type: 'assistant', content: `❌ 上传失败：${msg}`, timestamp: new Date().toISOString() })
  } finally {
    chat.isStreaming = false
  }
}
</script>

<template>
  <div class="tools-btn-wrapper">
    <button class="tools-btn" title="上传文件到知识库" @click="openFilePicker">
      <svg class="tools-icon" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
        <path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
    </button>
    <input ref="fileInput" type="file" style="display:none" :accept="ALLOWED_EXTENSIONS.join(',')" @change="onFileChange" />
  </div>
</template>
