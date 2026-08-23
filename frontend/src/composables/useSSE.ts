import { onUnmounted, ref } from 'vue'

/**
 * SSE 流式请求封装
 *
 * 把原本散落在 app.js 中的 ~1000 行 fetch + 手写解析逻辑收敛为可复用 hook。
 * 支持任意后端事件类型分发，消费方通过 onEvent 订阅。
 */
export function useSSE() {
  const isStreaming = ref(false)
  const content = ref('')
  const error = ref('')
  let controller: AbortController | null = null

  /**
   * 建立 SSE 连接
   * @param url 请求地址（含 /api 前缀）
   * @param onEvent 事件回调，接收 type 与解析后的 JSON
   */
  async function connect(
    url: string,
    onEvent: (type: string, data: Record<string, unknown>) => void,
    init?: { method?: string; body?: unknown }
  ): Promise<void> {
    controller = new AbortController()
    isStreaming.value = true
    error.value = ''
    content.value = ''
    let buffer = ''

    try {
      const res = await fetch(url, {
        method: init?.method ?? 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: init?.body !== undefined ? JSON.stringify(init.body) : undefined,
        signal: controller.signal
      })

      if (!res.ok || !res.body) {
        throw new Error(`HTTP ${res.status}`)
      }

      const reader = res.body.getReader()
      const decoder = new TextDecoder('utf-8')

      while (true) {
        const { done, value } = await reader.read()
        if (done) break

        buffer += decoder.decode(value, { stream: true })

        // 按 SSE 事件块拆分（空行分隔）
        const blocks = buffer.split('\n\n')
        buffer = blocks.pop() ?? ''

        for (const block of blocks) {
          const dataLine = block.split('\n').find((l) => l.startsWith('data:'))
          if (!dataLine) continue
          const raw = dataLine.slice(5).trim()
          if (!raw || raw === '[DONE]') continue

          try {
            const msg = JSON.parse(raw)
            const type = typeof msg?.type === 'string' ? msg.type : 'content'
            content.value += (msg.data as string) ?? ''
            onEvent(type, msg)
          } catch {
            content.value += raw
            onEvent('content', { data: raw } as unknown as Record<string, unknown>)
          }
        }
      }
    } catch (e) {
      if (controller?.signal.aborted) return
      error.value = e instanceof Error ? e.message : String(e)
      onEvent('error', { data: error.value })
    } finally {
      isStreaming.value = false
      controller = null
    }
  }

  /** 中断当前流 */
  function abort() {
    controller?.abort()
    isStreaming.value = false
  }

  onUnmounted(abort)

  return { isStreaming, content, error, connect, abort }
}
