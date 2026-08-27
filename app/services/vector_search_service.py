"""向量检索服务模块"""

from typing import Any, Dict, List

from loguru import logger
from pymilvus import Collection

from app.core.milvus_client import milvus_manager
from app.services.vector_embedding_service import vector_embedding_service


class SearchResult:
    """搜索结果类"""

    def __init__(
        self,
        id: str,
        content: str,
        score: float,
        metadata: Dict[str, Any],
    ):
        self.id = id
        self.content = content
        self.score = score
        self.metadata = metadata

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "id": self.id,
            "content": self.content,
            "score": self.score,
            "metadata": self.metadata,
        }


class VectorSearchService:
    """向量检索服务 - 负责从 Milvus 中搜索相似向量"""

    def __init__(self):
        """初始化向量检索服务"""
        logger.info("向量检索服务初始化完成")

    def search_similar_documents(self, query: str, top_k: int = 3) -> List[SearchResult]:
        """
        搜索相似文档

        Args:
            query: 查询文本
            top_k: 返回最相似的K个结果

        Returns:
            List[SearchResult]: 搜索结果列表

        Raises:
            RuntimeError: 搜索失败时抛出
        """
        try:
            logger.info(f"开始混合检索, 查询: {query}, topK: {top_k}")

            # 1. 将查询文本向量化
            query_vector = vector_embedding_service.embed_query(query)

            # 2. 获取 collection
            collection: Collection = milvus_manager.get_collection()

            # 3. Dense 检索（向量召回）
            dense_params = {
                "metric_type": "L2",
                "params": {"nprobe": 10},
            }
            dense_hits = collection.search(
                data=[query_vector],
                anns_field="vector",
                param=dense_params,
                limit=top_k * 4,  # 召回更多供 RRF 融合
                output_fields=["id", "content", "metadata"],
            )

            # 4. BM25 稀疏检索（关键词召回，BM25 Function 自动对查询文本做 tokenize）
            sparse_hits: List[Any] = []
            try:
                sparse_params = {
                    "metric_type": "BM25",
                    "params": {},
                }
                sparse_hits = collection.search(
                    data=[query],  # BM25 Function 直接接受查询文本
                    anns_field="sparse",
                    param=sparse_params,
                    limit=top_k * 4,
                    output_fields=["id", "content", "metadata"],
                )
            except Exception as e:
                # BM25 检索失败降级为纯 Dense，不中断主流程
                logger.warning(f"BM25 稀疏检索失败，降级为纯向量检索: {e}")

            # 5. RRF 融合排序（Reciprocal Rank Fusion）
            #    将 Dense 和 BM25 的排名按 RRF 公式融合：score = sum(1/(k+rank))
            k = 60
            rrf_scores: Dict[str, float] = {}

            def _collect(hits: List[Any], weight: float) -> None:
                for rank, hitset in enumerate(hits, start=1):
                    for hit in hitset:
                        hid = hit.entity.get("id")
                        if hid is None:
                            continue
                        rrf_scores[hid] = rrf_scores.get(hid, 0.0) + weight / (k + rank)

            _collect(dense_hits, 1.0)
            if sparse_hits:
                _collect(sparse_hits, 1.0)

            # 6. 构建结果（保留 content/metadata）
            detail_map: Dict[str, SearchResult] = {}
            for hitset in dense_hits:
                for hit in hitset:
                    hid = hit.entity.get("id")
                    if hid is None:
                        continue
                    distance = hit.distance if hit.distance is not None else 0.0
                    sim = 1.0 / (1.0 + distance)
                    detail_map[hid] = SearchResult(
                        id=hid,
                        content=hit.entity.get("content", ""),
                        score=sim,
                        metadata=hit.entity.get("metadata", {}),
                    )
            if sparse_hits:
                for hitset in sparse_hits:
                    for hit in hitset:
                        hid = hit.entity.get("id")
                        if hid is None:
                            continue
                        if hid not in detail_map:
                            detail_map[hid] = SearchResult(
                                id=hid,
                                content=hit.entity.get("content", ""),
                                score=1.0 / (1.0 + (hit.distance or 0.0)),
                                metadata=hit.entity.get("metadata", {}),
                            )

            # 按 RRF 分数降序取候选（多取一些供 Rerank 精排）
            rrf_candidates = sorted(rrf_scores, key=lambda x: -rrf_scores[x])[: max(top_k * 3, 5)]
            candidate_results = [detail_map[hid] for hid in rrf_candidates if hid in detail_map]

            # Rerank 精排：对候选做交叉编码重排，取 top_k
            search_results = self._apply_rerank(query, candidate_results, top_k)

            logger.info(f"混合检索完成, 候选={len(rrf_candidates)}, Rerank后返回={len(search_results)}")
            return search_results

        except Exception as e:
            logger.error(f"搜索相似文档失败: {e}")
            raise RuntimeError(f"搜索失败: {e}") from e

    def _apply_rerank(
        self,
        query: str,
        candidates: List[SearchResult],
        top_k: int,
    ) -> List[SearchResult]:
        """对召回候选做 Rerank 交叉编码精排，失败降级为原顺序。

        Args:
            query: 查询文本
            candidates: RRF 融合后的候选结果（已排序）
            top_k: 返回条数
        """
        if not candidates:
            return []
        if len(candidates) <= top_k:
            return candidates[:top_k]

        from app.services.rerank_service import rerank_service

        docs = [c.content for c in candidates]
        reranked = rerank_service.rerank(query, docs, top_k=top_k)

        # Rerank 失败（空列表）或返回数量不足时，降级为原 RRF 顺序
        if not reranked or len(reranked) == 0:
            logger.warning("Rerank 无结果，降级为 RRF 原顺序")
            return candidates[:top_k]

        # 按 Rerank 分数重新排列候选
        ordered: List[SearchResult] = []
        seen = set()
        for item in reranked:
            idx = item.get("index", -1)
            if 0 <= idx < len(candidates) and idx not in seen:
                ordered.append(candidates[idx])
                seen.add(idx)
        # 补全 Rerank 未返回的候选
        for i, c in enumerate(candidates):
            if i not in seen:
                ordered.append(c)
        return ordered[:top_k]


# 全局单例
vector_search_service = VectorSearchService()
