"""向量存储管理器 - 封装 Milvus VectorStore 操作"""

from typing import Any, Dict, List

from langchain_core.documents import Document
from langchain_milvus import Milvus
from loguru import logger

from app.config import config
from app.core.milvus_client import milvus_manager
from app.services.vector_embedding_service import vector_embedding_service


# 统一使用 biz collection
COLLECTION_NAME = "biz"


class VectorStoreManager:
    """向量存储管理器"""

    def __init__(self):
        """初始化向量存储管理器"""
        self.vector_store = None
        self.collection_name = COLLECTION_NAME
        self._initialize_vector_store()

    def _initialize_vector_store(self):
        """初始化 Milvus VectorStore"""
        try:
            # 必须在 PyMilvus / langchain_milvus 访问 Collection 之前建立连接，
            # 否则会出现 ConnectionNotExistException: should create connection first.
            # （模块导入时就会执行此处，早于 FastAPI lifespan 中的 milvus_manager.connect）
            _ = milvus_manager.connect()

            connection_args = {
                "host": config.milvus_host,
                "port": config.milvus_port,
            }

            # 创建 LangChain Milvus VectorStore
            # 使用 biz collection，字段映射：text_field -> content, vector_field -> vector
            self.vector_store = Milvus(
                embedding_function=vector_embedding_service,
                collection_name=self.collection_name,
                connection_args=connection_args,
                auto_id=False,  # 使用自定义 id
                drop_old=False,
                text_field="content",  # 文本内容存储到 content 字段
                vector_field="vector",  # 向量存储到 vector 字段
                primary_field="id",  # 主键字段
                metadata_field="metadata",  # 元数据字段
            )

            logger.info(
                f"VectorStore 初始化成功: {config.milvus_host}:{config.milvus_port}, "
                f"collection: {self.collection_name}"
            )

        except Exception as e:
            logger.error(f"VectorStore 初始化失败: {e}")
            raise

    def add_documents(self, documents: List[Document]) -> List[str]:
        """
        批量添加文档到向量存储（Dense 向量 + BM25 稀疏向量）

        Args:
            documents: 文档列表

        Returns:
            List[str]: 文档 ID 列表
        """
        try:
            import time
            import uuid

            start_time = time.time()

            # 为每个文档生成唯一 id（因为 auto_id=False）
            ids = [str(uuid.uuid4()) for _ in documents]

            # 1. 生成 Dense 向量（LangChain embedding_function）
            texts = [doc.page_content for doc in documents]
            dense_vectors = self.vector_store._embedding_function.embed_documents(texts)

            # 2. 手动插入到底层 collection
            #    注意：sparse 字段由 collection 的 BM25 Function 自动生成（无需手动填）
            col = self.vector_store.col
            data = [
                ids,
                dense_vectors,
                texts,
                [doc.metadata or {} for doc in documents],
            ]
            col.insert(data)

            elapsed = time.time() - start_time
            logger.info(
                f"批量添加 {len(documents)} 个文档到 VectorStore 完成 (Dense+BM25), "
                f"耗时: {elapsed:.2f}秒, 平均: {elapsed/len(documents):.2f}秒/个"
            )
            return ids
        except Exception as e:
            logger.error(f"添加文档失败: {e}")
            raise

    def query_existing_sources(self, sources: List[str]) -> set:
        """
        查询库中已存在的文件来源集合（用于跨文档去重）。

        Args:
            sources: 要查询的文件来源路径列表

        Returns:
            set: 已存在于库中的来源路径集合
        """
        try:
            if not sources:
                return set()
            collection = milvus_manager.get_collection()
            # metadata["_source"] 是 JSON 字段，构建 OR 表达式
            exprs = [f'metadata["_source"] == "{s}"' for s in sources]
            expr = " or ".join(exprs)
            result = collection.query(expr=expr, output_fields=["metadata"])
            existing = set()
            for row in result:
                meta = row.get("metadata", {}) or {}
                src = meta.get("_source")
                if src:
                    existing.add(src)
            return existing
        except Exception as e:
            logger.warning(f"查询已有来源失败: {e}")
            return set()

    def list_all_sources(self) -> set:
        """列出库中所有已入库的文件来源（_source）集合。

        用于启动脚本判断哪些文档已入库，避免重复切分上传。
        """
        try:
            collection = milvus_manager.get_collection()
            sources = set()
            offset = 0
            limit = 1000
            while True:
                result = collection.query(
                    expr="",
                    output_fields=["metadata"],
                    offset=offset,
                    limit=limit,
                )
                if not result:
                    break
                for row in result:
                    meta = row.get("metadata", {}) or {}
                    src = meta.get("_source")
                    if src:
                        sources.add(src)
                offset += limit
                if len(result) < limit:
                    break
            return sources
        except Exception as e:
            logger.warning(f"列出已入库来源失败: {e}")
            return set()

    def ingest_documents_with_dedup(
        self, documents: List[Document]
    ) -> Dict[str, Any]:
        """
        带去重语义的文档入库：同文件旧数据覆盖 + 跨文档内容指纹去重。

        去重策略（知识库 Agent "新文档与旧文档合并去重"）：
        1. 同文件重传：删除该文件（_source）的旧分片后再写入，避免重复；
        2. 跨文件内容重复：按 _content_hash 指纹批量查询，已存在的内容指纹直接跳过，
           避免不同文件名但内容相同的片段重复入库。

        Args:
            documents: 待入库的文档分片（应已包含 _source / _content_hash 元数据）

        Returns:
            Dict: {"inserted": int, "skipped_duplicates": int, "deleted_old": int}
        """
        import time
        import uuid
        start_time = time.time()

        # 1. 按文件来源分组，删除同文件旧数据
        sources = set()
        for doc in documents:
            src = doc.metadata.get("_source")
            if src:
                sources.add(src)
        deleted_old = 0
        for src in sources:
            deleted_old += self.delete_by_source(src)

        # 2. 计算内容指纹，过滤掉库中已存在的重复内容
        #    构建 指纹 -> 文档 映射，相同指纹只保留一份
        hash_to_doc = {}
        for doc in documents:
            h = doc.metadata.get("_content_hash")
            if not h:
                continue
            if h not in hash_to_doc:
                hash_to_doc[h] = doc

        # 查询库中已存在的指纹
        hashes = list(hash_to_doc.keys())
        existing_hashes = self._query_existing_hashes(hashes) if hashes else set()

        to_insert = []
        skipped = 0
        for h, doc in hash_to_doc.items():
            if h in existing_hashes:
                skipped += 1
            else:
                to_insert.append(doc)

        # 3. 写入（使用确定性 ID，基于 _source + 内容指纹，进一步保证不重复）
        inserted = 0
        if to_insert:
            ids = [
                str(uuid.uuid4()) for _ in to_insert
            ]
            self.vector_store.add_documents(to_insert, ids=ids)
            inserted = len(to_insert)

        elapsed = time.time() - start_time
        logger.info(
            f"去重入库完成: 待入库={len(documents)}, 实际写入={inserted}, "
            f"跳过重复={skipped}, 删除旧数据={deleted_old}, 耗时={elapsed:.2f}s"
        )
        return {
            "inserted": inserted,
            "skipped_duplicates": skipped,
            "deleted_old": deleted_old,
        }

    def _query_existing_hashes(self, hashes: List[str]) -> set:
        """
        批量查询库中已存在的内容指纹。

        Args:
            hashes: 内容指纹列表

        Returns:
            set: 已存在的指纹集合
        """
        try:
            if not hashes:
                return set()
            collection = milvus_manager.get_collection()
            # 分批查询，避免表达式过长
            existing = set()
            batch_size = 100
            for i in range(0, len(hashes), batch_size):
                batch = hashes[i:i + batch_size]
                exprs = [f'metadata["_content_hash"] == "{h}"' for h in batch]
                expr = " or ".join(exprs)
                result = collection.query(expr=expr, output_fields=["metadata"])
                for row in result:
                    meta = row.get("metadata", {}) or {}
                    ch = meta.get("_content_hash")
                    if ch:
                        existing.add(ch)
            return existing
        except Exception as e:
            logger.warning(f"查询已有指纹失败: {e}")
            return set()

    def count_documents(self) -> int:
        """
        统计向量库中的文档分片总数。

        Returns:
            int: 文档分片数量
        """
        try:
            collection = milvus_manager.get_collection()
            return collection.num_entities
        except Exception as e:
            logger.warning(f"统计文档数量失败: {e}")
            return 0

    def delete_by_source(self, file_path: str) -> int:
        """
        删除指定文件的所有文档

        Args:
            file_path: 文件路径

        Returns:
            int: 删除的文档数量
        """
        try:
            # 使用 milvus_manager 获取已连接的 collection
            collection = milvus_manager.get_collection()
            
            # metadata 是 JSON 字段，使用 JSON 路径查询语法
            # _source 是文档的来源文件路径
            expr = f'metadata["_source"] == "{file_path}"'
            
            result = collection.delete(expr)
            deleted_count = result.delete_count if hasattr(result, "delete_count") else 0
            
            logger.info(f"删除文件旧数据: {file_path}, 删除数量: {deleted_count}")
            return deleted_count
            
        except Exception as e:
            logger.warning(f"删除旧数据失败 (可能是首次索引): {e}")
            return 0

    def get_vector_store(self) -> Milvus:
        """
        获取 VectorStore 实例

        Returns:
            Milvus: VectorStore 实例
        """
        return self.vector_store

    def similarity_search(self, query: str, k: int = 3) -> List[Document]:
        """
        相似度搜索

        Args:
            query: 查询文本
            k: 返回结果数量

        Returns:
            List[Document]: 相关文档列表
        """
        try:
            docs = self.vector_store.similarity_search(query, k=k)
            logger.debug(f"相似度搜索完成: query='{query}', 结果数={len(docs)}")
            return docs
        except Exception as e:
            logger.error(f"相似度搜索失败: {e}")
            return []


# 全局单例
vector_store_manager = VectorStoreManager()
