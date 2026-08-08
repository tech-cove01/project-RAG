"""向量索引服务模块"""

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger

from app.services.document_splitter_service import document_splitter_service
from app.services.vector_store_manager import vector_store_manager


class IndexingResult:
    """索引结果类"""

    def __init__(self):
        self.success = False
        self.directory_path = ""
        self.total_files = 0
        self.success_count = 0
        self.fail_count = 0
        self.start_time: Optional[datetime] = None
        self.end_time: Optional[datetime] = None
        self.error_message = ""
        self.failed_files: Dict[str, str] = {}

    def increment_success_count(self):
        """增加成功计数"""
        self.success_count += 1

    def increment_fail_count(self):
        """增加失败计数"""
        self.fail_count += 1

    def add_failed_file(self, file_path: str, error: str):
        """添加失败文件"""
        self.failed_files[file_path] = error

    def get_duration_ms(self) -> int:
        """获取耗时（毫秒）"""
        if self.start_time and self.end_time:
            return int((self.end_time - self.start_time).total_seconds() * 1000)
        return 0

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "success": self.success,
            "directory_path": self.directory_path,
            "total_files": self.total_files,
            "success_count": self.success_count,
            "fail_count": self.fail_count,
            "duration_ms": self.get_duration_ms(),
            "error_message": self.error_message,
            "failed_files": self.failed_files,
        }


class VectorIndexService:
    """向量索引服务 - 负责读取文件、生成向量、存储到 Milvus"""

    def __init__(self):
        """初始化向量索引服务"""
        self.upload_path = "./uploads"
        logger.info("向量索引服务初始化完成")

    def index_directory(self, directory_path: Optional[str] = None) -> IndexingResult:
        """
        索引指定目录下的所有文件

        Args:
            directory_path: 目录路径（可选，默认使用配置的上传目录）

        Returns:
            IndexingResult: 索引结果
        """
        result = IndexingResult()
        result.start_time = datetime.now()

        try:
            # 使用指定目录或默认上传目录
            target_path = directory_path if directory_path else self.upload_path
            dir_path = Path(target_path).resolve()

            if not dir_path.exists() or not dir_path.is_dir():
                raise ValueError(f"目录不存在或不是有效目录: {target_path}")

            result.directory_path = str(dir_path)

            # 获取所有支持的文件（txt/md + PDF + 图片）
            files = []
            for ext in ("*.txt", "*.md", "*.markdown", "*.pdf",
                        "*.png", "*.jpg", "*.jpeg", "*.bmp", "*.gif", "*.webp"):
                files.extend(dir_path.glob(ext))
            # 去重（glob 可能重复）并按名称排序保证稳定顺序
            files = sorted(set(files), key=lambda p: p.name)

            if not files:
                logger.warning(f"目录中没有找到支持的文件: {target_path}")
                result.total_files = 0
                result.success = True
                result.end_time = datetime.now()
                return result

            result.total_files = len(files)
            logger.info(f"开始索引目录: {target_path}, 找到 {len(files)} 个文件")

            # 遍历并索引每个文件
            for file_path in files:
                try:
                    self.index_single_file(str(file_path))
                    result.increment_success_count()
                    logger.info(f"✓ 文件索引成功: {file_path.name}")
                except Exception as e:
                    result.increment_fail_count()
                    result.add_failed_file(str(file_path), str(e))
                    logger.error(f"✗ 文件索引失败: {file_path.name}, 错误: {e}")

            result.success = result.fail_count == 0
            result.end_time = datetime.now()

            logger.info(
                f"目录索引完成: 总数={result.total_files}, "
                f"成功={result.success_count}, 失败={result.fail_count}"
            )

            return result

        except Exception as e:
            logger.error(f"索引目录失败: {e}")
            result.success = False
            result.error_message = str(e)
            result.end_time = datetime.now()
            return result

    def index_single_file(self, file_path: str) -> Dict[str, Any]:
        """
        索引单个文件 (使用新的 LangChain 分割器)

        Args:
            file_path: 文件路径

        Returns:
            Dict: 入库统计，包含 cleaned_chunks / split_chunks / inserted /
                  skipped_duplicates / deleted_old

        Raises:
            ValueError: 文件不存在时抛出
            RuntimeError: 索引失败时抛出
        """
        path = Path(file_path).resolve()

        if not path.exists() or not path.is_file():
            raise ValueError(f"文件不存在: {file_path}")

        logger.info(f"开始索引文件: {path}")

        try:
            # 1. 数据清洗（先跑清洗层，输出结构化 chunks）
            from app.services.data_cleaning_service import data_cleaning_service

            cleaned = data_cleaning_service.clean_file(str(path))
            stats = cleaned.cleaning_stats
            logger.info(
                f"数据清洗完成: {path}, chunks={stats.total_chunks}, "
                f"ocr={stats.ocr_used}, low_conf={stats.low_confidence_count}, "
                f"encrypted_skip={stats.encrypted_skipped}"
            )
            # 若清洗过程触发限流等警告但流程继续，记录到日志，不阻断索引
            if stats.low_confidence_count:
                logger.warning(
                    f"清洗存在 {stats.low_confidence_count} 处低置信度内容（含限流警告），"
                    f"已继续后续索引流程"
                )

            # 2. 把清洗结果适配为待分割文本
            content = _assemble_cleaned_text(cleaned)
            if not content.strip():
                logger.warning(f"清洗后内容为空，跳过索引: {file_path}")
                return {
                    "cleaned_chunks": stats.total_chunks,
                    "split_chunks": 0,
                    "inserted": 0,
                    "skipped_duplicates": 0,
                    "deleted_old": 0,
                }

            # 3. 使用新的文档分割器（自动带上内容指纹 _content_hash）
            normalized_path = path.as_posix()
            documents = document_splitter_service.split_document(content, normalized_path)
            logger.info(f"文档分割完成: {file_path} -> {len(documents)} 个分片")

            # 4. 去重入库：同文件旧数据覆盖 + 跨文档内容指纹去重
            result = {
                "cleaned_chunks": stats.total_chunks,
                "split_chunks": len(documents),
                "inserted": 0,
                "skipped_duplicates": 0,
                "deleted_old": 0,
            }
            if documents:
                dedup = vector_store_manager.ingest_documents_with_dedup(documents)
                result.update(dedup)
                logger.info(
                    f"文件索引完成: {file_path}, 写入={dedup['inserted']}, "
                    f"跳过重复={dedup['skipped_duplicates']}, 删除旧数据={dedup['deleted_old']}"
                )
            else:
                logger.warning(f"文件内容为空或无法分割: {file_path}")
            return result

        except Exception as e:
            logger.error(f"索引文件失败: {file_path}, 错误: {e}")
            raise RuntimeError(f"索引文件失败: {e}") from e


def _assemble_cleaned_text(cleaned) -> str:
    """把清洗结果（CleaningResult）拼回待分割文本。

    - text 块：直接拼接正文
    - table 块：拼接 table_md（含 summary 作为上下文提升检索命中）
    - image 块：拼接多模态描述（可能含 [清洗警告] 占位）
    """
    parts: List[str] = []
    for c in cleaned.chunks:
        if c.type == "table":
            if c.table_summary:
                parts.append(c.table_summary)
            if c.table_md:
                parts.append(c.table_md)
        else:
            parts.append(c.content)
    return "\n\n".join(p for p in parts if p and p.strip())


# 全局单例
vector_index_service = VectorIndexService()
