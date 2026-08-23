<script setup lang="ts">
import { onMounted, onBeforeUnmount, ref } from 'vue'
import { useGraph } from '@/composables/useGraph'

const {
  progress,
  progressLabel,
  loading,
  loadingText,
  statNodes,
  statEdges,
  mount,
  fetchGraph,
  redraw
} = useGraph()

const canvasRef = ref<HTMLElement | null>(null)

function onResize() {
  redraw()
}

onMounted(() => {
  if (canvasRef.value) mount(canvasRef.value)
  fetchGraph()
  window.addEventListener('resize', onResize)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
})
</script>

<template>
  <div class="graph-page">
    <header class="graph-header">
      <div class="header-left" style="display:flex;align-items:center;gap:12px">
        <div class="header-logo">🕸</div>
        <div>
          <h1>运维知识图谱</h1>
          <p class="header-sub">告警 · 服务 · 指标 · 经验 关系可视化</p>
        </div>
      </div>
      <div class="header-right">
        <div class="graph-stat-chip">— {{ statNodes }} 节点</div>
        <div class="graph-stat-chip">— {{ statEdges }} 边</div>
        <button class="graph-btn-reload" @click="fetchGraph">重新加载</button>
      </div>
    </header>

    <div class="graph-toolbar">
      <div class="graph-legend">
        <span class="graph-legend-item"><i class="graph-legend-dot" style="background:#4f9ef8"></i>服务</span>
        <span class="graph-legend-item"><i class="graph-legend-dot" style="background:#f56c6c"></i>告警</span>
        <span class="graph-legend-item"><i class="graph-legend-dot" style="background:#67c23a"></i>指标</span>
        <span class="graph-legend-item"><i class="graph-legend-dot" style="background:#e6a23c"></i>经验</span>
      </div>
      <div class="graph-progress">
        <div class="graph-progress-track">
          <div class="graph-progress-fill" :style="{ width: progress + '%' }"></div>
        </div>
        <span class="graph-progress-label">{{ progressLabel }}</span>
      </div>
    </div>

    <div class="graph-main">
      <div ref="canvasRef" class="graph-canvas">
        <div v-if="loading" class="graph-loading-overlay">
          <div class="graph-spinner"></div>
          <div class="graph-loading-text" :class="{ 'graph-error-text': progressLabel === '加载失败' }">{{ loadingText }}</div>
        </div>
      </div>
    </div>
  </div>
</template>
