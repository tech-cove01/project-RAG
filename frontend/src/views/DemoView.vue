<script setup lang="ts">
import { ref } from 'vue'
import { useDemoStore, DEMO_OPTIONS, type DemoOption } from '@/stores/demo'
import { useSSE } from '@/composables/useSSE'
import DemoStepCard from '@/components/DemoStepCard.vue'

const demo = useDemoStore()
const { connect } = useSSE()

const statusText = ref('进行中')
const statusClass = ref('')

async function run(opt: DemoOption) {
  if (demo.running) return
  demo.start(opt.label)
  statusText.value = '进行中'
  statusClass.value = ''
  let interrupted = false

  await connect(
    demo.resolveUrl(opt.key),
    (type, evt) => {
      if (type === 'error') {
        demo.upsertStep({ step: 'error', status: 'error', title: '演示失败', detail: String(evt.data || '网络错误') })
        statusText.value = '已中断'
        statusClass.value = 'error'
        interrupted = true
        return
      }
      demo.upsertStep(evt as Record<string, unknown>)
      if (evt.status === 'error') {
        statusText.value = '已中断'
        statusClass.value = 'error'
        interrupted = true
      } else if (evt.step === 'done' && evt.status === 'success') {
        statusText.value = '已完成'
        statusClass.value = 'success'
      }
    }
  )

  if (!interrupted && !statusClass.value) {
    statusText.value = '已完成'
    statusClass.value = 'success'
  }
  demo.finish()
}
</script>

<template>
  <div class="chat-container">
    <div class="main-topbar">
      <div class="main-brand">
        <span class="brand-dot" style="background:#22c55e;box-shadow:0 0 0 4px rgba(34,197,94,.15)"></span>
        <span class="brand-text">链路演示</span>
      </div>
    </div>

    <div class="chat-messages">
      <div class="welcome-greeting" style="opacity:1;visibility:visible">
        <p style="font-size:1.1rem">选择一条链路，查看 RAG 检索 / AIOps 诊断的完整处理流程</p>
      </div>

      <div class="message assistant">
        <div class="message-avatar">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
            <path d="M9 3H5a2 2 0 0 0-2 2v4a2 2 0 0 0 2 2h4a2 2 0 0 0 2-2V5a2 2 0 0 0-2-2Z" stroke="white" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
        </div>
        <div class="message-content-wrapper">
          <div class="demo-content">
            <div class="demo-content-head">
              <div>
                <div style="display:flex;gap:8px;flex-wrap:wrap">
                  <button
                    v-for="opt in DEMO_OPTIONS"
                    :key="opt.key"
                    class="demo-selector-btn"
                    style="font-size:12px;padding:8px 12px"
                    :disabled="demo.running"
                    @click="run(opt)"
                  >
                    {{ opt.label }}
                  </button>
                </div>
                <div style="font-size:12px;color:#6b7280;margin-top:8px">
                  {{ DEMO_OPTIONS.find(o => o.key === 'rag_md')?.sub }} 等链路
                </div>
              </div>
              <span v-if="demo.running" class="demo-content-status" :class="statusClass">{{ statusText }}</span>
            </div>

            <div class="demo-steps">
              <DemoStepCard v-for="(s, i) in demo.steps" :key="i" :step="s" />
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
