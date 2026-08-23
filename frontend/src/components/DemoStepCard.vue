<script setup lang="ts">
import { computed } from 'vue'
import { useMarkdown } from '@/composables/useMarkdown'
import { escapeHtml } from '@/composables/useMarkdown'
import type { DemoStep } from '@/stores/demo'

const props = defineProps<{ step: DemoStep }>()

// 是否有可展开的附加数据
const hasExtra = computed(() => {
  const d = props.step.data
  if (!d) return false
  return !!(d.results || d.report || d.sample || d.active_alerts || d.output || d.chunk_types || d.registered)
})

const extraHtml = computed(() => buildExtraHtml(props.step.data))

const reportMd = computed(() => {
  const r = props.step.data?.report as string
  return r || ''
})
const { html: reportHtml } = useMarkdown(() => reportMd.value)

function scoreOf(v: unknown): string {
  return typeof v === 'number' ? v.toFixed(4) : String(v ?? '')
}

function contentOf(v: unknown): string {
  return String((v as string) || '')
}

function buildExtraHtml(data?: Record<string, unknown>): string {
  if (!data) return ''
  let h = ''

  const results = data.results as Array<Record<string, unknown>> | undefined
  if (results && results.length) {
    h += '<div class="demo-extra-block"><div class="demo-extra-title">检索命中片段</div>'
    results.forEach((r, i) => {
      h += `<div class="demo-extra-item"><div class="demo-extra-item-head"><span>Top-${i + 1}</span><span class="demo-score">相似度 ${scoreOf(r.score)}</span></div><div class="demo-extra-content">${escapeHtml(contentOf(r.content).slice(0, 120))}</div></div>`
    })
    h += '</div>'
  }

  if (data.sample) {
    h += `<div class="demo-extra-block"><div class="demo-extra-title">清洗后内容采样</div><div class="demo-extra-content">${escapeHtml(String(data.sample))}</div></div>`
  }

  if (data.chunk_types && Object.keys(data.chunk_types as object).length) {
    h += `<div class="demo-extra-block"><div class="demo-extra-title">分块类型</div><div class="demo-extra-content">${escapeHtml(JSON.stringify(data.chunk_types))}</div></div>`
  }

  if (data.registered) {
    const arr = data.registered as unknown[]
    h += `<div class="demo-extra-block"><div class="demo-extra-title">已注册工具</div><div class="demo-extra-content">${escapeHtml(arr.join('、'))}</div></div>`
  }

  if (data.output) {
    h += `<div class="demo-extra-block"><div class="demo-extra-title">工具返回</div><div class="demo-extra-content">${escapeHtml(contentOf(data.output).slice(0, 300))}</div></div>`
  }

  return h
}
</script>

<template>
  <div class="demo-step" :class="step.status">
    <div class="demo-step-icon">
      <svg v-if="step.status === 'running'" viewBox="0 0 24 24" fill="none">
        <path d="M12 6V12L16 14" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>
        <circle cx="12" cy="12" r="9" stroke="currentColor" stroke-width="2"/>
      </svg>
      <svg v-else-if="step.status === 'success'" viewBox="0 0 24 24" fill="none">
        <path d="M20 6L9 17L4 12" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
      <svg v-else viewBox="0 0 24 24" fill="none">
        <path d="M18 6L6 18M6 6L18 18" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"/>
      </svg>
    </div>

    <div class="demo-step-body">
      <div class="demo-step-title">{{ step.title }}</div>
      <div v-if="step.detail" class="demo-step-detail">{{ step.detail }}</div>

      <!-- 附加数据：检索结果 / 报告等 -->
      <div v-if="hasExtra" class="demo-step-extra">
        <!-- 诊断报告用 Markdown 渲染 -->
        <template v-if="step.data?.report">
          <div class="demo-extra-block">
            <div class="demo-extra-title">诊断报告</div>
            <div class="demo-extra-report" v-html="reportHtml"></div>
          </div>
        </template>
        <!-- 其余数据用转义 HTML 展示 -->
        <template v-else>
          <div v-html="extraHtml"></div>
        </template>
      </div>
    </div>
  </div>
</template>
