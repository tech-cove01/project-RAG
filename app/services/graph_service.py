"""运维知识图谱服务 - 建图 + 检索封装

在轻量 SQLite 图存储（app/core/graph_store.py）之上，提供面向运维场景的建图与检索能力：

建图来源：
1. 服务拓扑（app/data/service_topology.json）：服务节点 + 依赖边（静态资产）
2. 预置告警/指标种子：aiops-docs 中提取的告警类型、指标及其监测关系
3. 运行时告警/指标（MCP monitor_server psutil 采集后回调）
4. 运维经验沉淀（ops_experience_service 沉淀时回调）

检索能力：
- search_entities(keyword)：识别问题中的实体（服务/告警/指标）
- search_relationships(...)：直接关系查询（"某告警影响哪些服务"）
- get_subgraph(center)：多跳子图展开（关联分析）
"""

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger

from app.core.graph_store import graph_store, GraphStore

# 服务拓扑配置文件
_TOPOLOGY_PATH = Path(__file__).resolve().parent.parent / "data" / "service_topology.json"

# aiops-docs 目录（用于扫描告警-经验知识）
_AIOPS_DOCS_DIR = Path(__file__).resolve().parent.parent.parent / "aiops-docs"

# 预置指标节点（监控指标 -> 类型）
PRESET_METRICS: Dict[str, str] = {
    "cpu_usage_percent": "cpu",
    "memory_usage_percent": "memory",
    "disk_usage_percent": "disk",
    "load_average": "load",
    "request_latency_ms": "performance",
    "error_rate_percent": "performance",
}

# 预置告警节点及其监测的指标
PRESET_ALERTS: Dict[str, Dict[str, Any]] = {
    "HighCPUUsage": {"severity": "critical", "metric": "cpu_usage_percent", "threshold": 80.0},
    "HighMemoryUsage": {"severity": "warning", "metric": "memory_usage_percent", "threshold": 70.0},
    "HighDiskUsage": {"severity": "warning", "metric": "disk_usage_percent", "threshold": 85.0},
    "HighLoadAverage": {"severity": "warning", "metric": "load_average", "threshold": 4.0},
    "ServiceUnavailable": {"severity": "critical", "metric": "error_rate_percent", "threshold": 50.0},
    "SlowResponse": {"severity": "warning", "metric": "request_latency_ms", "threshold": 500.0},
    "HighErrorRate": {"severity": "critical", "metric": "error_rate_percent", "threshold": 5.0},
}


class OpsGraphService:
    """运维知识图谱服务"""

    def __init__(self, store: Optional[GraphStore] = None) -> None:
        self.store: GraphStore = store or graph_store
        self._seed_initialized = False

    # ============================================================
    # 建图：服务拓扑 + 预置告警/指标 + 经验文档
    # ============================================================

    def seed_topology(self) -> None:
        """从服务拓扑 JSON 建图（服务节点 + 依赖边）。"""
        if not _TOPOLOGY_PATH.exists():
            logger.warning(f"服务拓扑配置不存在: {_TOPOLOGY_PATH}")
            return
        try:
            data = json.loads(_TOPOLOGY_PATH.read_text(encoding="utf-8"))
        except Exception as e:
            logger.error(f"服务拓扑配置解析失败: {e}")
            return

        for svc in data.get("services", []):
            self.store.upsert_entity(
                "service",
                svc["name"],
                {"type": svc.get("type", ""), "env": svc.get("env", ""), "desc": svc.get("desc", "")},
            )
        for dep in data.get("dependencies", []):
            self.store.add_relationship(
                "service", dep["from"], dep.get("rel", "depends_on"), "service", dep["to"],
                weight=dep.get("weight", 1.0),
            )
        logger.info(f"服务拓扑已建图: {len(data.get('services', []))} 服务, "
                    f"{len(data.get('dependencies', []))} 依赖边")

    def seed_alert_metrics(self) -> None:
        """预置告警/指标节点及其监测关系。

        预置告警默认关联到 data-sync-service（演示场景的服务），
        保证图谱初始化后查询告警即有「影响服务」关系可展示；
        运行时 monitor_server 采集到真实告警会动态补充/更新服务关联。
        """
        # 默认受影响的演示服务（真实运行时会由 monitor_server 动态覆盖）
        default_service = "data-sync-service"
        for metric_name, metric_type in PRESET_METRICS.items():
            self.store.upsert_entity("metric", metric_name, {"metric_type": metric_type})
        for alert_name, info in PRESET_ALERTS.items():
            self.store.upsert_entity(
                "alert", alert_name,
                {"severity": info["severity"], "threshold": info["threshold"], "metric": info["metric"]},
            )
            self.store.add_relationship(
                "alert", alert_name, "detects_on", "metric", info["metric"],
                weight=1.0,
            )
            # 预置告警 -> 受影响服务
            self.store.add_relationship(
                "alert", alert_name, "affects", "service", default_service,
                weight=1.0,
            )
        logger.info(f"预置告警/指标已建图: {len(PRESET_ALERTS)} 告警, {len(PRESET_METRICS)} 指标")

    def seed_experience_docs(self) -> None:
        """从 aiops-docs 运维文档抽取「告警 -> 经验」知识建图。

        解析每篇 md 的告警名、根因/排查步骤，建立经验节点并关联到告警。
        若 aiops-docs 缺失，静默跳过（不阻塞）。
        """
        if not _AIOPS_DOCS_DIR.exists():
            logger.debug("aiops-docs 目录不存在，跳过经验文档建图")
            return
        for md_file in sorted(_AIOPS_DOCS_DIR.glob("*.md")):
            try:
                text = md_file.read_text(encoding="utf-8")
                # 提取告警名（告警名: `XXXX`）
                alert_names = re.findall(r"告警名[^\w]*[:：]?\s*`?([A-Za-z]+\w*)`?", text)
                if not alert_names:
                    continue
                # 提取标题（首个 ## 行）
                title_m = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
                title = title_m.group(1).strip() if title_m else md_file.stem
                # 提取排查步骤（## 排查步骤 之后的有序列表）
                steps = re.findall(r"^\s*\d+[.、]\s*(.+)$", text, re.MULTILINE)
                exp_name = f"exp:{md_file.stem}"
                self.store.upsert_entity(
                    "experience", exp_name,
                    {
                        "title": title,
                        "source": str(md_file.name),
                        "steps": steps[:8],
                    },
                    entity_id=f"experience:{md_file.stem}",
                )
                # 经验关联到告警
                for alert in alert_names[:3]:
                    self.store.add_relationship(
                        "experience", exp_name, "derived_from", "alert", alert,
                        weight=1.0,
                    )
            except Exception as e:
                logger.debug(f"经验文档建图跳过 {md_file.name}: {e}")
        logger.info("aiops-docs 运维文档经验已建图")

    def initialize(self) -> None:
        """一次性初始化：建全部种子图（幂等）。"""
        if self._seed_initialized:
            return
        try:
            self.seed_topology()
            self.seed_alert_metrics()
            self.seed_experience_docs()
            self._seed_initialized = True
            logger.info(f"运维知识图谱初始化完成: {self.store.stats()}")
        except Exception as e:
            logger.error(f"运维知识图谱初始化失败: {e}")

    # ============================================================
    # 运行时建图：告警 / 指标 / 经验（供 MCP 与经验服务回调）
    # ============================================================

    def record_alert(self, alert_name: str, severity: str, service: str, metric_name: Optional[str] = None) -> None:
        """记录一条运行时告警：建告警节点，并关联到受影响服务与监测指标。"""
        self.store.upsert_entity("alert", alert_name, {"severity": severity})
        self.store.add_relationship("alert", alert_name, "affects", "service", service, weight=1.0)
        if metric_name:
            self.store.upsert_entity("metric", metric_name, {"metric_type": "runtime"})
            self.store.add_relationship("alert", alert_name, "detects_on", "metric", metric_name, weight=1.0)

    def record_metric(self, service: str, metric_name: str, value: float) -> None:
        """记录一条运行时指标：建指标节点，并关联到服务。"""
        self.store.upsert_entity("metric", metric_name, {"metric_type": "runtime", "latest_value": value})
        self.store.add_relationship("service", service, "produces", "metric", metric_name, weight=1.0)

    def record_experience(
        self,
        alert_type: str,
        service: str,
        summary: str,
        root_cause: str,
        exp_id: Optional[str] = None,
    ) -> None:
        """记录一条运维经验：建经验节点，关联到告警与服务。"""
        eid = exp_id or f"experience:runtime:{alert_type}:{service}"
        self.store.upsert_entity(
            "experience", f"exp:{alert_type}:{service}",
            {"title": summary[:60], "root_cause": root_cause, "summary": summary},
            entity_id=eid,
        )
        self.store.add_relationship("experience", f"exp:{alert_type}:{service}", "derived_from", "alert", alert_type, weight=1.0)
        self.store.add_relationship("experience", f"exp:{alert_type}:{service}", "about", "service", service, weight=1.0)

    # ============================================================
    # 检索能力
    # ============================================================

    def search_entities(self, keyword: str, limit: int = 20) -> List[Dict[str, Any]]:
        """按关键词识别图谱中的实体（服务/告警/指标/经验）。"""
        return self.store.fuzzy_find(keyword, limit=limit)

    def search_relationships(
        self,
        keyword: str,
        rel_type: Optional[str] = None,
        direction: str = "out",
        max_depth: int = 2,
        top_k: int = 10,
    ) -> Dict[str, Any]:
        """直接关系查询：根据关键词定位起始实体，展开 1~max_depth 跳关系。

        Args:
            keyword: 实体名称关键词（如告警名/服务名）
            rel_type: 可选关系类型过滤（affects / depends_on / detects_on ...）
            direction: out / in / both
            max_depth: 最大跳数
            top_k: 返回路径上限

        Returns:
            Dict: {matched, relationships: [{src, rel, dst}, ...], subgraph}
        """
        entities = self.search_entities(keyword, limit=5)
        if not entities:
            return {"matched": [], "relationships": [], "subgraph": None, "message": "未在图谱中识别到该实体"}

        # 优先选匹配度最高的实体（名称完全相等优先）
        exact = [e for e in entities if e["name"].lower() == keyword.lower()]
        target = exact[0] if exact else entities[0]

        paths = self.store.query_neighbors(
            target["type"], target["id"],
            rel_type=rel_type,
            direction=direction,
            max_depth=max_depth,
        )[:top_k]

        relationships = []
        seen = set()
        for path in paths:
            for hop in path:
                src, dst = hop["src"], hop["dst"]
                if not src or not dst:
                    continue
                key = (src["id"], hop["rel"], dst["id"])
                if key in seen:
                    continue
                seen.add(key)
                relationships.append({
                    "src_type": src["type"],
                    "src": src["name"],
                    "rel": hop["rel"],
                    "dst_type": dst["type"],
                    "dst": dst["name"],
                    "weight": hop.get("weight", 1.0),
                })

        subgraph = self.store.get_subgraph(target["type"], target["id"], max_depth=max_depth)
        return {
            "matched": [target],
            "relationships": relationships,
            "subgraph": subgraph,
            "message": f"围绕实体 {target['name']}({target['type']}) 展开 {max_depth} 跳，共 {len(relationships)} 条关系",
        }

    def get_subgraph(self, keyword: str, max_depth: int = 2) -> Dict[str, Any]:
        """按关键词定位实体并返回其子图（供关联分析/可视化）。"""
        entities = self.search_entities(keyword, limit=3)
        if not entities:
            return {"nodes": [], "edges": [], "message": "未识别到实体"}
        target = entities[0]
        return self.store.get_subgraph(target["type"], target["id"], max_depth=max_depth)

    def graph_stats(self) -> Dict[str, int]:
        """图谱统计。"""
        return self.store.stats()


# 全局单例（懒初始化：首次被调用时才建种子图）
_graph_service: Optional[OpsGraphService] = None


def get_ops_graph_service() -> OpsGraphService:
    """获取全局单例并确保种子图已初始化。"""
    global _graph_service
    if _graph_service is None:
        _graph_service = OpsGraphService()
        _graph_service.initialize()
    return _graph_service


ops_graph_service = get_ops_graph_service()
