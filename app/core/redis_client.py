"""Redis 客户端管理模块

为会话级语义缓存提供 Redis 连接管理（分布式共享缓存，跨重启/多实例不丢）。

设计要点：
- 采用惰性初始化：首次调用时才建立连接，避免无 Redis 时拖垮应用启动。
- 连接失败优雅降级：Redis 不可用时返回 None，由上层回退到进程内缓存或直接调大模型，
  保证「缓存增强、但不阻塞主流程」。
- 全局单例：进程内复用同一个连接池。
"""

from typing import Optional

from loguru import logger

from app.config import config


class RedisClientManager:
    """Redis 客户端管理器"""

    def __init__(self) -> None:
        self._client = None
        self._initialized = False

    def get_client(self):
        """
        获取 Redis 客户端（惰性初始化）。

        Returns:
            连接成功的 Redis 客户端；若 Redis 不可用返回 None（上层需降级）。
        """
        if self._initialized:
            return self._client

        try:
            import redis  # 惰性导入，避免无依赖时启动报错
        except ImportError as e:
            logger.warning(f"redis 依赖未安装，会话缓存将回退到进程内实现: {e}")
            self._initialized = True
            return None

        try:
            kwargs = {
                "host": config.redis_host,
                "port": config.redis_port,
                "db": config.redis_db,
                "decode_responses": True,
                "socket_connect_timeout": 1.5,
                "socket_timeout": 2.0,
            }
            if config.redis_password:
                kwargs["password"] = config.redis_password

            client = redis.Redis(**kwargs)
            # 发送一次 ping 验证连通性
            client.ping()
            self._client = client
            logger.info(
                f"Redis 连接成功: {config.redis_host}:{config.redis_port}/db{config.redis_db}"
            )
        except Exception as e:
            logger.warning(f"Redis 连接失败，会话缓存将回退到进程内实现: {e}")
            self._client = None
        finally:
            self._initialized = True

        return self._client


# 全局单例
redis_client_manager = RedisClientManager()
