"""配置管理模块

使用 Pydantic Settings 实现类型安全的配置管理
"""

from typing import Dict, Any
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """应用配置"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # 应用配置
    app_name: str = "SuperBizAgent"
    app_version: str = "1.0.0"
    debug: bool = False
    host: str = "0.0.0.0"
    port: int = 9900

    # DashScope 配置（嵌入模型等）
    dashscope_api_key: str = ""  # 默认空字符串，实际使用需从环境变量加载
    dashscope_model: str = "qwen-max"
    dashscope_embedding_model: str = "text-embedding-v4"  # v4 支持多种维度（默认 1024）
    dashscope_embedding_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"

    # 硅基流动（SiliconFlow）配置 —— 用于 RAG / AIOps 生成 LLM（OpenAI 兼容接口）
    # 相比 DashScope 免费配额更充足、性价比更高
    siliconflow_api_key: str = ""
    siliconflow_base_url: str = "https://api.siliconflow.cn/v1"
    siliconflow_model: str = "Qwen/Qwen3.5-27B"  # AIOps 生成 LLM：性价比最高（输入¥0.60/输出¥4.80 每百万token）
    # RAG 问答专用模型：免费（降低问答成本，与 AIOps 分离）
    siliconflow_rag_model: str = "Qwen/Qwen3-8B"  # 硅基流动免费通用对话模型
    # 硅基流动嵌入模型（免费、1024 维，与 Milvus collection 维度匹配）
    siliconflow_embedding_model: str = "BAAI/bge-m3"

    # 嵌入服务选择：siliconflow（硅基流动 BGE-M3，免费）或 dashscope（阿里云 text-embedding-v4）
    # 切换后需重建知识库（不同模型向量空间不同，新旧向量不兼容）
    embedding_provider: str = "siliconflow"

    # 智谱 GLM 视觉模型配置（用于多模态图片描述 / OCR 兜底）
    # 接入 GLM-4.6V-Flash 等视觉模型，OpenAI 兼容接口
    # 填写位置：环境变量 ZHIPU_API_KEY / ZHIPU_BASE_URL / ZHIPU_VLM_MODEL
    zhipu_api_key: str = ""  # TODO: 填入智谱 API Key
    zhipu_base_url: str = "https://open.bigmodel.cn/api/paas/v4"  # 智谱 OpenAI 兼容入口
    zhipu_vlm_model: str = "glm-4.6v-flash"  # 视觉模型名（小写有效，如 glm-4.6v-flash）
    # 多模态/ OCR 能力开关：false 时图片与扫描件走占位警告，不调用真实模型
    # 注意：用 str 而非 bool，避免 pydantic 把 .env 的 "false" 解析为 True（非空即真）
    enable_vlm: str = "false"  # TODO: 填入 zhipu_api_key 后改为 "true" 启用真实视觉模型

    # Milvus 配置
    milvus_host: str = "localhost"
    milvus_port: int = 19530
    milvus_timeout: int = 10000  # 毫秒

    # Redis 配置（会话级语义缓存持久化，跨重启不丢；也作为多实例共享缓存）
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_db: int = 0
    redis_password: str = ""  # 为空表示无密码
    redis_cache_prefix: str = "rag:session_cache"  # Redis key 前缀
    redis_cache_ttl: int = 86400  # 会话缓存 TTL（秒），默认 1 天
    session_cache_max: int = 100  # 会话级缓存容量上限（LRU 思路）

    # RAG 配置
    rag_top_k: int = 3
    rag_model: str = "qwen-max"  # 使用快速响应模型，不带扩展思考
    # 无答案粗筛阈值：检索 top1 相似度低于该值视为知识库无匹配答案（拒答，不编造）。
    # 适中分数由 LLM 语义判断是否拒答。
    rag_reject_threshold: float = 0.45

    # 文档分块配置
    chunk_max_size: int = 800
    chunk_overlap: int = 100

    # MCP 服务配置（transport: stdio | sse | streamable-http）
    # 腾讯云托管 MCP 的 URL 通常含 /sse/，需使用 sse；本地 FastMCP 使用 streamable-http
    mcp_cls_transport: str = "streamable-http"
    mcp_cls_url: str = "http://localhost:8003/mcp"
    mcp_monitor_transport: str = "streamable-http"
    mcp_monitor_url: str = "http://localhost:8004/mcp"

    # Prometheus
    prometheus_base_url: str = "http://127.0.0.1:9090"
    prometheus_request_timeout: float = 10.0

    @property
    def mcp_servers(self) -> Dict[str, Dict[str, Any]]:
        """获取完整的 MCP 服务器配置"""
        return {
            "cls": {
                "transport": self.mcp_cls_transport,
                "url": self.mcp_cls_url,
            },
            "monitor": {
                "transport": self.mcp_monitor_transport,
                "url": self.mcp_monitor_url,
            }
        }


# 全局配置实例
config = Settings()
