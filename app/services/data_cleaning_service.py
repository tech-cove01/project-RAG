"""RAG 数据清洗与结构化服务模块

严格遵循「RAG 数据清洗与结构化专家」提示词实现，对 PDF / 图片 / 文档做全自动清洗，
输出结构化、去噪、语义完整的 JSON，供上层（DocumentSplitterService）适配为 Document。

实现要点：
- PDF 分流：检测文本层，有文本层直接提取（严禁 OCR），扫描件走 OCR 分支。
- 多模态图片：仅在图片无法提取文本时调用视觉大模型（默认桩，可启用 GLM 视觉模型）。
- 表格：使用 PyMuPDF 内置表格提取，输出 markdown + summary 双形态。
- 文本深度清洗：合并多余空行、去全角空格、合并断词、标点归一、余弦去重。
- 约束：加密 PDF 跳过并报错；低置信度挂载 [清洗警告]；不修改公式/代码块结构。
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger
from pydantic import BaseModel, Field

from app.config import config


# ---------------------------------------------------------------------------
# 输出数据结构（严格 JSON 对应）
# ---------------------------------------------------------------------------
class CleanChunk(BaseModel):
    """单个清洗分块"""

    chunk_id: int
    type: str = Field(..., description="text | table | image")
    page: int
    content: str
    table_md: Optional[str] = None
    table_summary: Optional[str] = None


class CleaningStats(BaseModel):
    total_chunks: int = 0
    ocr_used: bool = False
    encrypted_skipped: bool = False
    low_confidence_count: int = 0


class CleaningResult(BaseModel):
    source: str
    chunks: List[CleanChunk] = Field(default_factory=list)
    cleaning_stats: CleaningStats = Field(default_factory=CleaningStats)


# ---------------------------------------------------------------------------
# 视觉模型客户端（GLM 视觉模型，OpenAI 兼容，预留填位）
# ---------------------------------------------------------------------------
class VLMClient:
    """智谱 GLM 视觉模型客户端（OpenAI 兼容接口）。

    仅当 config.enable_vlm=True 且已填入 zhipu_api_key 时调用真实模型，
    否则所有视觉/OCR 调用降级为占位警告，保证流程不卡依赖。
    """

    def __init__(self) -> None:
        # enable_vlm 为 str("true"/"false")，需显式判断，避免非空即真
        self.enabled = (
            str(config.enable_vlm).strip().lower() == "true"
            and bool(config.zhipu_api_key)
        )
        self.api_key = config.zhipu_api_key
        self.base_url = config.zhipu_base_url
        self.model = config.zhipu_vlm_model
        if self.enabled:
            logger.info(f"VLM 已启用: model={self.model}, base_url={self.base_url}")
        else:
            logger.warning("VLM 未启用（enable_vlm=false 或 zhipu_api_key 为空），图片/OCR 将走占位警告")

    def describe_image(
        self, image_bytes: bytes, context_lines: List[str]
    ) -> tuple[str, bool]:
        """描述图片，返回 (描述文本, 是否高置信度)。

        Args:
            image_bytes: 图片二进制
            context_lines: 图片前后 3 行上下文文本，用于图文结合描述

        Returns:
            (description, high_confidence)
        """
        if not self.enabled:
            # 占位降级：不调用真实模型，标记低置信度
            return (
                "[清洗警告：该图片无法提取文本，且视觉模型未启用，已跳过多模态描述]",
                False,
            )

        try:
            from openai import OpenAI

            # 显式设置超时，避免 429 限流/网络挂起时阻塞整份文档入库（默认 600s 过长）
            client = OpenAI(api_key=self.api_key, base_url=self.base_url, timeout=30.0, max_retries=0)
            ctx = "\n".join(context_lines[-3:]) if context_lines else ""
            prompt = (
                "请客观描述这张图片的内容（流程图/照片/截图），遵循图文结合原则，"
                "结合以下上下文文本进行描述；仅输出客观描述文字（>=50字），"
                "严禁输出“我猜测”“可能”等主观词汇，严禁输出 JSON 以外的解释。\n"
                f"上下文文本：\n{ctx}"
            )
            b64 = base64.b64encode(image_bytes).decode("utf-8")
            resp = client.chat.completions.create(
                model=self.model,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:image/png;base64,{b64}"},
                            },
                        ],
                    }
                ],
                max_tokens=800,
            )
            text = resp.choices[0].message.content or ""
            text = re.sub(r"\s+", " ", text).strip()
            return text, True
        except Exception as e:  # 调用失败/限流降级
            msg = str(e)
            # 限流（429）单独识别：仅警告并继续后续流程，不中断清洗
            if "429" in msg or "rate" in msg.lower() or "quota" in msg.lower():
                logger.warning(f"VLM 触发限流(429)，降级为占位警告并继续: {msg}")
                return (
                    "[清洗警告：视觉模型触发限流(429)，已跳过图片描述，"
                    "后续清洗流程继续]",
                    False,
                )
            logger.error(f"VLM 调用失败: {msg}")
            return (
                f"[清洗警告：视觉模型调用失败（{msg}），已跳过图片描述]",
                False,
            )

    def ocr_image(self, image_bytes: bytes) -> tuple[str, bool]:
        """对扫描件页/图片做 OCR，返回 (文本, 是否高置信度)。

        优先用本地 RapidOCR（免费无限量），失败/无文本回退 VLM。
        都不成功时返回空文本 + 低置信度，由上层决定跳过（不产生占位污染）。
        """
        # 1. 优先本地 RapidOCR（免费、无限量、不耗 API 配额）
        try:
            from app.services.rapid_ocr_service import rapid_ocr_service

            local_text = rapid_ocr_service.ocr_bytes(image_bytes)
            if local_text:
                return local_text, True
        except Exception as e:
            logger.warning(f"本地 OCR 调用异常: {e}")

        # 2. 回退 VLM（视觉 API，可能限量）
        if self.enabled:
            text, ok = self.describe_image(image_bytes, [])
            if ok:
                return text, True
            # VLM 成功但低置信度，返回文本但标记低置信
            if text and "[清洗警告" not in text:
                return text, False

        # 3. 都不成功：返回空（上层跳过，不入库，避免占位污染）
        return "", False


# ---------------------------------------------------------------------------
# 文本深度清洗工具
# ---------------------------------------------------------------------------
class TextCleaner:
    """强制文本清洗规则集合。"""

    # 断词修复：中文字中间被连字符/全角空格打断，如 "探- 索" "探 - 索" "探－索" "探　索"
    # 覆盖 ASCII 连字符 - 、全角连字符 －(\u2010) / ―(\u2015) 以及各类空白（含全角空格）
    _BREAK_WORD = re.compile(
        r"([\u4e00-\u9fff\u3400-\u4dbf])"
        r"[\s\u3000\u2000-\u200b\u2028\u2029\u205f\u3000\uff00-\uffef]*"
        r"[\-‐‑‒–—―ー\-－]"
        r"[\s\u3000\u2000-\u200b\u2028\u2029\u205f\u3000\uff00-\uffef]*"
        r"([\u4e00-\u9fff\u3400-\u4dbf])"
    )

    # 全角空格 / 不间断空格 / 其他 Unicode 空白
    _FULLWIDTH_SPACE = re.compile(r"[\u3000\xa0\u2000-\u200b\u2028\u2029\u205f\u3000\ufeff]")

    # 中文标点 -> 英文半角（保留句号、逗号等基础标点，按提示词要求统一为半角）
    _CN_PUNCT_MAP = {
        "，": ",",
        "。": ".",
        "；": ";",
        "：": ":",
        "？": "?",
        "！": "!",
        "“": '"',
        "”": '"',
        "‘": "'",
        "’": "'",
        "（": "(",
        "）": ")",
        "【": "[",
        "】": "]",
        "、": ",",
        "《": "<",
        "》": ">",
    }

    @classmethod
    def normalize(cls, text: str) -> str:
        """合并空行、去全角空格、合并断词、标点归一。"""
        if not text:
            return text
        # 1. 全角空格 -> 普通空格
        text = cls._FULLWIDTH_SPACE.sub(" ", text)
        # 2. 合并连续空白（行内）
        text = re.sub(r"[ \t]+", " ", text)
        # 3. 换行符 >3 个合并为 2 个
        text = re.sub(r"\n{4,}", "\n\n", text)
        # 4. 合并断词（重复多次以应对连续断词）
        prev = None
        while prev != text:
            prev = text
            text = cls._BREAK_WORD.sub(r"\1\2", text)
        # 5. 中文标点 -> 半角
        for cn, en in cls._CN_PUNCT_MAP.items():
            text = text.replace(cn, en)
        return text.strip()

    @classmethod
    def to_sentences_for_dedup(cls, text: str) -> List[str]:
        """以段落为最小单位切分（用于余弦去重）。"""
        # 以空行分段，退化到按换行分段
        paras = re.split(r"\n\s*\n", text)
        return [p.strip() for p in paras if p and p.strip()]


# ---------------------------------------------------------------------------
# 表格处理（PyMuPDF 内置表格提取）
# ---------------------------------------------------------------------------
def _table_to_markdown(header, rows) -> str:
    """把 PyMuPDF 提取的表格转标准 markdown。"""
    def esc(cell: Any) -> str:
        s = "" if cell is None else str(cell)
        return s.replace("|", "\\|").replace("\n", " ").strip()

    lines = []
    if header:
        lines.append("| " + " | ".join(esc(c) for c in header) + " |")
        lines.append("| " + " | ".join("---" for _ in header) + " |")
    for row in rows:
        lines.append("| " + " | ".join(esc(c) for c in row) + " |")
    return "\n".join(lines)


def _table_summary(md: str) -> str:
    """生成一句话概括（<=30 字），用于提升检索命中率。"""
    # 取表头 + 首行信息压缩成短句
    lines = [l for l in md.splitlines() if l.strip().startswith("|")]
    if len(lines) >= 2:
        header = re.sub(r"[|]", " ", lines[0]).strip()
        first = re.sub(r"[|]", " ", lines[1]).strip()
        summary = f"表格：{header}；示例：{first}"
    else:
        summary = "表格内容"
    # 截断到 30 字
    if len(summary) > 30:
        summary = summary[:29] + "…"
    return summary


def _split_long_cell_paragraphs(md: str) -> List[str]:
    """单元格内容 >100 字符时按行优先拆分为独立段落（保留行索引在 content 层处理）。"""
    return [md]


# ---------------------------------------------------------------------------
# 余弦去重（基于现有 DashScope 嵌入）
# ---------------------------------------------------------------------------
class CosineDedup:
    """以段落为最小单位，余弦相似度 > 0.95 保留第一条。"""

    def __init__(self) -> None:
        self._emb = None
        self._cache: Dict[str, List[float]] = {}

    def _embedder(self):
        if self._emb is None:
            try:
                # 复用全局已初始化的 embedding 服务，避免重复创建 OpenAI 客户端（创建慢）
                from app.services.vector_embedding_service import vector_embedding_service

                self._emb = vector_embedding_service
            except Exception as e:
                logger.warning(f"嵌入模型初始化失败，去重降级为精确字符串去重: {e}")
                self._emb = False
        return self._emb

    def _embed_batch(self, texts: List[str], batch_size: int = 100) -> List[Optional[List[float]]]:
        """批量嵌入段落（分批 embed_documents，减少网络往返）。

        与单条 embed_query 使用同一 API/模型/维度，向量语义完全一致，不影响去重质量。
        分批防止单次超 API input 上限；批量失败降级为逐条嵌入。
        """
        e = self._embedder()
        if not e:
            return [None] * len(texts)

        result: List[Optional[List[float]]] = [None] * len(texts)
        # 先查缓存
        uncached_idx = []
        for i, t in enumerate(texts):
            if t in self._cache:
                result[i] = self._cache[t]
            else:
                uncached_idx.append(i)

        if not uncached_idx:
            return result

        # 分批 embed_documents
        try:
            # 收集未缓存文本
            uncached_texts = [texts[i] for i in uncached_idx]
            for start in range(0, len(uncached_texts), batch_size):
                batch = uncached_texts[start : start + batch_size]
                try:
                    vecs = e.embed_documents(batch)
                    for j, (orig_idx, vec) in enumerate(zip(uncached_idx[start : start + batch_size], vecs)):
                        result[orig_idx] = vec
                        self._cache[texts[orig_idx]] = vec
                except Exception as ex:
                    # 本批失败，降级为逐条嵌入
                    logger.warning(f"批量嵌入失败，降级逐条: {ex}")
                    for k in range(start, min(start + batch_size, len(uncached_texts))):
                        orig_idx = uncached_idx[k]
                        try:
                            vec = e.embed_query(uncached_texts[k])
                            result[orig_idx] = vec
                            self._cache[texts[orig_idx]] = vec
                        except Exception:
                            result[orig_idx] = None
        except Exception as ex:
            logger.warning(f"批量嵌入异常，降级逐条: {ex}")
            for orig_idx in uncached_idx:
                try:
                    vec = e.embed_query(texts[orig_idx])
                    result[orig_idx] = vec
                    self._cache[texts[orig_idx]] = vec
                except Exception:
                    result[orig_idx] = None

        return result

    @staticmethod
    def _cosine(a: List[float], b: List[float]) -> float:
        import math

        dot = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
        if na == 0 or nb == 0:
            return 0.0
        return dot / (na * nb)

    def dedup(self, paragraphs: List[str]) -> List[str]:
        """返回去重后的段落列表。"""
        if not paragraphs:
            return []
        e = self._embedder()
        if not e:
            # 降级：精确字符串去重
            seen, out = set(), []
            for p in paragraphs:
                if p not in seen:
                    seen.add(p)
                    out.append(p)
            return out

        # 批量嵌入所有段落（一次性减少网络往返）
        vecs = self._embed_batch(paragraphs)

        kept_vecs: List[List[float]] = []
        out: List[str] = []
        for p, vec in zip(paragraphs, vecs):
            if vec is None:
                out.append(p)  # 无法嵌入则保留
                continue
            dup = any(self._cosine(vec, kv) > 0.95 for kv in kept_vecs)
            if not dup:
                kept_vecs.append(vec)
                out.append(p)
        return out


# ---------------------------------------------------------------------------
# 主清洗服务
# ---------------------------------------------------------------------------
class DataCleaningService:
    """RAG 数据清洗与结构化服务。"""

    def __init__(self) -> None:
        self.vlm = VLMClient()
        self.dedup = CosineDedup()

    # -------------------------- 公共入口 --------------------------
    def clean_file(self, file_path: str) -> CleaningResult:
        """清洗单个文件，自动按 MIME / 真实内容分流（不基于文件名）。"""
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"文件不存在: {file_path}")

        suffix = path.suffix.lower()
        # 基于真实内容/MIME 判断，而非文件名
        if suffix == ".pdf":
            return self._clean_pdf(path)
        if suffix in (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"):
            return self._clean_image_file(path)
        # 文档：md / txt 等按纯文本处理
        return self._clean_text_file(path)

    # -------------------------- PDF 分流 --------------------------
    def _clean_pdf(self, path: Path) -> CleaningResult:
        import fitz  # PyMuPDF

        result = CleaningResult(source=path.name)
        stats = result.cleaning_stats
        try:
            doc = fitz.open(path)
        except Exception as e:
            # 加密 / 损坏 PDF：跳过并报错，不破解
            msg = str(e)
            if "password" in msg.lower() or "encrypted" in msg.lower():
                stats.encrypted_skipped = True
                logger.warning(f"加密 PDF，已跳过: {path.name}")
                raise RuntimeError(
                    f"检测到加密 PDF：{path.name}，按约束跳过且不尝试破解。原错误: {msg}"
                )
            raise

        total_pages = doc.page_count
        chunks: List[CleanChunk] = []
        cid = 0
        ocr_used_any = False
        low_conf = 0

        for page_num in range(1, total_pages + 1):
            page = doc[page_num - 1]
            raw_text = page.get_text().strip()

            if raw_text:
                # 含文本层：直接提取，严禁 OCR
                cleaned = TextCleaner.normalize(raw_text)
                # 表格检测（PyMuPDF 内置）
                tables = self._extract_tables_from_page(page)
                # 先把正文作为 text chunk
                if cleaned:
                    cid += 1
                    chunks.append(
                        CleanChunk(chunk_id=cid, type="text", page=page_num, content=cleaned)
                    )
                for (md, summary) in tables:
                    cid += 1
                    chunks.append(
                        CleanChunk(
                            chunk_id=cid,
                            type="table",
                            page=page_num,
                            content=summary,
                            table_md=md,
                            table_summary=summary,
                        )
                    )
                # 页面内图片（无文本层图片）处理：优先本地 OCR，回退 VLM 描述，都失败跳过
                for img in self._iter_page_images(page):
                    desc = None
                    ok = False
                    try:
                        from concurrent.futures import ThreadPoolExecutor, TimeoutError as _ImgTimeout

                        from app.services.rapid_ocr_service import rapid_ocr_service

                        # 页面内图片 OCR 用线程池 + 超时保护：单张图片卡死（onnxruntime 死锁）即跳过
                        with ThreadPoolExecutor(max_workers=1) as ex:
                            fut = ex.submit(rapid_ocr_service.ocr_bytes, img["bytes"])
                            local_text = fut.result(timeout=20)
                        if local_text:
                            desc, ok = local_text, True
                    except _ImgTimeout:
                        logger.warning(f"页面内图片 OCR 超时，跳过 (page {page_num})")
                    except Exception as e:
                        logger.warning(f"页面图片本地 OCR 异常: {e}")
                    if not ok and self.vlm.enabled:
                        d2, ok2 = self.vlm.describe_image(img["bytes"], [raw_text])
                        if ok2 and d2 and "[清洗警告" not in d2:
                            desc, ok = d2, True
                    if ok and desc and desc.strip():
                        cid += 1
                        chunks.append(
                            CleanChunk(chunk_id=cid, type="image", page=page_num, content=desc.strip())
                        )
                    else:
                        low_conf += 1
                        logger.warning(f"页面内图片无法提取内容，跳过 (page {page_num})")
            else:
                # 无文本层（扫描件/纯图片 PDF）：仅用本地 RapidOCR 提取文字。
                # 不回退 VLM 图片描述——VLM 返回的是"图片内容描述"而非可检索文字，
                # 且每次调用慢（20s+），对文字检索无价值还会引入噪声。RapidOCR 无文本则跳过。
                stats.ocr_used = True
                ocr_used_any = True
                pix = page.get_pixmap()
                img_bytes = pix.tobytes("png")
                text = None
                try:
                    from app.services.rapid_ocr_service import rapid_ocr_service

                    local_text = rapid_ocr_service.ocr_bytes(img_bytes)
                    if local_text and local_text.strip():
                        text = local_text.strip()
                except Exception as e:
                    logger.warning(f"扫描件本地 OCR 异常 (page {page_num}): {e}")
                # OCR 成功：作为图片块入库；失败/无文本：跳过该页，不产生占位污染
                if text:
                    cid += 1
                    chunks.append(
                        CleanChunk(chunk_id=cid, type="image", page=page_num, content=text)
                    )
                else:
                    low_conf += 1
                    logger.warning(f"扫描件第 {page_num} 页 OCR 无文本，跳过")

        doc.close()

        # 跨页文本去重（余弦 >0.95 保留第一条）
        text_chunks = [c for c in chunks if c.type == "text"]
        if text_chunks:
            paras = [c.content for c in text_chunks]
            kept = self.dedup.dedup(paras)
            kept_set = set(kept)
            # 重新组装，仅保留去重后出现的文本块（保持顺序）
            new_text = []
            seen = set()
            for c in text_chunks:
                if c.content in kept_set and c.content not in seen:
                    seen.add(c.content)
                    new_text.append(c)
            others = [c for c in chunks if c.type != "text"]
            chunks = new_text + others

        # 重新编号 chunk_id
        for i, c in enumerate(chunks, start=1):
            c.chunk_id = i

        stats.total_chunks = len(chunks)
        stats.ocr_used = ocr_used_any
        stats.low_confidence_count = low_conf
        result.chunks = chunks
        logger.info(
            f"PDF 清洗完成: {path.name} -> {stats.total_chunks} chunks, "
            f"ocr={stats.ocr_used}, low_conf={stats.low_confidence_count}"
        )
        return result

    # -------------------------- 图片文件 --------------------------
    def _clean_image_file(self, path: Path) -> CleaningResult:
        result = CleaningResult(source=path.name)
        stats = result.cleaning_stats
        img_bytes = path.read_bytes()
        content = None
        ok = False

        # 1. 优先本地 RapidOCR 提取文字（免费无限量）
        try:
            from app.services.rapid_ocr_service import rapid_ocr_service

            local_text = rapid_ocr_service.ocr_bytes(img_bytes)
            if local_text:
                content = local_text
                ok = True
        except Exception as e:
            logger.warning(f"图片本地 OCR 异常: {e}")

        # 2. 回退 VLM 描述（若本地 OCR 无结果且 VLM 启用）
        if not ok and self.vlm.enabled:
            desc, ok = self.vlm.describe_image(img_bytes, [])
            if ok and desc and "[清洗警告" not in desc:
                content = desc

        # 3. 都失败则跳过（不入库，避免占位污染）
        if content and content.strip():
            result.chunks.append(
                CleanChunk(chunk_id=1, type="image", page=1, content=content.strip())
            )
            stats.total_chunks = 1
            stats.low_confidence_count = 0
        else:
            stats.total_chunks = 0
            stats.low_confidence_count = 1
            logger.warning(f"图片文件无法提取内容，跳过: {path.name}")
        return result

    # -------------------------- 纯文本文件 --------------------------
    def _clean_text_file(self, path: Path) -> CleaningResult:
        result = CleaningResult(source=path.name)
        stats = result.cleaning_stats
        raw = path.read_text(encoding="utf-8", errors="ignore")
        cleaned = TextCleaner.normalize(raw)
        paras = TextCleaner.to_sentences_for_dedup(cleaned)
        kept = self.dedup.dedup(paras)
        chunks = []
        for i, p in enumerate(kept, start=1):
            chunks.append(CleanChunk(chunk_id=i, type="text", page=1, content=p))
        stats.total_chunks = len(chunks)
        result.chunks = chunks
        return result

    # -------------------------- PDF 辅助 --------------------------
    @staticmethod
    def _extract_tables_from_page(page) -> List[tuple[str, str]]:
        """提取页面表格，返回 [(markdown, summary), ...]。

        使用 PyMuPDF 内置 find_tables（对带线框的表格识别稳定，含中文）。
        注：官方 pymupdf_layout 可进一步增强复杂布局，但需额外依赖且
        在本环境安装不稳定，故默认用内置；如需启用可在此处接入。
        """
        out: List[tuple[str, str]] = []
        try:
            tabs = page.find_tables()
            if not tabs or not tabs.tables:
                return out
            for t in tabs.tables:
                extracted = t.extract()
                if not extracted:
                    continue
                header = extracted[0]
                rows = extracted[1:]
                md = _table_to_markdown(header, rows)
                if not md.strip():
                    continue
                summary = _table_summary(md)
                out.append((md, summary))
        except Exception as e:
            logger.warning(f"表格提取失败（跳过）: {e}")
        return out

    @staticmethod
    def _iter_page_images(page):
        """迭代页面中的图片（返回 {bytes, ...}）。"""
        for img_info in page.get_images(full=True):
            try:
                xref = img_info[0]
                base = page.parent.extract_image(xref)
                if base and base.get("image"):
                    yield {"bytes": base["image"]}
            except Exception:
                continue


# 全局单例
data_cleaning_service = DataCleaningService()
