"""链路演示 SSE 接口模块"""

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from loguru import logger

from app.services.graph_demo_service import graph_demo_service

router = APIRouter()


@router.post("/demo/rag", summary="RAG 链路演示（SSE）")
async def demo_rag(file_key: str = "md"):
    """RAG 链路演示：上传 -> 清洗 -> 入库 -> 检索 -> 问答。

    通过 SSE 逐步推送每个环节的进度与结果，前端可实时渲染。

    Args:
        file_key: 内置演示数据类型 (md | real_table_pdf | scan_pdf | image)
    """
    logger.info(f"开始 RAG 链路演示, file_key={file_key}")

    async def event_stream():
        from app.services.demo_service import demo_service
        async for event in demo_service.demo_rag(file_key):
            yield event
        # 结束标记
        yield "event: message\ndata: {\"type\":\"end\"}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/demo/aiops", summary="AIOps 链路演示（SSE）")
async def demo_aiops():
    """AIOps 链路演示：连接工具 -> 告警 -> 指标 -> 日志 -> 诊断报告。

    通过 SSE 逐步推送每个环节的进度与结果。
    """
    logger.info("开始 AIOps 链路演示")

    async def event_stream():
        from app.services.demo_service import demo_service
        async for event in demo_service.demo_aiops():
            yield event
        yield "event: message\ndata: {\"type\":\"end\"}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/demo/graph", summary="运维知识图谱演示（SSE）")
async def demo_graph():
    """运维知识图谱演示：初始化 -> 拓扑 -> 告警 -> 指标 -> 经验 -> 可视化。

    通过 SSE 逐步推送每个环节的进度，最后一步携带完整图谱数据（nodes/edges）供前端画图。
    """
    logger.info("开始运维知识图谱演示")

    async def event_stream():
        async for event in graph_demo_service.demo_graph():
            yield event
        yield "event: message\ndata: {\"type\":\"end\"}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
