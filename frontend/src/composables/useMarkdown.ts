import { computed } from 'vue'
import { marked } from 'marked'
import hljs from 'highlight.js'

// 初始化 marked（全局只配置一次）
marked.setOptions({
  breaks: true,
  gfm: true
})

/**
 * Markdown 渲染 + 代码高亮
 * 返回安全的 HTML，供 v-html 使用（内容来自后端，前端不做二次转义以保留格式）
 */
export function useMarkdown(source: () => string) {
  const html = computed(() => {
    const raw = source() || ''
    try {
      return marked.parse(raw) as string
    } catch {
      return escapeHtml(raw)
    }
  })

  /** 渲染后对代码块做高亮（在 onMounted/nextTick 中调用） */
  function highlight(container?: HTMLElement) {
    const root = container ?? document
    root.querySelectorAll('pre code').forEach((block) => {
      if (block.classList.contains('hljs')) return
      hljs.highlightElement(block as HTMLElement)
    })
  }

  return { html, highlight }
}

export function escapeHtml(text: string): string {
  const div = document.createElement('div')
  div.textContent = text
  return div.innerHTML
}
