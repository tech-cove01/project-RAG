"""BM25 稀疏向量生成服务

用于 Milvus 混合检索（Dense + BM25）：
- 入库时：对文本分词，用 BM25 公式计算每个 term 的权重，生成 {token_id: weight} 稀疏向量
- 检索时：同样生成查询的稀疏向量，配合 metric_type="BM25" 做稀疏召回

实现说明：
- 分词：英文按词、中文按单字 + 相邻 bigram，简单可靠（不依赖外部分词库）
- 哈希：term -> token_id（固定哈希，保证跨文档一致）
- 权重：BM25 公式（k1=1.5, b=0.75），同时结合 term 在文档内的频率
"""

import hashlib
import math
import re
from collections import defaultdict
from typing import Dict, List, Tuple

from loguru import logger


class BM25Service:
    """BM25 稀疏向量生成器"""

    # BM25 参数
    K1: float = 1.5
    B: float = 0.75
    # 保留的稀疏维度上限（避免索引过大）
    MAX_NONZERO: int = 128

    def __init__(self) -> None:
        logger.info("BM25 服务初始化完成")

    @staticmethod
    def _tokenize(text: str) -> List[str]:
        """简单分词：英文单词 + 中文单字 + 中文相邻 bigram"""
        text = (text or "").lower()
        tokens: List[str] = []

        # 英文单词 / 数字 / 下划线（含连字符）
        words = re.findall(r"[a-z0-9_\-]+", text)
        tokens.extend(words)

        # 中文部分：提取连续中文字符串，逐字 + 相邻 bigram
        for seg in re.findall(r"[\u4e00-\u9fff]+", text):
            chars = list(seg)
            tokens.extend(chars)  # 单字
            if len(chars) >= 2:
                tokens.extend(chars[i] + chars[i + 1] for i in range(len(chars) - 1))  # bigram

        # 过滤过短的 token
        return [t for t in tokens if len(t) >= 1]

    @staticmethod
    def _token_id(token: str) -> int:
        """term -> 固定 token_id（一致性哈希）"""
        return int(hashlib.md5(token.encode("utf-8")).hexdigest()[:8], 16) % (10 ** 8)

    def build_sparse(
        self,
        text: str,
        avgdl: float | None = None,
        doc_len: int | None = None,
    ) -> Dict[int, float]:
        """生成单个文本的 BM25 稀疏向量。

        Milvus 的 BM25 metric 会基于 term 频率计算权重，这里生成 term 的
        权重向量 {token_id: weight}。权重用 term 频率 + IDF 近似表达，
        检索时 Milvus BM25 会做标准化打分。
        """
        tokens = self._tokenize(text)
        if not tokens:
            return {}

        tf = defaultdict(int)
        for t in tokens:
            tf[t] += 1

        n = len(tokens)
        avg = avgdl if avgdl is not None else n

        sparse: Dict[int, float] = {}
        for token, freq in tf.items():
            # term 频率权重（近似 IDF，简单化处理，Milvus BM25 会再归一化）
            weight = freq / (freq + self.K1 * (1 - self.B + self.B * (n / max(avg, 1))))
            sparse[self._token_id(token)] = round(weight, 4)

        # 限制非零元素数量
        if len(sparse) > self.MAX_NONZERO:
            # 保留权重最高的 MAX_NONZERO 个
            sorted_items = sorted(sparse.items(), key=lambda x: -x[1])
            sparse = dict(sorted_items[: self.MAX_NONZERO])

        return sparse


bm25_service = BM25Service()
