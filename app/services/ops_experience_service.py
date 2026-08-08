"""运维经验库服务 - 沉淀「处理-沉淀-复用」闭环

功能：
1. 沉淀（写入）：把一次成功的故障排查流程（告警类型 + 触发特征 + 排查步骤 + 根因 + 处置建议）
   结构化写入**独立经验库 collection**（`ops_experience`），与业务文档库隔离，避免污染检索结果。
2. 复用（检索）：按告警类型/触发特征从经验库检索历史同类告警的排查经验，
   供运维 Agent 在规划阶段复用，实现「用的越久越准确」。

沉淀文档 metadata 约定：
    _doc_type: "ops_experience"
    _alert_type: 告警类型标识（如 HighCPUUsage）
    _service: 受影响服务
    _source: "ops_experience"（经验库来源）
"""

import json
import time
import uuid
from typing import Any, Dict, List, Optional

from langchain_core.documents import Document
from langchain_milvus import Milvus
from loguru import logger

from app.config import config
from app.core.milvus_client import milvus_manager
from app.services.vector_embedding_service import vector_embedding_service

OPS_EXP_COLLECTION = "ops_experience"
DOC_TYPE_TAG = "ops_experience"
SEMANTIC_DEDUP_THRESHOLD = 0.85  # 经验语义去重相似度阈值


class OpsExperienceService:
    """运维经验库服务"""

    def __init__(self) -> None:
        self.vector_store: Optional[Milvus] = None
        self.collection_name = OPS_EXP_COLLECTION
        self._initialize()

    def _initialize(self) -> None:
        """初始化经验库专用 Milvus collection。"""
        try:
            _ = milvus_manager.connect()
            connection_args = {"host": config.milvus_host, "port": config.milvus_port}
            self.vector_store = Milvus(
                embedding_function=vector_embedding_service,
                collection_name=self.collection_name,
                connection_args=connection_args,
                auto_id=False,
                drop_old=False,
                text_field="content",
                vector_field="vector",
                primary_field="id",
                metadata_field="metadata",
            )
            logger.info(f"运维经验库初始化成功: collection={self.collection_name}")
        except Exception as e:
            logger.error(f"运维经验库初始化失败: {e}")
            self.vector_store = None

    def deposit(
        self,
        alert_type: str,
        service: str,
        summary: str,
        root_cause: str,
        steps: List[str],
        suggestions: List[str],
    ) -> bool:
        """
        沉淀一条运维经验到经验库。

        Args:
            alert_type: 告警类型标识（如 HighCPUUsage）
            service: 受影响服务
            summary: 告警现象摘要
            root_cause: 根因分析
            steps: 排查步骤列表
            suggestions: 处置建议列表

        Returns:
            bool: 是否沉淀成功
        """
        try:
            if self.vector_store is None:
                logger.warning("经验库未初始化，沉淀失败")
                return False

            # 构造结构化经验文档
            steps_text = "\n".join(f"{i + 1}. {s}" for i, s in enumerate(steps))
            sug_text = "\n".join(f"{i + 1}. {s}" for i, s in enumerate(suggestions))
            content = (
                f"【告警类型】{alert_type}\n"
                f"【受影响服务】{service}\n"
                f"【现象摘要】{summary}\n"
                f"【根因】{root_cause}\n"
                f"【排查流程】\n{steps_text}\n"
                f"【处置建议】\n{sug_text}"
            )

            # 同类告警先去重覆盖，避免经验库膨胀。
            # 去重策略升级为「精确匹配 + 语义去重」双轨：
            #   1. 精确匹配：同 alert_type + service 直接删除旧记录；
            #   2. 语义去重：按「告警类型 + 现象摘要」做向量检索，相似度超过阈值的
            #      同类经验一并替换，避免真实告警名略有差异导致的碎片化。
            self._dedup_existing(alert_type, service, content)

            doc = Document(
                page_content=content,
                metadata={
                    "_doc_type": DOC_TYPE_TAG,
                    "_alert_type": alert_type,
                    "_service": service,
                    "_source": "ops_experience",
                    "_deposited_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                },
            )
            self.vector_store.add_documents([doc], ids=[str(uuid.uuid4())])
            logger.info(f"运维经验已沉淀: alert={alert_type}, service={service}")

            # 同步写入运维知识图谱（经验节点 -> 告警 + 服务），供关联分析复用
            self._deposit_to_graph(alert_type, service, summary, root_cause)
            return True
        except Exception as e:
            logger.error(f"运维经验沉淀失败: {e}")
            return False

    def search_experience(self, query: str, top_k: int = 3) -> List[Dict[str, Any]]:
        """
        按问题/告警描述从经验库检索历史排查经验（供运维 Agent 复用）。

        Args:
            query: 检索描述（告警类型或问题描述）
            top_k: 返回条数

        Returns:
            List[Dict]: 命中的经验文档，每条含 content / metadata
        """
        try:
            if self.vector_store is None:
                return []
            # 经验库 collection 独立存放运维经验，检索时无需额外过滤（避免 langchain_milvus filter 兼容问题）
            docs = self.vector_store.similarity_search_with_score(query, k=top_k)
            results = []
            for doc, score in docs:
                results.append({
                    "content": doc.page_content,
                    "metadata": doc.metadata,
                    "similarity": round(1.0 / (1.0 + score), 4),
                })
            return results
        except Exception as e:
            logger.warning(f"运维经验检索失败: {e}")
            return []

    def count(self) -> int:
        """统计运维经验库沉淀条数。"""
        try:
            client = self._get_client()
            if client is None:
                return 0
            result = client.query(
                collection_name=self.collection_name,
                filter=f'metadata["_doc_type"] == "{DOC_TYPE_TAG}"',
                output_fields=["id"],
            )
            return len(result)
        except Exception as e:
            logger.debug(f"统计运维经验条数失败: {e}")
            return 0

    def _get_client(self):
        """获取经验库自己的 pymilvus MilvusClient 实例（3.x 风格的客户端 API）。"""
        try:
            if self.vector_store is not None:
                client = getattr(self.vector_store, "_milvus_client", None)
                if client is not None:
                    return client
        except Exception as e:
            logger.warning(f"获取经验库客户端失败: {e}")
        return None

    def _dedup_existing(
        self, alert_type: str, service: str, new_content: str
    ) -> None:
        """
        去重覆盖旧经验：精确匹配 + 语义去重双轨。

        - 精确匹配：删除同 alert_type + service 的旧记录（保留原逻辑）；
        - 语义去重：基于新经验文本做向量检索，把相似度超过阈值的同类经验一并清除，
          避免真实告警名略有差异导致的经验库碎片化。

        Args:
            alert_type: 告警类型标识
            service: 受影响服务
            new_content: 新经验的结构化文本（用于语义检索）
        """
        deleted_ids: List[str] = []

        # 1. 精确匹配
        if self._query_by_alert(alert_type, service):
            try:
                client = self._get_client()
                if client is not None:
                    expr = (
                        f'metadata["_doc_type"] == "{DOC_TYPE_TAG}" and '
                        f'metadata["_alert_type"] == "{alert_type}" and '
                        f'metadata["_service"] == "{service}"'
                    )
                    client.delete(
                        collection_name=self.collection_name,
                        filter=expr,
                    )
            except Exception as e:
                logger.warning(f"清除旧经验（精确）失败: {e}")

        # 2. 语义去重：检索内容高度相似的历史经验并清除
        #    注意：langchain_milvus 的 similarity_search_with_score 不会把 Milvus 主键 id 绑回
        #    Document，导致拿不到 id、无法删除。因此改用 MilvusClient.search 显式带回 id 字段。
        try:
            client = self._get_client()
            if client is None or self.vector_store is None:
                return
            # 用向量检索服务生成 query 向量
            query_vector = vector_embedding_service.embed_query(new_content)
            hits = client.search(
                collection_name=self.collection_name,
                data=[query_vector],
                limit=5,
                output_fields=["metadata"],
            )
            for hit_list in hits:
                for hit in hit_list:
                    entity_id = hit.get("id")
                    distance = hit.get("distance", 0.0)
                    metadata = hit.get("entity", {}).get("metadata", {})
                    # Milvus 距离越近越相似，转成相似度
                    sim = 1.0 / (1.0 + float(distance)) if distance is not None else 0.0
                    if (
                        entity_id is not None
                        and sim >= SEMANTIC_DEDUP_THRESHOLD
                        and metadata.get("_doc_type") == DOC_TYPE_TAG
                    ):
                        deleted_ids.append(str(entity_id))
        except Exception as e:
            logger.debug(f"语义去重检索失败（忽略）: {e}")

        if deleted_ids:
            try:
                client = self._get_client()
                if client is not None:
                    ids_expr = " or ".join(f'id == "{i}"' for i in deleted_ids)
                    client.delete(
                        collection_name=self.collection_name,
                        filter=ids_expr,
                    )
                    logger.info(
                        f"运维经验语义去重清除 {len(deleted_ids)} 条相似旧经验 "
                        f"(alert={alert_type})"
                    )
            except Exception as e:
                logger.warning(f"清除相似经验（语义）失败: {e}")

    def _deposit_to_graph(self, alert_type: str, service: str, summary: str, root_cause: str) -> None:
        """把沉淀的经验同步写入运维知识图谱（告警 -> 经验 -> 服务）。

        复用现有「处理-沉淀」闭环，不新增触发点；图谱写入失败不影响经验库主流程。
        """
        try:
            from app.services.graph_service import get_ops_graph_service
            gs = get_ops_graph_service()
            gs.record_experience(
                alert_type=alert_type or "UnknownAlert",
                service=service or "unknown",
                summary=summary,
                root_cause=root_cause,
            )
        except Exception as e:
            logger.debug(f"经验写入知识图谱失败（忽略）: {e}")

    def _query_by_alert(self, alert_type: str, service: str) -> bool:
        """检查指定告警类型+服务是否已有经验沉淀。"""
        try:
            client = self._get_client()
            if client is None:
                return False
            expr = (
                f'metadata["_doc_type"] == "{DOC_TYPE_TAG}" and '
                f'metadata["_alert_type"] == "{alert_type}" and '
                f'metadata["_service"] == "{service}"'
            )
            result = client.query(
                collection_name=self.collection_name,
                filter=expr,
                output_fields=["id"],
            )
            return len(result) > 0
        except Exception as e:
            logger.warning(f"查询已有经验失败: {e}")
            return False


# 全局单例
ops_experience_service = OpsExperienceService()
