import { onBeforeUnmount, ref } from 'vue'
import { API_BASE } from '@/api'
import { useSSE } from '@/composables/useSSE'

// vis-network 通过 index.html 的 CDN 全局加载
const vis = window.vis

export interface GraphNode {
  id: string | number
  label: string
  group?: string
  properties?: Record<string, unknown>
}

export interface GraphEdge {
  from: string | number
  to: string | number
  label?: string
}

const TYPE_COLORS: Record<string, string> = {
  service: '#4f9ef8',
  alert: '#f56c6c',
  metric: '#67c23a',
  experience: '#e6a23c'
}
const TYPE_SHAPES: Record<string, string> = {
  service: 'dot',
  alert: 'diamond',
  metric: 'square',
  experience: 'box'
}
const TYPE_LABELS: Record<string, string> = {
  service: '服务',
  alert: '告警',
  metric: '指标',
  experience: '经验'
}

const NETWORK_OPTIONS = {
  nodes: {
    borderWidth: 2,
    size: 16,
    font: { color: '#e8eef3', size: 13, face: 'Arial' },
    shadow: { enabled: true, color: 'rgba(0,0,0,0.3)', size: 8 }
  },
  edges: {
    width: 1.4,
    color: { color: '#5b6b7a', highlight: '#4f9ef8', hover: '#4f9ef8' },
    font: { color: '#8a9baa', size: 11, strokeWidth: 3, strokeColor: '#0f1b2d' },
    smooth: { type: 'continuous', roundness: 0.3 },
    arrows: { to: { enabled: true, scaleFactor: 0.5 } }
  },
  physics: {
    enabled: true,
    barnesHut: {
      gravitationalConstant: -3200,
      centralGravity: 0.28,
      springLength: 140,
      springConstant: 0.05,
      damping: 0.42
    },
    stabilization: { iterations: 220, fit: true }
  },
  interaction: {
    hover: true,
    tooltipDelay: 200,
    dragNodes: true,
    navigationButtons: true,
    keyboard: true
  }
}

export function useGraph() {
  const progress = ref(0)
  const progressLabel = ref('')
  const loading = ref(false)
  const loadingText = ref('正在建立图谱...')
  const statNodes = ref(0)
  const statEdges = ref(0)
  const { connect } = useSSE()

  let network: any = null
  let container: HTMLElement | null = null

  const stepProgress: Record<string, number> = {
    init: 15,
    topology: 35,
    alerts: 55,
    experiences: 75,
    graph: 90,
    done: 100
  }

  function buildNodeTitle(n: GraphNode): string {
    const type = n.group || 'service'
    const extra = n.properties && Object.keys(n.properties).length
      ? '<br>' +
        Object.entries(n.properties)
          .slice(0, 4)
          .map(([k, v]) => `<b>${k}</b>: ${typeof v === 'object' ? JSON.stringify(v) : v}`)
          .join('<br>')
      : ''
    return `<b>[${TYPE_LABELS[type] || type}]</b> ${n.label}${extra}`
  }

  function renderGraph(nodesData: GraphNode[], edgesData: GraphEdge[]) {
    if (!container) return

    const nodes = new vis.DataSet(
      (nodesData || []).map((n) => {
        const type = n.group || 'service'
        return {
          id: String(n.id),
          label: String(n.label || n.id),
          group: type,
          title: buildNodeTitle(n),
          color: { background: TYPE_COLORS[type] || '#909399', border: '#0f1b2d' },
          shape: TYPE_SHAPES[type] || 'dot',
          font: { color: '#e8eef3', size: 13 }
        }
      })
    )

    const edges = new vis.DataSet(
      (edgesData || []).map((e, i) => ({
        id: i,
        from: String(e.from),
        to: String(e.to),
        label: String(e.label || ''),
        arrows: { to: { enabled: true, scaleFactor: 0.5 } },
        color: { color: '#5b6b7a', highlight: '#4f9ef8' }
      }))
    )

    if (network) {
      network.destroy()
      network = null
    }
    network = new vis.Network(container, { nodes, edges }, NETWORK_OPTIONS)
    loading.value = false
    statNodes.value = nodesData?.length || 0
    statEdges.value = edgesData?.length || 0
  }

  async function fetchGraph() {
    loading.value = true
    loadingText.value = '正在建立图谱...'
    progress.value = 5
    progressLabel.value = '连接后端服务 ...'

    await connect(`${API_BASE}/demo/graph`, (type, evt) => {
      if (type === 'error') {
        loading.value = false
        progress.value = 100
        progressLabel.value = '加载失败'
        loadingText.value = String(evt.data || '无法连接后端')
        return
      }
      const step = evt.step as string
      const status = evt.status as string
      const title = evt.title as string
      const detail = evt.detail as string
      const pct = stepProgress[step] ?? 0

      if (status === 'running') progressLabel.value = `『${title}』…`
      else if (status === 'success') progressLabel.value = `『${title}』完成 — ${detail || ''}`
      else if (status === 'error') progressLabel.value = `『${title}』出错 — ${detail || ''}`
      progress.value = pct

      if (step === 'graph' && status === 'success' && evt.data) {
        const g = (evt.data as { graph?: { nodes: GraphNode[]; edges: GraphEdge[] } }).graph
        if (g) setTimeout(() => renderGraph(g.nodes, g.edges), 100)
      }
      if (step === 'done' && status === 'success') {
        progress.value = 100
        progressLabel.value = detail || '图谱加载完成'
      }
    })
  }

  function mount(containerEl: HTMLElement) {
    container = containerEl
  }

  function redraw() {
    network?.redraw()
  }

  onBeforeUnmount(() => {
    network?.destroy()
    network = null
  })

  return {
    progress,
    progressLabel,
    loading,
    loadingText,
    statNodes,
    statEdges,
    mount,
    fetchGraph,
    redraw
  }
}
