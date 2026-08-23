import { defineStore } from 'pinia'
import { API_BASE } from '@/api'

export interface DemoStep {
  step: string
  status: 'running' | 'success' | 'error'
  title: string
  detail?: string
  data?: Record<string, unknown>
}

export interface DemoOption {
  key: string
  label: string
  sub: string
  group: 'rag' | 'aiops'
}

/** 链路演示选项（与后端 /demo/rag、/demo/aiops 对应） */
export const DEMO_OPTIONS: DemoOption[] = [
  { key: 'rag_md', label: 'Markdown 文档', sub: '上传 → 清洗 → 入库 → 检索', group: 'rag' },
  { key: 'rag_table', label: '原生表格 PDF', sub: '表格结构化 → 向量检索', group: 'rag' },
  { key: 'rag_scan', label: '扫描件 PDF (OCR)', sub: 'OCR 识别 → 入库检索', group: 'rag' },
  { key: 'rag_image', label: '图片 (多模态)', sub: '视觉描述 → 入库检索', group: 'rag' },
  { key: 'aiops', label: 'AIOps 故障诊断', sub: '告警 → 指标 → 日志 → 诊断', group: 'aiops' }
]

const FILE_KEY_MAP: Record<string, string> = {
  rag_md: 'md',
  rag_table: 'real_table_pdf',
  rag_scan: 'scan_pdf',
  rag_image: 'image'
}

export const useDemoStore = defineStore('demo', {
  state: () => ({
    running: false,
    currentLabel: '',
    steps: [] as DemoStep[]
  }),
  actions: {
    start(label: string) {
      this.running = true
      this.currentLabel = label
      this.steps = []
    },

    /** 追加或更新一步 */
    upsertStep(evt: { step?: string; status?: string; title?: string; detail?: string; data?: Record<string, unknown> }) {
      const step = evt.step || 'unknown'
      const idx = this.steps.findIndex((s) => s.step === step)
      const payload: DemoStep = {
        step,
        status: (evt.status as DemoStep['status']) || 'running',
        title: evt.title || '',
        detail: evt.detail,
        data: evt.data
      }
      if (idx === -1) this.steps.push(payload)
      else this.steps[idx] = payload
    },

    finish() {
      this.running = false
    },

    /** 根据演示 key 生成请求地址 */
    resolveUrl(key: string): string {
      if (key.startsWith('rag_')) {
        const fileKey = FILE_KEY_MAP[key] || 'md'
        return `${API_BASE}/demo/rag?file_key=${fileKey}`
      }
      return `${API_BASE}/demo/aiops`
    }
  }
})
