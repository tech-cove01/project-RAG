"""轻量运维知识图谱存储（SQLite 实现）

不引入 Neo4j，而是用「邻接关系表」承载运维知识图谱，因为本项目实体类型固定
（alert / service / metric / experience 四类）、数据量小，SQLite 单文件完全够用，
零额外依赖、可持久化、便于多跳关系查询。存储层做了抽象，若后续数据量膨胀可平滑
迁移到 Neo4j（仅替换本模块的读写实现）。

两张核心表：
- entities：节点表（实体）
    id, type(alert/service/metric/experience), name, properties(JSON), created_at
- edges：边表（关系）
    id, src_type, src_id, rel_type, dst_type, dst_id, weight, created_at

图语义：
- (alert) -[affects]-> (service)         告警影响服务
- (service) -[produces]-> (metric)       服务产生指标
- (alert) -[detects_on]-> (metric)       告警监测指标
- (service) -[depends_on]-> (service)    服务依赖服务
- (experience) -[derived_from]-> (alert) 经验沉淀自告警
- (experience) -[about]-> (service)      经验关于服务
- (experience) -[related_alert]-> (alert) 经验关联告警
"""

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger

# 图谱数据库文件（默认放在项目根目录 data 下，便于统一管理）
_DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "ops_knowledge_graph.db"


class GraphStore:
    """SQLite 图存储：节点/边的读写与多跳查询。"""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path else _DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    # ---------------- 基础连接与建表 ----------------

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        """初始化表结构（幂等）。"""
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS entities (
                    id TEXT PRIMARY KEY,
                    type TEXT NOT NULL,
                    name TEXT NOT NULL,
                    properties TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS edges (
                    id TEXT PRIMARY KEY,
                    src_type TEXT NOT NULL,
                    src_id TEXT NOT NULL,
                    rel_type TEXT NOT NULL,
                    dst_type TEXT NOT NULL,
                    dst_id TEXT NOT NULL,
                    weight REAL DEFAULT 1.0,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_entities_type ON entities(type)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_entities_name ON entities(name)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src_type, src_id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst_type, dst_id)"
            )
        logger.debug(f"运维知识图谱存储已就绪: {self.db_path}")

    # ---------------- 节点写入 ----------------

    def upsert_entity(
        self,
        entity_type: str,
        name: str,
        properties: Optional[Dict[str, Any]] = None,
        entity_id: Optional[str] = None,
    ) -> str:
        """写入或更新一个实体节点（按 type+name 去重，返回实体 id）。

        Args:
            entity_type: 实体类型（alert / service / metric / experience）
            name: 实体名称
            properties: 附加属性
            entity_id: 可选，指定 id（用于经验等需要稳定 id 的场景）

        Returns:
            str: 实体 id
        """
        eid = entity_id or f"{entity_type}:{name}"
        props_json = json.dumps(properties or {}, ensure_ascii=False)
        created = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO entities (id, type, name, properties, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    type = excluded.type,
                    name = excluded.name,
                    properties = excluded.properties
                """,
                (eid, entity_type, name, props_json, created),
            )
        return eid

    # ---------------- 边写入 ----------------

    def upsert_edge(
        self,
        src_type: str,
        src_id: str,
        rel_type: str,
        dst_type: str,
        dst_id: str,
        weight: float = 1.0,
    ) -> str:
        """写入一条边（按 (src,rel,dst) 去重，更新 weight）。返回边 id。"""
        edge_id = f"{src_id}:{rel_type}:{dst_id}"
        created = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO edges (id, src_type, src_id, rel_type, dst_type, dst_id, weight, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET weight = excluded.weight
                """,
                (edge_id, src_type, src_id, rel_type, dst_type, dst_id, weight, created),
            )
        return edge_id

    def add_relationship(
        self,
        src_type: str,
        src_name: str,
        rel_type: str,
        dst_type: str,
        dst_name: str,
        src_props: Optional[Dict[str, Any]] = None,
        dst_props: Optional[Dict[str, Any]] = None,
        weight: float = 1.0,
    ) -> None:
        """便捷方法：写一条「节点+边」，自动 upsert 两侧实体并建边。"""
        src_id = self.upsert_entity(src_type, src_name, src_props)
        dst_id = self.upsert_entity(dst_type, dst_name, dst_props)
        self.upsert_edge(src_type, src_id, rel_type, dst_type, dst_id, weight=weight)

    # ---------------- 节点查询 ----------------

    def find_entity(self, entity_type: str, name: str) -> Optional[Dict[str, Any]]:
        """按类型+名称精确查一个节点。"""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM entities WHERE type = ? AND name = ?",
                (entity_type, name),
            ).fetchone()
        return self._row_to_dict(row) if row else None

    def find_entity_by_id(self, entity_id: str) -> Optional[Dict[str, Any]]:
        """按 id 查一个节点。"""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM entities WHERE id = ?", (entity_id,)
            ).fetchone()
        return self._row_to_dict(row) if row else None

    def query_by_type(self, entity_type: str, limit: int = 50) -> List[Dict[str, Any]]:
        """按类型查询节点列表。"""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM entities WHERE type = ? ORDER BY created_at DESC LIMIT ?",
                (entity_type, limit),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def fuzzy_find(self, name_keyword: str, limit: int = 20) -> List[Dict[str, Any]]:
        """按名称模糊查询节点（用于识别问题中的实体）。"""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM entities WHERE name LIKE ? ORDER BY type LIMIT ?",
                (f"%{name_keyword}%", limit),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    # ---------------- 关系/子图查询 ----------------

    def query_neighbors(
        self,
        entity_type: str,
        entity_id: str,
        rel_type: Optional[str] = None,
        direction: str = "both",
        max_depth: int = 2,
    ) -> List[Dict[str, Any]]:
        """BFS 多跳查询：返回从指定节点出发 1~max_depth 跳的关系路径。

        Args:
            entity_type: 起始节点类型
            entity_id: 起始节点 id
            rel_type: 可选，限定关系类型
            direction: 'out'(出边) / 'in'(入边) / 'both'(双向)
            max_depth: 最大跳数（1~2 足够故障排查用）

        Returns:
            List[Dict]: 每条为一条关系路径 {path: [(node, rel, node), ...]}
        """
        start = f"{entity_type}:{entity_id}" if ":" not in entity_id else entity_id
        if self.find_entity_by_id(start) is None:
            return []

        rel_filter = ""
        params: List[Any] = []
        if rel_type:
            rel_filter = " AND rel_type = ?"
            params.append(rel_type)

        # 收集 1..max_depth 跳的可达路径（BFS，记录节点避免环路）
        paths: List[List[Dict[str, Any]]] = []
        visited_edges: set = set()

        def _expand(current_id: str, depth: int, trail: List[Dict[str, Any]]) -> None:
            if depth > max_depth:
                return
            with self._connect() as conn:
                if direction in ("out", "both"):
                    out_rows = conn.execute(
                        f"SELECT * FROM edges WHERE src_id = ?{rel_filter}",
                        [current_id] + params,
                    ).fetchall()
                else:
                    out_rows = []
                if direction in ("in", "both"):
                    in_rows = conn.execute(
                        f"SELECT * FROM edges WHERE dst_id = ?{rel_filter}",
                        [current_id] + params,
                    ).fetchall()
                else:
                    in_rows = []

            for row in out_rows:
                e = self._row_to_dict(row)
                if e["id"] in visited_edges:
                    continue
                visited_edges.add(e["id"])
                new_trail = trail + [
                    {
                        "src": self.find_entity_by_id(e["src_id"]),
                        "rel": e["rel_type"],
                        "dst": self.find_entity_by_id(e["dst_id"]),
                        "weight": e["weight"],
                    }
                ]
                paths.append(new_trail)
                _expand(e["dst_id"], depth + 1, new_trail)

            for row in in_rows:
                e = self._row_to_dict(row)
                if e["id"] in visited_edges:
                    continue
                visited_edges.add(e["id"])
                new_trail = trail + [
                    {
                        "src": self.find_entity_by_id(e["src_id"]),
                        "rel": e["rel_type"],
                        "dst": self.find_entity_by_id(e["dst_id"]),
                        "weight": e["weight"],
                    }
                ]
                paths.append(new_trail)
                _expand(e["src_id"], depth + 1, new_trail)

        _expand(start, 1, [])

        # 按深度排序（短路径在前），限制返回量
        paths.sort(key=len)
        return paths[:max_depth * 50]

    def query_neighbors_by_all(self, limit: int = 500) -> List[Dict[str, Any]]:
        """返回所有边（供可视化全图展示）。"""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM edges ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_subgraph(
        self, entity_type: str, entity_id: str, max_depth: int = 2
    ) -> Dict[str, Any]:
        """获取以某实体为中心的 1~max_depth 跳子图（节点 + 边），供可视化/上下文使用。"""
        paths = self.query_neighbors(entity_type, entity_id, max_depth=max_depth)
        nodes: Dict[str, Dict[str, Any]] = {}
        edges: List[Dict[str, Any]] = []
        seen_edges: set = set()
        for path in paths:
            for hop in path:
                src, dst = hop["src"], hop["dst"]
                if src:
                    nodes[src["id"]] = src
                if dst:
                    nodes[dst["id"]] = dst
                edge_key = (src["id"] if src else "", hop["rel"], dst["id"] if dst else "")
                if edge_key in seen_edges:
                    continue
                seen_edges.add(edge_key)
                edges.append({
                    "src": src["id"] if src else "",
                    "rel": hop["rel"],
                    "dst": dst["id"] if dst else "",
                })
        return {"center": {"type": entity_type, "id": entity_id}, "nodes": list(nodes.values()), "edges": edges}

    # ---------------- 统计与工具 ----------------

    def stats(self) -> Dict[str, int]:
        """返回图谱节点/边统计。"""
        with self._connect() as conn:
            entity_rows = conn.execute(
                "SELECT type, COUNT(*) as cnt FROM entities GROUP BY type"
            ).fetchall()
            edge_cnt = conn.execute("SELECT COUNT(*) as c FROM edges").fetchone()["c"]
        return {
            "total_entities": sum(r["cnt"] for r in entity_rows),
            "total_edges": edge_cnt,
            "by_type": {r["type"]: r["cnt"] for r in entity_rows},
        }

    def delete_all(self) -> None:
        """清空图谱（调试用）。"""
        with self._connect() as conn:
            conn.execute("DELETE FROM edges")
            conn.execute("DELETE FROM entities")

    @staticmethod
    def _row_to_dict(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
        if row is None:
            return None
        d = dict(row)
        # 反序列化 properties JSON
        try:
            d["properties"] = json.loads(d.get("properties") or "{}")
        except (json.JSONDecodeError, TypeError):
            d["properties"] = {}
        return d


# 全局单例
graph_store = GraphStore()
