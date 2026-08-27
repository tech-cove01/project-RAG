"""向量嵌入服务模块 - 基于 LangChain Embeddings 标准接口

支持硅基流动（BAAI/bge-m3，免费）与阿里云 DashScope（text-embedding-v4）两种嵌入服务，
均走 OpenAI 兼容接口。切换 provider 后需重建知识库（不同模型向量空间不同）。
"""

from typing import List

from langchain_core.embeddings import Embeddings
from openai import OpenAI
from loguru import logger

from app.config import config


class OpenAIEmbeddings(Embeddings):
    """通用 OpenAI 兼容 Embedding（支持硅基流动 / DashScope）

    实现 LangChain 标准 Embeddings 接口:
    - embed_documents(texts: List[str]) → List[List[float]]: 批量嵌入文档
    - embed_query(text: str) → List[float]: 嵌入单个查询
    """

    # 嵌入模型单条输入 token 上限（BGE-M3 / text-embedding-v4 均为此值）
    MAX_TOKENS = 8192

    def __init__(
        self,
        api_key: str,
        model: str = "BAAI/bge-m3",
        base_url: str = "https://api.siliconflow.cn/v1",
        dimensions: int = 1024,
    ):
        """
        初始化 OpenAI 兼容 Embeddings

        Args:
            api_key: API Key
            model: 嵌入模型名称
            base_url: OpenAI 兼容 base_url
            dimensions: 向量维度
        """
        if not api_key or api_key == "your-api-key-here":
            raise ValueError("请配置嵌入服务 API Key")
        
        self.client = OpenAI(api_key=api_key, base_url=base_url)
        self.model = model
        self.dimensions = dimensions
        # 仅 DashScope text-embedding-v4 支持 dimensions 参数；BGE-M3 等固定维度不接受
        self._supports_dimensions = "text-embedding" in model or "embedding-v" in model
        
        # 打印初始化信息
        masked_key = self._mask_api_key(api_key)
        logger.info(
            f"Embeddings 初始化完成 - "
            f"模型: {model}, 维度: {dimensions}, base: {base_url}, API Key: {masked_key}"
        )

    @staticmethod
    def _mask_api_key(api_key: str) -> str:
        """掩码 API Key 用于日志"""
        if len(api_key) > 8:
            return f"{api_key[:8]}...{api_key[-4:]}"
        return "***"

    @staticmethod
    def _split_long_text(text: str, max_chars: int = 6000) -> List[str]:
        """按字符数把超长文本拆成多段（预留 token 余量，避免超过 8192 token 上限）。

        BGE-M3 / text-embedding-v4 单条上限 8192 token，约 3-4 字符/token，
        中文约 1 token/字，保守按 6000 字符拆分，确保不超限。
        """
        if len(text) <= max_chars:
            return [text]
        parts = []
        for i in range(0, len(text), max_chars):
            parts.append(text[i:i + max_chars])
        return parts

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        """
        批量嵌入文档列表 (LangChain 标准接口)
        
        Args:
            texts: 文本列表
            
        Returns:
            List[List[float]]: 嵌入向量列表（超长片段自动拆分）
        """
        if not texts:
            return []
        
        try:
            logger.info(f"批量嵌入 {len(texts)} 个文档")
            
            # 先把超长文本拆分成合法片段，记录每个原始 text 对应的片段数
            # 这样返回的向量数 = 拆分后片段数；调用方按 1:1 对应即可（拆分只发生在超长时）
            prepared: List[str] = []
            for t in texts:
                prepared.extend(self._split_long_text(t))
            
            # 分批嵌入：OpenAI 兼容 API 单次批量上限通常为 10
            # 注意：仅 DashScope text-embedding-v4 接受 dimensions 参数；
            # 硅基流动 BGE-M3 固定 1024 维，传 dimensions 会报 400
            batch_size = 10
            embeddings: List[List[float]] = []
            for i in range(0, len(prepared), batch_size):
                batch = prepared[i:i + batch_size]
                kwargs = {"model": self.model, "input": batch, "encoding_format": "float"}
                if self._supports_dimensions:
                    kwargs["dimensions"] = self.dimensions
                response = self.client.embeddings.create(**kwargs)
                embeddings.extend([item.embedding for item in response.data])
            
            logger.debug(f"批量嵌入完成, 片段数={len(embeddings)}, 维度: {len(embeddings[0])}")
            return embeddings
            
        except Exception as e:
            logger.error(f"批量嵌入失败: {e}")
            raise RuntimeError(f"批量嵌入失败: {e}") from e

    def embed_query(self, text: str) -> List[float]:
        """
        嵌入单个查询文本 (LangChain 标准接口)
        
        Args:
            text: 查询文本
            
        Returns:
            List[float]: 嵌入向量
        """
        if not text or not text.strip():
            raise ValueError("查询文本不能为空")
        
        try:
            logger.debug(f"嵌入查询, 长度: {len(text)} 字符")
            
            kwargs = {"model": self.model, "input": text, "encoding_format": "float"}
            if self._supports_dimensions:
                kwargs["dimensions"] = self.dimensions
            response = self.client.embeddings.create(**kwargs)
            
            embedding = response.data[0].embedding
            logger.debug(f"查询嵌入完成, 维度: {len(embedding)}")
            
            return embedding
            
        except Exception as e:
            logger.error(f"查询嵌入失败: {e}")
            raise RuntimeError(f"查询嵌入失败: {e}") from e


def _create_embedding_service() -> OpenAIEmbeddings:
    """根据 embedding_provider 配置选择嵌入服务。

    - siliconflow（默认）：硅基流动 BAAI/bge-m3，免费、1024 维
    - dashscope：阿里云 text-embedding-v4（欠费或不可用时切换）
    """
    provider = str(config.embedding_provider).strip().lower()
    if provider == "dashscope":
        return OpenAIEmbeddings(
            api_key=config.dashscope_api_key,
            model=config.dashscope_embedding_model,
            base_url=config.dashscope_embedding_base_url,
            dimensions=1024,
        )
    # 默认 siliconflow
    return OpenAIEmbeddings(
        api_key=config.siliconflow_api_key,
        model=config.siliconflow_embedding_model,
        base_url=config.siliconflow_base_url,
        dimensions=1024,
    )


# 全局单例
vector_embedding_service = _create_embedding_service()
