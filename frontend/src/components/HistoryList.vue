<script setup lang="ts">
import { useChatStore } from '@/stores/chat'

defineProps<{ activeId: string }>()

const chat = useChatStore()

async function load(id: string) {
  if (chat.isStreaming) return
  await chat.loadHistory(id)
}

async function remove(id: string) {
  if (chat.isStreaming) return
  await chat.deleteHistory(id)
}
</script>

<template>
  <div class="chat-history-list">
    <div
      v-for="h in chat.histories"
      :key="h.id"
      class="history-item"
      :class="{ active: h.id === activeId }"
      @click="load(h.id)"
    >
      <div class="history-item-content">
        <span class="history-item-title">{{ h.title }}</span>
      </div>
      <button class="history-item-delete" :data-history-id="h.id" title="删除" @click.stop="remove(h.id)">
        <svg viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
          <path d="M18 6L6 18M6 6L18 18" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>
        </svg>
      </button>
    </div>
  </div>
</template>
