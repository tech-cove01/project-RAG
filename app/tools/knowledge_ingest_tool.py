"""知识库入库工具 - 供知识库 Agent 完成「清洗 + 导入 + 合并去重」"""

from pathlib import Path
from typing import Dict, List

from langchain_core.tools import tool
from loguru import logger

from app.services.data_cleaning_service import data_cleaning_service
from app.services.document_splitter_service import document_splitter_service
from app.services.vector_store_manager import vector_store_manager


@tool(response_format="content_and_artifact")
def ingest_document(file_path: str) -> Dict[str, any]:
    """将一份文档加入知识库。

    执行完整链路：数据清洗 -> 文本分割 -> 去重入库（同文件旧数据覆盖、跨文档内容指纹去重）。

    Args:
        file_path: 文档的完整路径（支持 .txt / .md / .markdown / .pdf / .png / .jpg 等）

    Returns:
        Dict: 入库结果，包含清洗、分割、去重、写入的统计信息。
    """
    try:
        path = Path(file_path).resolve()
        if not path.exists() or not path.is_file():
            return {
                "success": False,
                "error": f"文件不存在: {file_path}",
                "file": file_path,
            }

        logger.info(f"[知识库Agent] 开始入库文档: {path}")

        # 1. 数据清洗
        cleaned = data_cleaning_service.clean_file(str(path))
        stats = cleaned.cleaning_stats
        logger.info(
            f"[知识库Agent] 清洗完成: chunks={stats.total_chunks}, "
            f"ocr={stats.ocr_used}, low_conf={stats.low_confidence_count}"
        )

        # 2. 清洗结果拼接为可分割文本
        parts = []
        for c in cleaned.chunks:
            if c.type == "table":
                if c.table_summary:
                    parts.append(c.table_summary)
                if c.table_md:
                    parts.append(c.table_md)
            else:
                parts.append(c.content)
        content = "\n\n".join(p for p in parts if p and p.strip())

        if not content.strip():
            return {
                "success": False,
                "file": file_path,
                "cleaned_chunks": stats.total_chunks,
                "error": "清洗后内容为空，已跳过入库",
            }

        # 3. 文档分割（自动带内容指纹 _content_hash）
        normalized_path = path.as_posix()
        documents = document_splitter_service.split_document(content, normalized_path)
        logger.info(f"[知识库Agent] 分割完成: {len(documents)} 个分片")

        # 4. 去重入库
        result = {"inserted": 0, "skipped_duplicates": 0, "deleted_old": 0}
        if documents:
            result = vector_store_manager.ingest_documents_with_dedup(documents)

        return {
            "success": True,
            "file": path.name,
            "source": normalized_path,
            "cleaning": {
                "total_chunks": stats.total_chunks,
                "ocr_used": stats.ocr_used,
                "low_confidence_count": stats.low_confidence_count,
            },
            "split_chunks": len(documents),
            "inserted": result["inserted"],
            "skipped_duplicates": result["skipped_duplicates"],
            "deleted_old": result["deleted_old"],
            "message": (
                f"文档「{path.name}」入库完成：清洗 {stats.total_chunks} 块，"
                f"写入 {result['inserted']} 个分片，"
                f"跳过重复 {result['skipped_duplicates']}，"
                f"覆盖旧数据 {result['deleted_old']} 条"
            ),
        }
    except Exception as e:
        logger.error(f"[知识库Agent] 入库失败: {file_path}, {e}")
        return {
            "success": False,
            "file": file_path,
            "error": str(e),
        }


@tool
def list_knowledge_base() -> Dict[str, any]:
    """查看当前知识库的整体状态。

    返回知识库中已入库的文档分片总数，用于了解知识库规模。

    Returns:
        Dict: 知识库状态信息。
    """
    try:
        count = vector_store_manager.count_documents()
        return {
            "success": True,
            "total_documents": count,
            "message": f"当前知识库共包含 {count} 个文档分片。",
        }
    except Exception as e:
        logger.error(f"[知识库Agent] 统计知识库失败: {e}")
        return {
            "success": False,
            "error": str(e),
        }


# 知识库 Agent 工具集（清洗/入库 + 检索 + 状态）
KNOWLEDGE_AGENT_TOOLS = (
    ingest_document,
    list_knowledge_base,
)
