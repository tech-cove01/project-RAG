"""知识检索工具 - 从向量数据库中检索相关信息"""

from typing import List, Tuple

from langchain_core.documents import Document
from langchain_core.tools import tool
from loguru import logger

from app.config import config
from app.services.vector_search_service import vector_search_service


@tool(response_format="content_and_artifact")
def retrieve_knowledge(query: str) -> Tuple[str, List[Document]]:
    """从知识库中检索相关信息来回答问题

    当用户的问题涉及专业知识、文档内容或需要参考资料时，使用此工具。

    Args:
        query: 用户的问题或查询

    Returns:
        Tuple[str, List[Document]]: (格式化的上下文文本, 原始文档列表)
    """
    try:
        logger.info(f"知识检索工具被调用: query='{query}'")

        # 用优化链路（Dense+BM25+RRF+Rerank）检索，带相似度分数用于无答案识别
        top_k = config.rag_top_k
        results = vector_search_service.search_similar_documents(query, top_k=top_k)

        # 无答案粗筛：top1 相似度明显过低 → 判定知识库无匹配答案（明显无关的查询直接拦截）
        # 适中分数交给 LLM 语义判断是否拒答（见系统提示词中的"知识库无答案识别"规则）
        no_answer = False
        if not results:
            no_answer = True
        else:
            top1_score = results[0].score or 0.0
            reject_threshold = getattr(config, "rag_reject_threshold", 0.45)
            if top1_score < reject_threshold:
                no_answer = True

        if no_answer:
            logger.warning(f"知识检索未找到足够相关的文档（top1 分数低），判定无答案")
            return (
                "知识库中没有找到与该问题相关的内容，请勿编造答案，应如实告知用户该问题不在当前知识库范围内。",
                [],
            )

        # 把 SearchResult 转成 LangChain Document，score 与来源写入 metadata
        docs: List[Document] = []
        for r in results:
            meta = dict(r.metadata or {})
            meta["_file_name"] = meta.get("_source", "") or meta.get("source", "未知来源")
            meta["_score"] = r.score  # 归一化后的相似度，供 LLM 判断置信度
            docs.append(Document(page_content=r.content, metadata=meta))

        # 格式化文档为上下文（含置信度提示）
        context = format_docs(docs)

        logger.info(f"检索到 {len(docs)} 个相关文档（top1 分数={results[0].score:.3f}）")
        return context, docs

    except Exception as e:
        logger.error(f"知识检索工具调用失败: {e}")
        return f"检索知识时发生错误: {str(e)}", []


def format_docs(docs: List[Document]) -> str:
    """
    格式化文档列表为上下文文本
    
    Args:
        docs: 文档列表
        
    Returns:
        str: 格式化的上下文文本
    """
    formatted_parts = []
    
    for i, doc in enumerate(docs, 1):
        # 提取元数据
        metadata = doc.metadata
        source = metadata.get("_file_name", "未知来源")
        # 置信度分数（检索相似度，供 LLM 判断是否足以支撑回答）
        score = metadata.get("_score", 0.0)
        
        # 提取标题信息 (如果有)
        headers = []
        for key in ["h1", "h2", "h3"]:
            if key in metadata and metadata[key]:
                headers.append(metadata[key])
        
        header_str = " > ".join(headers) if headers else ""
        
        # 构建格式化文本（附置信度，提示 LLM 低置信时谨慎/拒答）
        formatted = f"【参考资料 {i}】"
        if header_str:
            formatted += f"\n标题: {header_str}"
        formatted += f"\n来源: {source}"
        formatted += f"\n相关度: {score:.2f}"
        formatted += f"\n内容:\n{doc.page_content}\n"
        
        formatted_parts.append(formatted)
    
    return "\n".join(formatted_parts)
