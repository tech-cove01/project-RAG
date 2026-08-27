"""Rerank 重排服务

基于硅基流动（SiliconFlow）的交叉编码器 rerank 模型，对召回结果做精排。

设计：
- 召回（Dense+BM25+RRF）得到 Top-N -> Rerank 交叉编码精排 -> 取 Top-K
- 失败自动降级：rerank 调用异常时返回原顺序，不中断主流程
"""

from typing import Any, Dict, List

import httpx
from loguru import logger

from app.config import config


class RerankService:
    """交叉编码器 Rerank 重排服务"""

    # 硅基流动 rerank 端点与默认模型
    RERANK_URL = "https://api.siliconflow.cn/v1/rerank"
    DEFAULT_MODEL = "Pro/BAAI/bge-reranker-v2-m3"
    # 单次重排的最大文档数（超过则分批或截断，控制开销）
    MAX_DOCS = 30

    def __init__(self) -> None:
        self.api_key = config.siliconflow_api_key
        logger.info(f"Rerank 服务初始化完成, model={self.DEFAULT_MODEL}")

    def rerank(
        self,
        query: str,
        documents: List[str],
        top_k: int | None = None,
        model: str | None = None,
    ) -> List[Dict[str, Any]]:
        """对候选文档按 query 相关性重排。

        Args:
            query: 查询文本
            documents: 候选文档内容列表（已按召回顺序）
            top_k: 返回 top_k 条（默认返回全部按分数降序）

        Returns:
            List[Dict]: [{"index": int, "score": float}] 按相关性降序
            失败时返回空列表（调用方降级）
        """
        if not documents:
            return []
        if not self.api_key:
            logger.warning("Rerank 未配置 API Key，跳过重排")
            return []

        # 控制单次重排的文档数
        docs = documents[: self.MAX_DOCS]

        payload: Dict[str, Any] = {
            "model": model or self.DEFAULT_MODEL,
            "query": query,
            "documents": docs,
            "top_n": top_k or len(docs),
        }

        try:
            resp = httpx.post(
                self.RERANK_URL,
                json=payload,
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=30,
            )
            resp.raise_for_status()
            data = resp.json()
            results = data.get("results", [])
            # results: [{"index": i, "relevance_score": s}]
            return sorted(
                results,
                key=lambda r: r.get("relevance_score", 0.0),
                reverse=True,
            )
        except Exception as e:
            logger.warning(f"Rerank 重排失败，降级为原召回顺序: {e}")
            return []


rerank_service = RerankService()
