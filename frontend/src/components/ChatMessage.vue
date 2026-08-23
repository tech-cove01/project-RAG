<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { ChatMessage as Msg } from '@/stores/chat'
import { useMarkdown } from '@/composables/useMarkdown'

const props = defineProps<{ msg: Msg }>()

const isAssistant = computed(() => props.msg.type === 'assistant')
const isStreaming = computed(() => !!props.msg.streaming)

const content = computed(() => props.msg.content)
const { html, highlight } = useMarkdown(() => content.value)

const contentRef = ref<HTMLElement | null>(null)

// 流式更新或内容变化后，重新高亮代码
watch(
  content,
  () => {
    if (contentRef.value && !isStreaming.value) {
      highlight(contentRef.value)
    }
  },
  { flush: 'post' }
)
</script>

<template>
  <div class="message" :class="[msg.type, { streaming: isStreaming }]">
    <div v-if="isAssistant" class="message-avatar">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
        <path d="M12 2L15.09 8.26L22 9.27L17 14.14L18.18 21.02L12 17.77L5.82 21.02L7 14.14L2 9.27L8.91 8.26L12 2Z" fill="white"/>
      </svg>
    </div>

    <div class="message-content-wrapper">
      <!-- 用户消息：纯文本 -->
      <div v-if="!isAssistant" class="message-content">{{ msg.content }}</div>
      <!-- 助手消息：Markdown 渲染 -->
      <div v-else ref="contentRef" class="message-content" v-html="html"></div>
    </div>
  </div>
</template>
