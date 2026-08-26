"""链路演示服务模块

为前端提供「可逐步展示过程」的两条链路演示：
1. RAG 链路：上传数据 -> 数据清洗 -> 向量入库 -> 语义检索 -> 问答
2. AIOps 链路：查询告警 -> 查询指标 -> 查询日志 -> 生成诊断报告

两条链路都通过**异步生成器**逐个产出事件，配合后端 SSE 推送，
让前端能逐步渲染每个环节的状态，避免"一直转圈"。

事件统一格式：
    {"type": str, "step": str, "status": "running|success|error", "title": str, "detail": str, "data": {...}}
"""

import asyncio
import json
import re
import threading
import time
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List

from loguru import logger

from app.services.data_cleaning_service import data_cleaning_service
from app.services.vector_index_service import vector_index_service
from app.services.vector_search_service import vector_search_service

# 内置演示数据（RAG 链路可直接复用，无需手动上传）
DEMO_FILES = {
    "md": {
        "name": "Markdown 文档",
        "path": "test_doc.md",
        "desc": "演示 断词合并 / 全角空格归一 / 余弦去重",
        "query": "系统监控需要关注哪些核心能力？",
    },
    "real_table_pdf": {
        "name": "原生表格 PDF",
        "path": "test_real_table.pdf",
        "desc": "演示 真实表格 -> 结构化 Markdown 表格入库",
        "query": "表格中展示了哪些监控指标？",
    },
    "scan_pdf": {
        "name": "扫描件 PDF (OCR)",
        "path": "test_scan.pdf",
        "desc": "演示 无文本层扫描件 -> 触发 OCR 识别",
        "query": "扫描文档的主要内容是什么？",
    },
    "image": {
        "name": "图片 (多模态)",
        "path": "test_image.png",
        "desc": "演示 图片 -> 多模态视觉描述",
        "query": "图片中包含了什么内容？",
    },
}


def _resolve_demo_path(filename: str) -> Path:
    """解析内置演示文件的真实路径。

    兼容两种布局：
    1. 演示文件位于项目根目录（旧布局）
    2. 演示文件位于 tests/data/ 目录（企业级整理后的布局）
    """
    # 项目根目录：app/services/ -> app/ -> 项目根
    project_root = Path(__file__).resolve().parent.parent.parent

    # 候选路径按优先级排列
    candidates = [
        Path(filename),                                  # 相对当前工作目录
        project_root / filename,                          # 项目根目录
        project_root / "tests" / "data" / filename,       # tests/data 目录
    ]
    for c in candidates:
        if c.exists() and c.is_file():
            return c

    # 兜底返回项目根目录路径（调用方会报错）
    return project_root / filename


# AIOps 链路使用的 MCP 工具
# 元组: (工具名, 展示标题, 展示描述, 调用参数)
AIOPS_FLOW = [
    ("query_prometheus_alerts", "查询活跃告警", "从 Prometheus 获取当前 firing/pending 告警清单", {}),
    ("query_cpu_metrics", "查询 CPU 指标", "查询受影响服务 data-sync-service 的 CPU 使用率", {"service_name": "data-sync-service"}),
    ("query_memory_metrics", "查询内存指标", "查询受影响服务 data-sync-service 的内存使用率", {"service_name": "data-sync-service"}),
    ("search_topic_by_service_name", "定位日志主题", "根据服务名 data-sync-service 查找日志主题", {"service_name": "data-sync-service"}),
    ("search_log", "检索错误日志", "查询 data-sync-service 近 30 分钟错误日志", {"topic_id": "topic-002", "_dynamic_time": True}),
]


def _sse_event(etype: str, step: str, status: str, title: str, detail: str = "", data: Any = None) -> str:
    """构造一条 SSE 事件文本。"""
    payload = {
        "type": etype,
        "step": step,
        "status": status,
        "title": title,
        "detail": detail,
        "data": data or {},
    }
    return f"event: message\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


class DemoService:
    """链路演示服务"""

    def __init__(self) -> None:
        # 降级可观测：记录诊断接口 LLM 降级次数与总调用次数（线程安全）
        self._deg_lock = threading.Lock()
        self._deg_total = 0
        self._deg_count = 0
        # 记录降级前已收集的告警/指标/日志摘要，用于模板化动态诊断
        self._last_collected: Dict[str, str] = {}

    # -------------------------- 降级可观测 --------------------------
    def degradation_metrics(self) -> Dict[str, Any]:
        """导出 LLM 降级率指标。"""
        with self._deg_lock:
            rate = (self._deg_count / self._deg_total) if self._deg_total > 0 else 0.0
            return {
                "diagnosis_total": self._deg_total,
                "diagnosis_degraded": self._deg_count,
                "degradation_rate": round(rate, 4),
            }

    def _record_diagnosis(self, degraded: bool) -> None:
        """记录一次诊断结果（是否降级）。"""
        with self._deg_lock:
            self._deg_total += 1
            if degraded:
                self._deg_count += 1

    @staticmethod
    def _parse_alerts(alerts_text: str) -> List[str]:
        """从告警文本中解析出告警名称列表，用于模板化动态诊断。"""
        try:
            names = re.findall(r"(?:High\w+|[A-Za-z]+(?:Usage|Error|Down|Timeout|Alerts?))\s*[:：]?\s*[^,\n]*(?:,\s*|\n|$)", alerts_text)
            # 更稳妥：按分隔符拆分告警清单
            if names:
                return [n.strip() for n in names if n.strip()][:5]
        except Exception:
            pass
        return []

    # -------------------------- RAG 链路 --------------------------
    async def demo_rag(self, file_key: str = "md") -> AsyncIterator[str]:
        """RAG 链路演示：上传 -> 清洗 -> 入库 -> 检索 -> 问答。"""
        demo = DEMO_FILES.get(file_key, DEMO_FILES["md"])
        file_path = _resolve_demo_path(demo["path"])

        t_start = time.time()

        # 1. 上传数据
        yield _sse_event(
            "rag", "upload", "running",
            f"上传数据「{demo['name']}」",
            f"源文件：{file_path.name}（{file_path.stat().st_size if file_path.exists() else 0} 字节）",
            {"file": file_path.name, "demo_name": demo["name"]},
        )
        await asyncio.sleep(0.3)
        yield _sse_event(
            "rag", "upload", "success",
            f"上传数据「{demo['name']}」",
            "文件已就绪，开始执行数据清洗",
        )

        # 2. 数据清洗
        cleaned = None
        yield _sse_event(
            "rag", "clean", "running",
            "数据清洗与结构化",
            demo["desc"],
        )
        await asyncio.sleep(0.2)
        try:
            cleaned = await asyncio.to_thread(data_cleaning_service.clean_file, str(file_path))
            stats = cleaned.cleaning_stats
            clean_detail = (
                f"产出 {stats.total_chunks} 个分块"
                + (f" · 触发 OCR" if stats.ocr_used else "")
                + (f" · {stats.low_confidence_count} 处低置信度" if stats.low_confidence_count else "")
            )
            chunk_types = {}
            for c in cleaned.chunks:
                chunk_types[c.type] = chunk_types.get(c.type, 0) + 1
            yield _sse_event(
                "rag", "clean", "success",
                "数据清洗与结构化",
                clean_detail,
                {"total_chunks": stats.total_chunks, "ocr_used": stats.ocr_used, "chunk_types": chunk_types,
                 "sample": cleaned.chunks[0].content[:150] if cleaned.chunks else ""},
            )
        except Exception as e:
            logger.error(f"[RAG演示] 清洗失败: {e}")
            yield _sse_event("rag", "clean", "error", "数据清洗与结构化", f"清洗失败: {e}")
            yield _sse_event("rag", "done", "error", "链路中断", "数据清洗环节失败，无法继续")
            return

        # 3. 向量入库
        yield _sse_event(
            "rag", "index", "running",
            "向量化与入库",
            "文档分片 -> Embedding -> 写入 Milvus 向量库",
        )
        await asyncio.sleep(0.2)
        try:
            await asyncio.to_thread(vector_index_service.index_single_file, str(file_path))
            yield _sse_event(
                "rag", "index", "success",
                "向量化与入库",
                "清洗结果已分割、向量化并写入 Milvus，可被检索",
            )
        except Exception as e:
            logger.error(f"[RAG演示] 入库失败: {e}")
            yield _sse_event("rag", "index", "error", "向量化与入库", f"入库失败: {e}")
            yield _sse_event("rag", "done", "error", "链路中断", "向量入库环节失败，无法继续")
            return

        # 4. 语义检索
        query = demo["query"]
        yield _sse_event(
            "rag", "retrieve", "running",
            "语义检索",
            f"查询：「{query}」→ 向量召回 Top-k 相似片段",
        )
        await asyncio.sleep(0.2)
        try:
            hits = await asyncio.to_thread(vector_search_service.search_similar_documents, query, 3)
            hit_list = [h.to_dict() for h in hits]
            yield _sse_event(
                "rag", "retrieve", "success",
                "语义检索",
                f"命中 {len(hits)} 条，Top-1 相似度 {hits[0].score:.4f}" if hits else "无命中",
                {"results": hit_list},
            )
        except Exception as e:
            logger.error(f"[RAG演示] 检索失败: {e}")
            yield _sse_event("rag", "retrieve", "error", "语义检索", f"检索失败: {e}")
            yield _sse_event("rag", "done", "error", "链路中断", "语义检索失败")
            return

        # 5. 完成
        elapsed = int((time.time() - t_start) * 1000)
        yield _sse_event(
            "rag", "done", "success",
            "RAG 链路演示完成",
            f"整条链路耗时 {elapsed}ms：上传 → 清洗 → 入库 → 检索",
            {"total_duration_ms": elapsed},
        )

    # -------------------------- AIOps 链路 --------------------------
    async def demo_aiops(self) -> AsyncIterator[str]:
        """AIOps 链路演示：告警 -> 指标 -> 日志 -> 诊断。"""
        t_start = time.time()
        collected = {}

        # 1. 连接工具链
        yield _sse_event(
            "aiops", "toolchain", "running",
            "连接 MCP 监控工具链",
            "加载 Prometheus 指标、日志检索等 MCP 工具",
        )
        await asyncio.sleep(0.3)

        from app.agent.mcp_client import get_mcp_client
        try:
            client = await asyncio.wait_for(get_mcp_client(), timeout=20)
            tools = await asyncio.wait_for(client.get_tools(), timeout=15)
            tool_map = {}
            for t in tools:
                name = getattr(t, "name", None) or getattr(t, "id", None)
                if name:
                    tool_map[str(name)] = t
            registered = [name for name, _t, _d, _a in AIOPS_FLOW if name in tool_map]
            missing = [name for name, _t, _d, _a in AIOPS_FLOW if name not in tool_map]
            yield _sse_event(
                "aiops", "toolchain", "success" if not missing else "error",
                "连接 MCP 监控工具链",
                f"已注册 {len(registered)}/{len(AIOPS_FLOW)} 个关键工具"
                + (f"，缺失：{', '.join(missing)}" if missing else ""),
                {"registered": registered, "missing": missing},
            )
        except Exception as e:
            logger.error(f"[AIOps演示] 工具链连接失败: {e}")
            yield _sse_event("aiops", "toolchain", "error", "连接 MCP 监控工具链", f"连接失败: {e}")
            yield _sse_event("aiops", "done", "error", "链路中断", "工具链连接失败")
            return

        # 2. 逐工具执行
        for tool_name, title, desc, tool_args in AIOPS_FLOW:
            tool = tool_map.get(tool_name)
            if tool is None:
                yield _sse_event("aiops", tool_name, "error", title, f"工具未注册：{tool_name}")
                continue

            yield _sse_event("aiops", tool_name, "running", title, desc)
            await asyncio.sleep(0.15)
            try:
                # 需要动态时间戳的工具（如 search_log 必填毫秒时间戳）
                call_args = dict(tool_args)
                if call_args.pop("_dynamic_time", False):
                    now_ms = int(time.time() * 1000)
                    call_args["start_time"] = now_ms - 30 * 60 * 1000  # 近 30 分钟
                    call_args["end_time"] = now_ms
                raw = await asyncio.wait_for(tool.ainvoke(call_args), timeout=20)
                parsed = self._extract_text(raw)
                summary = self._summarize_tool_output(tool_name, parsed)
                collected[tool_name] = parsed
                yield _sse_event("aiops", tool_name, "success", title, summary, {"output": parsed[:400]})
            except Exception as e:
                logger.error(f"[AIOps演示] 工具 {tool_name} 失败: {e}")
                yield _sse_event("aiops", tool_name, "error", title, f"调用失败: {e}")

        # 3. 生成诊断报告（汇总各工具数据，用 LLM 生成简洁报告）
        yield _sse_event(
            "aiops", "diagnosis", "running",
            "生成诊断报告",
            "汇总告警、指标、日志证据，输出结构化运维诊断",
        )
        await asyncio.sleep(0.3)
        report = await self._generate_diagnosis(collected)
        elapsed = int((time.time() - t_start) * 1000)
        yield _sse_event(
            "aiops", "diagnosis", "success",
            "生成诊断报告",
            "已基于多源证据完成根因分析与运维建议",
            {"report": report},
        )

        # 4. 完成
        yield _sse_event(
            "aiops", "done", "success",
            "AIOps 链路演示完成",
            f"整条链路耗时 {elapsed}ms：告警 → 指标 → 日志 → 诊断报告",
            {"total_duration_ms": elapsed},
        )

    # -------------------------- 工具方法 --------------------------
    @staticmethod
    def _extract_text(raw: Any) -> str:
        """从 MCP 工具返回的多种格式中提取文本。"""
        import json
        try:
            if isinstance(raw, list):
                parts = []
                for item in raw:
                    if isinstance(item, dict) and item.get("type") == "text":
                        parts.append(item.get("text", ""))
                if parts:
                    return "\n".join(parts)
                return json.dumps(raw, ensure_ascii=False)
            if isinstance(raw, dict):
                return json.dumps(raw, ensure_ascii=False)
            if hasattr(raw, "content"):
                content = raw.content
                if isinstance(content, list):
                    return DemoService._extract_text(content)
                if isinstance(content, str):
                    return content
                return str(content)
            if isinstance(raw, str):
                return raw
            return str(raw)
        except Exception:
            return str(raw)

    @staticmethod
    def _summarize_tool_output(tool_name: str, text: str) -> str:
        """根据工具类型生成简短的结果摘要。"""
        try:
            import json
            data = None
            try:
                start, end = text.find("{"), text.rfind("}")
                if start != -1 and end > start:
                    data = json.loads(text[start:end + 1])
            except Exception:
                pass

            if isinstance(data, dict):
                if "active_alerts" in data:
                    return f"查询到 {data.get('total', 0)} 条活跃告警，Prometheus 状态：{data.get('prometheus_status', 'unknown')}"
                if "metrics" in data or "samples" in data or "series" in data:
                    return f"已返回指标采样数据，用于性能分析"
                if "logs" in data:
                    return f"检索到 {data.get('total', len(data.get('logs', [])))} 条日志"
                if "topics" in data or "topic_id" in data:
                    return f"已定位日志主题，可用于检索错误日志"
            return text[:120] + ("..." if len(text) > 120 else "")
        except Exception:
            return text[:120] + ("..." if len(text) > 120 else "")

    async def _generate_diagnosis(self, collected: Dict[str, str]) -> str:
        """基于收集到的工具数据，生成诊断报告（调用 LLM，带降级）。"""
        from app.config import config
        from openai import AsyncOpenAI

        alerts_summary = self._summarize_tool_output("query_prometheus_alerts", collected.get("query_prometheus_alerts", ""))
        # 记录本次收集的证据，供降级模板动态引用
        self._last_collected = collected
        try:
            client = AsyncOpenAI(
                api_key=config.zhipu_api_key,
                base_url=config.zhipu_base_url,
            )
            model = config.rag_model
            resp = await asyncio.wait_for(
                client.chat.completions.create(
                    model=model,
                    temperature=0.3,
                    messages=[
                        {"role": "system", "content": "你是资深 SRE 运维专家。请基于提供的监控数据，用不超过 200 字的篇幅，给出告警摘要、疑似根因和运维建议，按 markdown 简洁输出。"},
                        {"role": "user", "content": f"活跃告警信息：{alerts_summary}\n完整工具数据：{json.dumps(collected, ensure_ascii=False)[:2000]}"},
                    ],
                ),
                timeout=30,
            )
            self._record_diagnosis(degraded=False)
            return resp.choices[0].message.content or "（模型未返回诊断内容）"
        except Exception as e:
            logger.warning(f"[AIOps演示] LLM 诊断降级: {e}")
            # 记录降级次数（用于降级率指标）
            self._record_diagnosis(degraded=True)
            # 降级：基于已收集的告警/指标/日志数据，模板化动态生成诊断（而非纯写死文案）
            return self._build_template_diagnosis(collected, alerts_summary)

    @staticmethod
    def _build_template_diagnosis(collected: Dict[str, str], alerts_summary: str) -> str:
        """
        基于已收集的证据，模板化动态生成诊断报告（优雅降级路径）。

        相比"写死文案"，会根据实际告警、指标、日志数据动态填充内容，
        尽量保留证据信息，保证降级时诊断仍有参考价值。
        """
        # 提取告警名（从原始告警数据）
        raw_alerts = collected.get("query_prometheus_alerts", "")
        alert_names = DemoService._parse_alerts(raw_alerts)

        # 提取指标/日志是否存在
        has_cpu = "query_cpu_metrics" in collected and collected.get("query_cpu_metrics")
        has_mem = "query_memory_metrics" in collected and collected.get("query_memory_metrics")
        has_log = "search_log" in collected and collected.get("search_log")

        evidence = []
        if has_cpu:
            evidence.append("已获取 CPU 指标采样")
        if has_mem:
            evidence.append("已获取内存指标采样")
        if has_log:
            evidence.append("已检索到相关错误日志")
        if not evidence:
            evidence.append("暂无可用的指标/日志证据")

        alerts_block = "；".join(alert_names) if alert_names else (alerts_summary or "当前无活跃告警，系统运行平稳。")

        steps = ["1. 优先处理 critical 级别告警；"]
        if has_cpu or has_mem:
            steps.append("2. 结合 CPU/内存资源水位，判断是否为资源瓶颈；")
        if has_log:
            steps.append("3. 复盘错误日志中的异常堆栈，定位根因后自动化修复；")
        if not has_cpu and not has_mem and not has_log:
            steps.append("2. 检查受影响服务资源水位与上下游依赖；")
            steps.append("3. 复盘错误日志中的异常堆栈，定位根因后自动化修复。")
        # 统一以句号结尾，避免「；。」叠加
        steps = [s.rstrip("；。") + "。" for s in steps]

        return (
            "### 告警摘要\n"
            f"{alerts_block}\n\n"
            "### 证据采集情况\n"
            f"{'；'.join(evidence)}（该报告为降级模板生成）\n\n"
            "### 疑似根因\n"
            "建议结合 CPU/内存指标与错误日志进一步确认。\n\n"
            "### 运维建议\n"
            + "\n".join(steps)
        )


# 全局单例
demo_service = DemoService()
