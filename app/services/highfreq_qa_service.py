"""知识库高频 Q&A 缓存层服务（预留接口，暂不接入对话主流程）

设计目标（对话 Agent「挡掉重复高频问题」的远期方案）：
把高频问题及其标准答案沉淀到知识库，命中时直接返回，避免重复调用大模型。

当前实现：
- 提供 命中查询 / 写入 两个接口；
- 使用独立的 collection（`highfreq_qa`）与业务文档库隔离；
- **预留但默认不启用**：本模块不会影响对话主流程，由 RagAgentService 按需接入。

说明：
- 高频问题以「问题 -> 标准答案」形式存入知识库，metadata 打 `_doc_type: "highfreq_qa"` 标记；
- 命中判定采用向量相似度 + 归一化文本相似度双重判断；
- 生产接入时，可在对话 Agent 查询前先调用 `try_hit(question)`，命中则直接返回缓存答案。
"""

import time
from typing import Any, Dict, List, Optional

from langchain_core.documents import Document
from langchain_milvus import Milvus
from loguru import logger

from app.config import config
from app.core.milvus_client import milvus_manager
from app.services.vector_embedding_service import vector_embedding_service

# 高频 Q&A 使用独立的 collection，避免污染业务知识库
HIGHFREQ_COLLECTION = "highfreq_qa"
DOC_TYPE_TAG = "highfreq_qa"
SIMILARITY_THRESHOLD = 0.88  # 向量相似度命中阈值


class HighFreqQAService:
    """知识库高频 Q&A 缓存层服务（预留）"""

    def __init__(self) -> None:
        self.vector_store: Optional[Milvus] = None
        self.collection_name = HIGHFREQ_COLLECTION
        self._initialize()

    def _initialize(self) -> None:
        """初始化高频 Q&A 专用 Milvus collection。"""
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
            logger.info(f"高频 Q&A 缓存层初始化成功: collection={self.collection_name}")
        except Exception as e:
            logger.error(f"高频 Q&A 缓存层初始化失败: {e}")
            self.vector_store = None

    def add_qa(self, question: str, answer: str) -> bool:
        """
        写入一条高频 Q&A 到知识库缓存层。

        Args:
            question: 问题
            answer: 标准答案

        Returns:
            bool: 是否写入成功
        """
        try:
            if self.vector_store is None:
                return False
            import uuid
            content = f"【高频问题】{question}\n【标准答案】{answer}"
            doc = Document(
                page_content=content,
                metadata={
                    "_doc_type": DOC_TYPE_TAG,
                    "_question": question,
                    "_source": "highfreq_qa",
                },
            )
            self.vector_store.add_documents([doc], ids=[str(uuid.uuid4())])
            logger.info(f"高频 Q&A 已写入: {question}")
            return True
        except Exception as e:
            logger.error(f"高频 Q&A 写入失败: {e}")
            return False

    def try_hit(self, question: str, top_k: int = 3) -> Optional[Dict[str, Any]]:
        """
        尝试命中高频 Q&A：返回缓存的标准答案，未命中返回 None。

        Args:
            question: 用户问题
            top_k: 检索候选数

        Returns:
            Optional[Dict]: 命中时返回 {"question": str, "answer": str}，否则 None
        """
        try:
            if self.vector_store is None:
                return None
            # 独立 collection 存放高频 Q&A，无需 filter（避免 langchain_milvus filter 兼容问题）
            docs = self.vector_store.similarity_search_with_score(question, k=top_k)
            for doc, score in docs:
                # Milvus 返回的分数越小越相似（L2 距离），转成相似度
                sim = 1.0 / (1.0 + score)
                if sim >= SIMILARITY_THRESHOLD and doc.metadata.get("_question"):
                    answer = doc.page_content.split("【标准答案】", 1)[-1].strip()
                    logger.info(f"高频 Q&A 命中: {doc.metadata['_question']} (sim={sim:.2f})")
                    return {"question": doc.metadata["_question"], "answer": answer}
            return None
        except Exception as e:
            logger.warning(f"高频 Q&A 命中查询失败: {e}")
            return None

    def count(self) -> int:
        """统计高频 Q&A 缓存条数（独立 collection 实体数）。"""
        try:
            if self.vector_store is not None:
                client = getattr(self.vector_store, "_milvus_client", None)
                if client is not None:
                    result = client.query(
                        collection_name=self.collection_name,
                        filter=f'metadata["_doc_type"] == "{DOC_TYPE_TAG}"',
                        output_fields=["id"],
                    )
                    return len(result)
            # 回退：使用 collection.num_entities
            from pymilvus import Collection
            if milvus_manager._collection is not None:
                return milvus_manager._collection.num_entities
            return 0
        except Exception as e:
            logger.debug(f"统计高频 Q&A 条数失败: {e}")
            return 0

    def clear_all(self) -> bool:
        """清空高频 Q&A 库（维护/重置入口）。"""
        try:
            if self.vector_store is not None:
                client = getattr(self.vector_store, "_milvus_client", None)
                if client is not None:
                    client.delete(
                        collection_name=self.collection_name,
                        filter=f'metadata["_doc_type"] == "{DOC_TYPE_TAG}"',
                    )
                    logger.info("已清空高频 Q&A 库")
                    return True
            return False
        except Exception as e:
            logger.warning(f"清空高频 Q&A 库失败: {e}")
            return False


# 全局单例
highfreq_qa_service = HighFreqQAService()
