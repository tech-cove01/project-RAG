"""系统可观测 / 指标接口

聚合展示工程化改进的关键可观测数据：
1. 会话缓存命中率（命中/未命中/估算节省 Token）
2. 高频 Q&A 库条数
3. 运维经验库条数
4. AIOps 诊断 LLM 降级率
5. Milvus / Redis 健康状态

面试价值：把"做了缓存""做了降级"从一句话升级为"有监控数据支撑的真实收益"。
"""

from typing import Any, Dict

from fastapi import APIRouter
from loguru import logger

from app.core.milvus_client import milvus_manager
from app.core.redis_client import redis_client_manager
from app.services.rag_agent_service import rag_agent_service
from app.services.demo_service import demo_service

router = APIRouter()


@router.get("/metrics", summary="系统可观测指标汇总")
async def get_metrics() -> Dict[str, Any]:
    """汇总返回缓存命中率、Token 节省、降级率等可观测指标。"""
    result: Dict[str, Any] = {}

    # 1. 会话缓存命中率（Redis 语义缓存）
    try:
        result["session_cache"] = rag_agent_service.cache_metrics()
        result["session_cache"]["active_sessions"] = (
            rag_agent_service._session_cache.total_sessions()
        )
    except Exception as e:
        logger.warning(f"读取会话缓存指标失败: {e}")
        result["session_cache"] = {"error": str(e)}

    # 2. 高频 Q&A 库条数
    try:
        from app.services.highfreq_qa_service import highfreq_qa_service
        result["highfreq_qa"] = {"count": highfreq_qa_service.count()}
    except Exception as e:
        logger.warning(f"读取高频 Q&A 指标失败: {e}")
        result["highfreq_qa"] = {"error": str(e)}

    # 3. 运维经验库条数
    try:
        from app.services.ops_experience_service import ops_experience_service
        result["ops_experience"] = {"count": ops_experience_service.count()}
    except Exception as e:
        logger.warning(f"读取运维经验库指标失败: {e}")
        result["ops_experience"] = {"error": str(e)}

    # 4. AIOps 诊断 LLM 降级率
    try:
        result["diagnosis"] = demo_service.degradation_metrics()
    except Exception as e:
        logger.warning(f"读取诊断降级率指标失败: {e}")
        result["diagnosis"] = {"error": str(e)}

    # 5. 基础设施健康状态
    try:
        result["infra"] = {
            "milvus": "connected" if milvus_manager.health_check() else "disconnected",
            "redis": (
                "connected" if redis_client_manager.get_client() is not None
                else "unavailable (回退进程内缓存)"
            ),
        }
    except Exception as e:
        logger.warning(f"读取基础设施健康状态失败: {e}")
        result["infra"] = {"error": str(e)}

    return {
        "code": 200,
        "message": "success",
        "data": result,
    }


@router.delete("/metrics/cache", summary="清空会话级语义缓存")
async def clear_cache() -> Dict[str, Any]:
    """清空所有会话缓存（维护/重置入口）。"""
    try:
        rag_agent_service.clear_all_session_cache()
        return {"code": 200, "message": "已清空所有会话缓存", "data": None}
    except Exception as e:
        logger.error(f"清空会话缓存失败: {e}")
        return {"code": 500, "message": f"清空会话缓存失败: {e}", "data": None}
