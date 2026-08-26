import { computed } from 'vue'
import { marked } from 'marked'
import hljs from 'highlight.js/lib/core'
import javascript from 'highlight.js/lib/languages/javascript'
import typescript from 'highlight.js/lib/languages/typescript'
import python from 'highlight.js/lib/languages/python'
import bash from 'highlight.js/lib/languages/bash'
import shell from 'highlight.js/lib/languages/shell'
import json from 'highlight.js/lib/languages/json'
import xml from 'highlight.js/lib/languages/xml'
import sql from 'highlight.js/lib/languages/sql'
import go from 'highlight.js/lib/languages/go'
import java from 'highlight.js/lib/languages/java'
import cpp from 'highlight.js/lib/languages/cpp'
import css from 'highlight.js/lib/languages/css'
import yaml from 'highlight.js/lib/languages/yaml'
import markdown from 'highlight.js/lib/languages/markdown'

// 只注册常用语言，避免引入全部语言导致 chunk 过大
hljs.registerLanguage('javascript', javascript)
hljs.registerLanguage('typescript', typescript)
hljs.registerLanguage('python', python)
hljs.registerLanguage('bash', bash)
hljs.registerLanguage('shell', shell)
hljs.registerLanguage('json', json)
hljs.registerLanguage('xml', xml)
hljs.registerLanguage('html', xml)
hljs.registerLanguage('sql', sql)
hljs.registerLanguage('go', go)
hljs.registerLanguage('java', java)
hljs.registerLanguage('cpp', cpp)
hljs.registerLanguage('css', css)
hljs.registerLanguage('yaml', yaml)
hljs.registerLanguage('markdown', markdown)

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
      try {
        hljs.highlightElement(block as HTMLElement)
      } catch {
        /* 未注册的语言忽略 */
      }
    })
  }

  return { html, highlight }
}

export function escapeHtml(text: string): string {
  const div = document.createElement('div')
  div.textContent = text
  return div.innerHTML
}
