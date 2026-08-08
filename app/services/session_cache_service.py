"""会话级语义缓存服务

把 RagAgentService 原先「进程内字典」的会话缓存升级为「Redis 分布式语义缓存」，
并补充缓存命中率可观测。

设计要点：
1. **语义匹配**：归一化（去空白/小写/去标点）+ 精确匹配 + 相似度 >= 0.9 近似命中，
   命中后直接返回缓存答案，跳过大模型调用。
2. **分布式持久化**：缓存写入 Redis（key 前缀 + 会话 + 归一化问题），服务重启/多实例不丢。
3. **优雅降级**：Redis 不可用时自动回退到进程内字典，保证功能可用。
4. **可观测**：维护命中/未命中/写缓存计数器，估算 Token 节省（相对无缓存基线）。

层级设计：
- 全局高频 Q&A 库（Milvus highfreq_qa） -> 会话级语义缓存（Redis/内存） -> 大模型
- 本服务实现第二层；第一层由 highfreq_qa_service 提供，接入见 rag_agent_service.query。
"""

import difflib
import re
import threading
import time
from typing import Dict, Optional

from loguru import logger

from app.config import config
from app.core.redis_client import redis_client_manager

# 估算每个 token 的平均字节数（中文约 1.5-2 字/token，这里保守取字符数/2 作为 token 估算）
_CHARS_PER_TOKEN = 2.0


class CacheMetrics:
    """缓存命中可观测指标（线程安全计数器）"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hit = 0
        self._miss = 0
        self._write = 0
        self._saved_chars = 0  # 命中时避免生成的答案字符数估算
        self._start_ts = time.time()

    def record_hit(self, chars_saved: int = 0) -> None:
        with self._lock:
            self._hit += 1
            self._saved_chars += chars_saved

    def record_miss(self) -> None:
        with self._lock:
            self._miss += 1

    def record_write(self) -> None:
        with self._lock:
            self._write += 1

    def snapshot(self) -> Dict:
        """导出当前指标快照。"""
        with self._lock:
            total = self._hit + self._miss
            hit_rate = (self._hit / total) if total > 0 else 0.0
            saved_tokens = int(self._saved_chars / _CHARS_PER_TOKEN)
            return {
                "hit": self._hit,
                "miss": self._miss,
                "total": total,
                "hit_rate": round(hit_rate, 4),
                "writes": self._write,
                "estimated_saved_tokens": saved_tokens,
                "estimated_saved_chars": self._saved_chars,
                "uptime_seconds": round(time.time() - self._start_ts, 1),
            }


class SessionCacheService:
    """会话级语义缓存服务（Redis 持久化 + 进程内回退）"""

    def __init__(self) -> None:
        self._in_memory: Dict[str, Dict[str, str]] = {}
        self._max_sessions = int(getattr(config, "session_cache_max", 100))
        self.metrics = CacheMetrics()

    # ------------------------- 归一化 -------------------------
    @staticmethod
    def normalize(question: str) -> str:
        """归一化问题文本，用于缓存键匹配（去空白、小写、去除标点）。"""
        q = question.strip().lower()
        q = re.sub(r"[\s\W_]+", "", q)
        return q

    # ------------------------- Redis 底层 -------------------------
    def _redis(self):
        """获取 Redis 客户端（可能为 None，表示回退到进程内）。"""
        return redis_client_manager.get_client()

    @staticmethod
    def _redis_key(session_id: str, norm_q: str) -> str:
        return f"{config.redis_cache_prefix}:{session_id}:{norm_q}"

    @staticmethod
    def _session_scan_pattern(session_id: str) -> str:
        return f"{config.redis_cache_prefix}:{session_id}:*"

    # ------------------------- 查询（语义命中） -------------------------
    def get(self, session_id: str, question: str) -> Optional[str]:
        """
        查询会话级缓存：返回该会话内相同或高度相似问题的缓存答案。

        Args:
            session_id: 会话 ID
            question: 用户问题

        Returns:
            str | None: 缓存答案，未命中返回 None
        """
        norm_q = self.normalize(question)
        if not norm_q:
            return None

        client = self._redis()

        if client is not None:
            answer = self._get_from_redis(client, session_id, norm_q)
        else:
            answer = self._get_from_memory(session_id, norm_q)

        if answer is not None:
            # 估算节省的 token（以缓存答案长度为基准）
            self.metrics.record_hit(chars_saved=len(answer))
            logger.info(
                f"[会话 {session_id}] 会话缓存命中，跳过大模型调用 (saved={len(answer)}字)"
            )
            return answer

        self.metrics.record_miss()
        return None

    def _get_from_redis(self, client, session_id: str, norm_q: str) -> Optional[str]:
        """Redis 精确 + 近似命中。"""
        try:
            # 1. 精确命中
            exact = client.get(self._redis_key(session_id, norm_q))
            if exact:
                return exact

            # 2. 近似命中：扫描该会话所有缓存 key，做归一化相似度匹配
            best_key, best_ratio = None, 0.0
            for key in client.scan_iter(match=self._session_scan_pattern(session_id)):
                cached_norm = key.rsplit(":", 1)[-1]
                if not cached_norm:
                    continue
                ratio = difflib.SequenceMatcher(None, norm_q, cached_norm).ratio()
                if ratio > best_ratio:
                    best_ratio = ratio
                    best_key = key

            if best_key and best_ratio >= 0.9:
                logger.info(
                    f"[会话 {session_id}] 高度相似问题命中 Redis 缓存 (相似度={best_ratio:.2f})"
                )
                return client.get(best_key)
            return None
        except Exception as e:
            logger.warning(f"Redis 会话缓存读取失败: {e}")
            return None

    def _get_from_memory(self, session_id: str, norm_q: str) -> Optional[str]:
        """进程内字典精确 + 近似命中。"""
        session_cache = self._in_memory.get(session_id)
        if not session_cache:
            return None

        if norm_q in session_cache:
            return session_cache[norm_q]

        best_key, best_ratio = None, 0.0
        for key in session_cache:
            if not key:
                continue
            ratio = difflib.SequenceMatcher(None, norm_q, key).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_key = key

        if best_key and best_ratio >= 0.9:
            logger.info(
                f"[会话 {session_id}] 高度相似问题命中内存缓存 (相似度={best_ratio:.2f})"
            )
            return session_cache[best_key]
        return None

    # ------------------------- 写入 -------------------------
    def set(self, session_id: str, question: str, answer: str) -> None:
        """写入会话级缓存（带容量保护）。"""
        norm_q = self.normalize(question)
        if not norm_q or not answer:
            return

        client = self._redis()
        if client is not None:
            self._set_to_redis(client, session_id, norm_q, answer)
        else:
            self._set_to_memory(session_id, norm_q, answer)

        self.metrics.record_write()

    def _set_to_redis(self, client, session_id: str, norm_q: str, answer: str) -> None:
        """写入 Redis，并做容量保护。"""
        try:
            client.set(
                self._redis_key(session_id, norm_q),
                answer,
                ex=config.redis_cache_ttl,
            )
            # 容量保护：会话 key 数量超限时，删除最旧的 key（LRU 思路）
            self._evict_overflow(client, session_id)
        except Exception as e:
            logger.warning(f"Redis 会话缓存写入失败: {e}")

    def _evict_overflow(self, client, session_id: str) -> None:
        """若某会话下缓存项过多，删除最早的 key。"""
        try:
            keys = list(client.scan_iter(match=self._session_scan_pattern(session_id)))
            if len(keys) > self._max_sessions:
                # 按创建时间/ttl 粗略取最旧的一半清除（简化 LRU）
                keys_with_ttl = []
                for k in keys:
                    ttl = client.ttl(k)
                    keys_with_ttl.append((ttl, k))
                keys_with_ttl.sort()  # ttl 小的更接近过期，视为更旧
                drop = keys_with_ttl[: len(keys_with_ttl) // 2]
                for _ttl, k in drop:
                    client.delete(k)
                logger.info(
                    f"[会话 {session_id}] 缓存项超限，已清理 {len(drop)} 条旧缓存"
                )
        except Exception as e:
            logger.debug(f"Redis 缓存容量清理跳过: {e}")

    def _set_to_memory(self, session_id: str, norm_q: str, answer: str) -> None:
        """写入进程内字典，并做容量保护。"""
        if session_id not in self._in_memory:
            self._in_memory[session_id] = {}
        self._in_memory[session_id][norm_q] = answer

        if len(self._in_memory) > self._max_sessions:
            keys = list(self._in_memory.keys())
            for old_key in keys[: len(keys) // 2]:
                self._in_memory.pop(old_key, None)

    # ------------------------- 清除 -------------------------
    def clear(self, session_id: str) -> None:
        """清除指定会话的缓存（会话删除/清空时调用）。"""
        client = self._redis()
        if client is not None:
            try:
                keys = list(client.scan_iter(match=self._session_scan_pattern(session_id)))
                if keys:
                    client.delete(*keys)
            except Exception as e:
                logger.warning(f"Redis 会话缓存清除失败: {e}")
        self._in_memory.pop(session_id, None)

    def clear_all(self) -> None:
        """清除所有会话缓存（维护/重置入口）。"""
        client = self._redis()
        if client is not None:
            try:
                keys = list(client.scan_iter(match=f"{config.redis_cache_prefix}:*"))
                if keys:
                    client.delete(*keys)
            except Exception as e:
                logger.warning(f"Redis 会话缓存全量清除失败: {e}")
        self._in_memory.clear()

    def metrics_snapshot(self) -> Dict:
        """导出缓存命中指标快照。"""
        return self.metrics.snapshot()

    def total_sessions(self) -> int:
        """当前会话数（用于监控）。"""
        client = self._redis()
        if client is not None:
            try:
                sessions = set()
                for key in client.scan_iter(match=f"{config.redis_cache_prefix}:*"):
                    sessions.add(key.split(":", 1)[1])  # 前缀之后即 session_id
                return len(sessions)
            except Exception:
                pass
        return len(self._in_memory)


# 全局单例
session_cache_service = SessionCacheService()
