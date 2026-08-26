"""运维知识图谱演示服务（独立模块，不依赖 RAG/向量/Milvus 重依赖链）

提供 async generator，逐步产出图谱演示的 SSE 事件，供前端逐步渲染图谱可视化。

事件格式与 demo_service 对齐：{type, step, status, title, detail, data}
最后一步 data.graph 携带完整图谱数据（nodes/edges），前端据此画图。
"""

import asyncio
import json
import time
from typing import Any, AsyncIterator, Dict, List, Tuple

from app.services.graph_service import get_ops_graph_service

# 实体类型 -> 前端颜色/形状
TYPE_COLORS = {
    "service": {"color": "#4f9ef8", "shape": "dot"},
    "alert": {"color": "#f56c6c", "shape": "diamond"},
    "metric": {"color": "#67c23a", "shape": "square"},
    "experience": {"color": "#e6a23c", "shape": "box"},
}

# 实体英文名 -> 中文名映射（图谱节点显示中文）
ENTITY_NAME_ZH = {
    # 服务
    "api-gateway-service": "API网关服务",
    "payment-service": "支付服务",
    "data-sync-service": "数据同步服务",
    "order-service": "订单服务",
    "user-service": "用户服务",
    "mysql-master": "MySQL主库",
    "redis-cache": "Redis缓存",
    "mq-message-queue": "MQ消息队列",
    "localhost": "本地主机",
    "python": "Python进程",
    # 指标
    "cpu_usage_percent": "CPU使用率",
    "memory_usage_percent": "内存使用率",
    "disk_usage_percent": "磁盘使用率",
    "load_average": "系统负载",
    "request_latency_ms": "请求时延",
    "error_rate_percent": "错误率",
    # 告警
    "HighCPUUsage": "CPU使用率过高",
    "HighMemoryUsage": "内存使用率过高",
    "HighDiskUsage": "磁盘使用率过高",
    "HighLoadAverage": "系统负载过高",
    "ServiceUnavailable": "服务不可用",
    "SlowResponse": "响应缓慢",
    "HighErrorRate": "错误率过高",
    "UnknownAlert": "未知告警",
    # 经验（保留原始）
}

# 边关系类型 -> 中文映射（箭头中间的 label）
REL_TYPE_ZH = {
    "depends_on": "依赖",
    "produces": "产出",
    "affects": "影响",
    "detects_on": "监测",
    "derived_from": "来源于",
    "about": "关于",
    "related_to": "关联",
    "causes": "导致",
    "associated_with": "关联",
}


def _entity_zh_name(name: str, etype: str) -> str:
    """实体名转中文显示名。经验类型带 exp: 前缀，去前缀；其余按映射表，无映射则用原名。"""
    if etype == "experience":
        raw = name
        if raw.startswith("exp:"):
            raw = raw[4:]
        # 运行时经验格式：告警:服务（如 HighCPUUsage:payment-service）
        if ":" in raw:
            parts = raw.split(":", 1)
            alert_zh = ENTITY_NAME_ZH.get(parts[0], parts[0])
            svc_zh = ENTITY_NAME_ZH.get(parts[1], parts[1])
            return f"{alert_zh} · {svc_zh}"
        # 常见经验键转中文标题
        exp_map = {
            "cpu_high_usage": "CPU过高排查经验",
            "memory_high_usage": "内存过高排查经验",
            "disk_high_usage": "磁盘过高排查经验",
            "service_unavailable": "服务不可用排查经验",
            "slow_response": "响应缓慢排查经验",
        }
        return exp_map.get(raw, raw)
    return ENTITY_NAME_ZH.get(name, name)


def _sse_event(step: str, status: str, title: str, detail: str = "", data: Any = None) -> str:
    """构造一条 SSE 事件文本（与 demo_service 格式对齐）。"""
    payload = {
        "type": "graph",
        "step": step,
        "status": status,
        "title": title,
        "detail": detail,
        "data": data or {},
    }
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _build_graph_visualization(gs) -> Tuple[List[Dict], List[Dict]]:
    """从图谱存储提取节点与边，构造前端 vis-network 数据。"""
    nodes: List[Dict] = []
    edges: List[Dict] = []
    for etype in ["service", "alert", "metric", "experience"]:
        entities = gs.store.query_by_type(etype, limit=50)
        for ent in entities:
            nodes.append({
                "id": ent["id"],
                "label": _entity_zh_name(ent["name"], etype),  # 中文名
                "group": etype,
                "color": TYPE_COLORS.get(etype, {}).get("color", "#909399"),
                "shape": TYPE_COLORS.get(etype, {}).get("shape", "dot"),
            })
    all_edges = gs.store.query_neighbors_by_all()
    seen = set()
    for e in all_edges:
        key = (e["src_id"], e["rel_type"], e["dst_id"])
        if key in seen:
            continue
        seen.add(key)
        rel = REL_TYPE_ZH.get(e["rel_type"], e["rel_type"])  # 关系类型中文化
        edges.append({"from": e["src_id"], "to": e["dst_id"], "label": rel})
    return nodes, edges


class GraphDemoService:
    """运维知识图谱演示服务"""

    async def demo_graph(self) -> AsyncIterator[str]:
        """图谱演示主流程：初始化 → 拓扑 → 告警 → 经验 → 可视化数据。"""
        t_start = time.time()
        gs = get_ops_graph_service()

        # 1. 初始化图谱
        yield _sse_event("init", "running", "初始化运维知识图谱", "从服务拓扑、告警指标、运维文档建立图存储")
        await asyncio.sleep(0.2)
        try:
            stats = gs.graph_stats()
            by_type = stats.get("by_type", {})
            yield _sse_event(
                "init", "success", "初始化运维知识图谱",
                f"图谱就绪：{stats.get('total_entities', 0)} 实体 / {stats.get('total_edges', 0)} 边 "
                f"（告警 {by_type.get('alert', 0)} · 服务 {by_type.get('service', 0)} · "
                f"指标 {by_type.get('metric', 0)} · 经验 {by_type.get('experience', 0)}）",
                {"stats": stats},
            )
        except Exception as e:
            yield _sse_event("init", "error", "初始化运维知识图谱", f"初始化失败: {e}")
            yield _sse_event("done", "error", "链路中断", "图谱初始化失败，无法继续")
            return

        # 2. 服务依赖拓扑
        yield _sse_event("topology", "running", "提取服务依赖拓扑", "从服务拓扑配置建立服务节点与依赖边")
        await asyncio.sleep(0.2)
        try:
            topo = gs.search_relationships("api-gateway-service", direction="both", max_depth=2, top_k=12)
            n = len(topo.get("relationships", []))
            yield _sse_event("topology", "success", "提取服务依赖拓扑",
                             f"围绕 api-gateway-service 展开，识别 {n} 条服务依赖关系", {"count": n})
        except Exception as e:
            yield _sse_event("topology", "error", "提取服务依赖拓扑", f"失败: {e}")

        # 3. 告警关联
        yield _sse_event("alerts", "running", "展开告警关联关系", "查询告警影响的服务、监测的指标")
        await asyncio.sleep(0.2)
        try:
            alert_rels = []
            for alert in ["HighCPUUsage", "HighMemoryUsage", "ServiceUnavailable", "HighDiskUsage"]:
                r = gs.search_relationships(alert, direction="out", max_depth=1, top_k=4)
                alert_rels.extend(r.get("relationships", []))
            yield _sse_event("alerts", "success", "展开告警关联关系",
                             f"识别 {len(alert_rels)} 条告警→服务/指标关联", {"count": len(alert_rels)})
        except Exception as e:
            yield _sse_event("alerts", "error", "展开告警关联关系", f"失败: {e}")

        # 4. 经验关联
        yield _sse_event("experiences", "running", "关联运维经验", "查询经验沉淀自的告警与涉及的服务")
        await asyncio.sleep(0.2)
        try:
            exp_rels = []
            for exp_name in ["cpu_high_usage", "service_unavailable", "slow_response"]:
                r = gs.search_relationships(exp_name, direction="both", max_depth=1, top_k=4)
                exp_rels.extend(r.get("relationships", []))
            yield _sse_event("experiences", "success", "关联运维经验",
                             f"识别 {len(exp_rels)} 条经验→告警/服务关联", {"count": len(exp_rels)})
        except Exception as e:
            yield _sse_event("experiences", "error", "关联运维经验", f"失败: {e}")

        # 5. 汇总完整图谱数据
        yield _sse_event("graph", "running", "汇总图谱可视化数据", "构建节点与边数据")
        await asyncio.sleep(0.2)
        nodes, edges = _build_graph_visualization(gs)
        yield _sse_event(
            "graph", "success", "汇总图谱可视化数据",
            f"图谱可视化数据就绪：{len(nodes)} 节点 / {len(edges)} 边",
            {"graph": {"nodes": nodes, "edges": edges}, "total_nodes": len(nodes), "total_edges": len(edges)},
        )

        # 6. 完成
        elapsed = int((time.time() - t_start) * 1000)
        yield _sse_event("done", "success", "运维知识图谱演示完成",
                         f"整条链路耗时 {elapsed}ms：拓扑 → 告警 → 指标 → 经验 → 可视化",
                         {"total_duration_ms": elapsed})


# 全局单例
graph_demo_service = GraphDemoService()
