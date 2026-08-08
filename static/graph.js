/**
 * 运维知识图谱可视化
 *
 * 从后端 FastAPI（默认 127.0.0.1:9900）通过 SSE 拉取 /demo/graph 的图谱数据，
 * 用 vis-network 渲染「节点 + 边」的力导向图。
 * 本页面独立于主工作台，通过 start-graph.bat / start-graph.ps1 在 9901 端口打开。
 */
(function () {
    'use strict';

    // 后端服务地址（FastAPI 默认 9900）。若改为其他端口，调整此处即可。
    // 注意：FastAPI 的 demo 路由前缀是 /api（见 app/main.py include_router prefix="/api"）
    const API_BASE = window.GRAPH_API_BASE || 'http://127.0.0.1:9900';
    const GRAPH_URL = API_BASE + '/api/demo/graph';

    // vis-network 力导向图选项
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
    };

    // 实体类型 → 视觉配置（与后端 TYPE_COLORS 一致）
    const TYPE_COLORS = {
        service: '#4f9ef8',
        alert: '#f56c6c',
        metric: '#67c23a',
        experience: '#e6a23c'
    };
    const TYPE_SHAPES = {
        service: 'dot',
        alert: 'diamond',
        metric: 'square',
        experience: 'box'
    };
    const TYPE_LABELS = {
        service: '服务',
        alert: '告警',
        metric: '指标',
        experience: '经验'
    };

    let network = null;

    const $ = (id) => document.getElementById(id);

    // ---------------- UI 辅助 ----------------

    function setProgress(pct, label) {
        $('progressFill').style.width = Math.max(0, Math.min(100, pct)) + '%';
        if (label) $('progressLabel').textContent = label;
    }

    function showLoading(text) {
        $('loadingOverlay').style.display = 'flex';
        $('loadingText').textContent = text || '正在建立图谱...';
    }

    function hideLoading() {
        $('loadingOverlay').style.display = 'none';
    }

    function showError(msg) {
        hideLoading();
        setProgress(100, '加载失败');
        $('loadingText').textContent = msg;
        $('loadingOverlay').style.display = 'flex';
        $('loadingText').style.color = '#f56c6c';
    }

    // ---------------- 图谱渲染 ----------------

    function renderGraph(nodesData, edgesData) {
        // 把后端节点/边数据转成 vis-network 格式
        const nodes = new vis.DataSet((nodesData || []).map(n => {
            const type = n.group || 'service';
            return {
                id: String(n.id),
                label: String(n.label || n.id),
                group: type,
                title: buildNodeTitle(n),
                color: { background: TYPE_COLORS[type] || '#909399', border: '#0f1b2d' },
                shape: TYPE_SHAPES[type] || 'dot',
                font: { color: '#e8eef3', size: 13 }
            };
        }));

        const edges = new vis.DataSet((edgesData || []).map((e, i) => ({
            id: i,
            from: String(e.from),
            to: String(e.to),
            label: String(e.label || ''),
            arrows: { to: { enabled: true, scaleFactor: 0.5 } },
            color: { color: '#5b6b7a', highlight: '#4f9ef8' }
        })));

        const container = $('graphCanvas');
        // 销毁旧图，避免重复实例
        if (network) {
            network.destroy();
            network = null;
        }
        network = new vis.Network(container, { nodes, edges }, NETWORK_OPTIONS);
        hideLoading();

        $('statNodes').textContent = nodes.length + ' 节点';
        $('statEdges').textContent = edges.length + ' 边';

        // 悬停/点击提示
        network.on('click', function (params) {
            if (params.nodes && params.nodes.length) {
                const node = nodes.get(params.nodes[0]);
                showNodeDetail(node);
            }
        });
    }

    function buildNodeTitle(n) {
        const type = n.group || 'service';
        const extra = (n.properties && Object.keys(n.properties).length)
            ? '<br>' + Object.entries(n.properties).slice(0, 4)
                .map(([k, v]) => `<b>${k}</b>: ${typeof v === 'object' ? JSON.stringify(v) : v}`)
                .join('<br>')
            : '';
        return `<b>[${TYPE_LABELS[type] || type}]</b> ${n.label}${extra}`;
    }

    function showNodeDetail(node) {
        // 简单的节点详情提示（复用 vis 的 tooltip 已有 title，这里可选增强）
        console.debug('选中节点:', node);
    }

    // ---------------- SSE 拉取 ----------------

    async function fetchGraph() {
        if (typeof vis === 'undefined') {
            showError('vis-network 库未加载，请检查网络或刷新页面');
            return;
        }
        showLoading('正在建立图谱...');
        setProgress(5, '连接后端服务 ' + API_BASE + ' ...');

        try {
            const resp = await fetch(GRAPH_URL, { method: 'POST' });
            if (!resp.ok) {
                showError('后端返回错误 HTTP ' + resp.status + '。请确认已启动服务（start.bat 或 make start）。');
                return;
            }

            const reader = resp.body.getReader();
            const decoder = new TextDecoder('utf-8');
            let buffer = '';

            // SSE 进度映射：step → 进度百分比
            const stepProgress = {
                init: 15,
                topology: 35,
                alerts: 55,
                experiences: 75,
                graph: 90,
                done: 100
            };

            while (true) {
                const { done, value } = await reader.read();
                if (done) break;
                buffer += decoder.decode(value, { stream: true });

                // 解析 SSE 事件（按 \n\n 分割）
                const events = buffer.split('\n\n');
                buffer = events.pop();

                for (const raw of events) {
                    const lines = raw.split('\n');
                    for (const line of lines) {
                        if (!line.startsWith('data: ')) continue;
                        let evt;
                        try {
                            evt = JSON.parse(line.slice(6));
                        } catch (e) {
                            continue;
                        }
                        handleEvent(evt, stepProgress);
                    }
                }
            }
        } catch (e) {
            console.error('图谱数据拉取失败:', e);
            showError('无法连接后端服务。请先启动项目（start.bat / make start），再点击重新加载。');
        }
    }

    function handleEvent(evt, stepProgress) {
        const step = evt.step;
        const status = evt.status;
        const title = evt.title || '';
        const detail = evt.detail || '';

        const pct = stepProgress[step] != null ? stepProgress[step] : 0;
        if (status === 'running') {
            setProgress(pct, '『' + title + '』…');
        } else if (status === 'success') {
            setProgress(pct, '『' + title + '』完成 — ' + detail);
        } else if (status === 'error') {
            setProgress(pct, '『' + title + '』出错 — ' + detail);
        }

        // 关键：拿到完整图谱数据后渲染
        if (step === 'graph' && status === 'success' && evt.data && evt.data.graph) {
            const g = evt.data.graph;
            setTimeout(() => renderGraph(g.nodes, g.edges), 100);
        }

        if (step === 'done' && status === 'success') {
            setProgress(100, detail || '图谱加载完成');
        }
    }

    // ---------------- 初始化 ----------------

    $('btnReload').addEventListener('click', function () {
        $('loadingText').style.color = '';
        fetchGraph();
    });

    // 窗口尺寸变化时自适应
    window.addEventListener('resize', function () {
        if (network) network.redraw();
    });

    fetchGraph();
})();
