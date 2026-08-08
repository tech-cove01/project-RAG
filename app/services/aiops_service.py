"""
通用 Plan-Execute-Replan 服务
基于 LangGraph 官方教程实现
"""

from typing import AsyncGenerator, Dict, Any
from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver
from loguru import logger

from app.agent.aiops import PlanExecuteState, planner, executor, replanner


# 节点名称常量
NODE_PLANNER = "planner"
NODE_EXECUTOR = "executor"
NODE_REPLANNER = "replanner"


class AIOpsService:
    """通用 Plan-Execute-Replan 服务"""

    def __init__(self):
        """初始化服务"""
        self.checkpointer = MemorySaver()
        self.graph = self._build_graph()
        logger.info("Plan-Execute-Replan Service 初始化完成")

    def _build_graph(self):
        """构建 Plan-Execute-Replan 工作流"""
        logger.info("构建工作流图...")

        # 创建状态图
        workflow = StateGraph(PlanExecuteState)

        # 添加节点
        workflow.add_node(NODE_PLANNER, planner)      # 制定计划
        workflow.add_node(NODE_EXECUTOR, executor)  # 执行步骤
        workflow.add_node(NODE_REPLANNER, replanner)  # 重新规划

        # 设置入口点
        workflow.set_entry_point(NODE_PLANNER)

        # 定义边
        workflow.add_edge(NODE_PLANNER, NODE_EXECUTOR)     # planner -> executor
        workflow.add_edge(NODE_EXECUTOR, NODE_REPLANNER)   # executor -> replanner

        # replanner 的条件边
        def should_continue(state: PlanExecuteState) -> str:
            """判断是否继续执行"""
            # 如果已经生成了最终响应，结束
            if state.get("response"):
                logger.info("已生成最终响应，结束流程")
                return END

            # 如果还有计划步骤，继续执行
            plan = state.get("plan", [])
            if plan:
                logger.info(f"继续执行，剩余 {len(plan)} 个步骤")
                return NODE_EXECUTOR

            # 计划为空但没有响应，返回 replanner 生成响应
            logger.info("计划执行完毕，生成最终响应")
            return END

        workflow.add_conditional_edges(
            NODE_REPLANNER,
            should_continue,
            {
                NODE_EXECUTOR: NODE_EXECUTOR,
                END: END
            }
        )

        # 编译工作流
        compiled_graph = workflow.compile(checkpointer=self.checkpointer)

        logger.info("工作流图构建完成")
        return compiled_graph

    async def execute(
        self,
        user_input: str,
        session_id: str = "default"
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        执行 Plan-Execute-Replan 流程

        Args:
            user_input: 用户的任务描述
            session_id: 会话ID

        Yields:
            Dict[str, Any]: 流式事件
        """
        logger.info(f"[会话 {session_id}] 开始执行任务: {user_input}")

        try:
            # 初始化状态
            initial_state: PlanExecuteState = {
                "input": user_input,
                "plan": [],
                "past_steps": [],
                "response": ""
            }

            # 流式执行工作流
            config_dict = {
                "configurable": {
                    "thread_id": session_id
                }
            }

            async for event in self.graph.astream(
                input=initial_state,
                config=config_dict,
                stream_mode="updates"
            ):
                # 解析事件
                for node_name, node_output in event.items():
                    logger.info(f"节点 '{node_name}' 输出事件")

                    # 根据节点类型生成不同的事件
                    if node_name == NODE_PLANNER:
                        yield self._format_planner_event(node_output)

                    elif node_name == NODE_EXECUTOR:
                        yield self._format_executor_event(node_output)

                    elif node_name == NODE_REPLANNER:
                        yield self._format_replanner_event(node_output)

            # 获取最终状态
            final_state = self.graph.get_state(config_dict)
            final_response = ""

            # 安全地获取响应（处理 values 可能为 None 的情况）
            if final_state and final_state.values:
                final_response = final_state.values.get("response", "")

            # 发送完成事件
            yield {
                "type": "complete",
                "stage": "complete",
                "message": "任务执行完成",
                "response": final_response
            }

            logger.info(f"[会话 {session_id}] 任务执行完成")

        except Exception as e:
            logger.error(f"[会话 {session_id}] 任务执行失败: {e}", exc_info=True)
            yield {
                "type": "error",
                "stage": "error",
                "message": f"任务执行出错: {str(e)}"
            }

    async def diagnose(
        self,
        session_id: str = "default"
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        AIOps 诊断接口（兼容旧接口）

        Args:
            session_id: 会话ID

        Yields:
            Dict[str, Any]: 诊断过程的流式事件
        """
        # 使用固定的 AIOps 任务描述
        from textwrap import dedent
        aiops_task = dedent("""请对当前系统进行智能运维诊断。诊断流程必须按以下顺序执行：

            **诊断流程（必须严格遵循）：**
            1. 首先调用 `query_prometheus_alerts` 工具获取当前系统的活跃告警清单
            2. 如果存在活跃告警，针对每个告警：
               - 调用 `query_cpu_metrics` / `query_memory_metrics` 查询受影响服务的性能指标
               - 调用 `search_topic_by_service_name` 查找服务对应的日志主题
               - 调用 `get_current_timestamp` 获取当前时间戳，再调用 `search_log` 查询关键错误日志作为证据
            3. 综合告警、指标、日志三类证据，分析根因并生成结构化诊断报告

            **重要**：如果 `query_prometheus_alerts` 返回的活跃告警为空，则直接在报告中说明当前系统无活跃告警，不要编造数据。

            诊断报告输出格式要求：
                ```
                # 告警分析报告

                ---

                ## 📋 活跃告警清单

                | 告警名称 | 级别 | 目标服务 | 首次触发时间 | 最新触发时间 | 状态 |
                |---------|------|----------|-------------|-------------|------|
                | [告警1名称] | [级别] | [服务名] | [时间] | [时间] | 活跃 |
                | [告警2名称] | [级别] | [服务名] | [时间] | [时间] | 活跃 |

                ---

                ## 🔍 告警根因分析1 - [告警名称]

                ### 告警详情
                - **告警级别**: [级别]
                - **受影响服务**: [服务名]
                - **持续时间**: [X分钟]

                ### 症状描述
                [根据监控指标描述症状]

                ### 日志证据
                [引用查询到的关键日志]

                ### 根因结论
                [基于证据得出的根本原因]

                ---

                ## 🛠️ 处理方案执行1 - [告警名称]

                ### 已执行的排查步骤
                1. [步骤1]
                2. [步骤2]

                ### 处理建议
                [给出具体的处理建议]

                ### 预期效果
                [说明预期的效果]

                ---

                ## 🔍 告警根因分析2 - [告警名称]
                [如果有第2个告警，重复上述格式]

                ---

                ## 📊 结论

                ### 整体评估
                [总结所有告警的整体情况]

                ### 关键发现
                - [发现1]
                - [发现2]

                ### 后续建议
                1. [建议1]
                2. [建议2]

                ### 风险评估
                [评估当前风险等级和影响范围]
                ```

                **重要提醒**：
                - 最终输出必须是纯 Markdown 文本，不要包含 JSON 结构
                - 所有内容必须基于工具查询的真实数据，严禁编造
                - 如果某个步骤失败，在结论中如实说明，不要跳过""")

        async for event in self.execute(aiops_task, session_id):
            # 转换事件格式以兼容旧的 API
            if event.get("type") == "complete":
                report = event.get("response", "")
                # 诊断完成后，自动沉淀排查经验到运维经验库（处理-沉淀-复用闭环）
                if report and report.strip():
                    self._deposit_experience(report)
                # 将 response 包装为 diagnosis 格式
                yield {
                    "type": "complete",
                    "stage": "diagnosis_complete",
                    "message": "诊断流程完成",
                    "diagnosis": {
                        "status": "completed",
                        "report": report
                    }
                }
            else:
                yield event

    def _deposit_experience(self, report: str) -> None:
        """
        诊断报告完成后，把排查流程沉淀到运维经验库。

        通过解析报告 Markdown 提取告警类型与结构化信息；解析失败时以整份报告作为经验落库，
        保证「处理-沉淀-复用」闭环不中断。
        """
        try:
            from app.services.ops_experience_service import ops_experience_service

            if report.strip().startswith("#") is False and "活跃告警" not in report:
                # 报告异常（如空报告或明确无告警），不沉淀
                if "无活跃告警" in report:
                    logger.info("诊断为无活跃告警，跳过经验沉淀")
                    return

            # 提取告警类型（取报告中第一个「告警名称」或首行标题）
            alert_type = self._extract_alert_type(report)

            # 提取服务名
            service = self._extract_service(report)

            # 根因（取「根因结论」段落）
            root_cause = self._extract_section(report, "根因结论") or "详见报告"

            # 排查步骤（取「已执行的排查步骤」）
            steps = self._extract_list(report, "已执行的排查步骤")
            if not steps:
                steps = ["依据告警、指标、日志证据进行综合分析"]

            # 建议（取「后续建议」或「处理建议」）
            suggestions = self._extract_list(report, "后续建议")
            if not suggestions:
                suggestions = self._extract_list(report, "处理建议")
            if not suggestions:
                suggestions = ["详见报告中的处理建议"]

            summary = report[:300].replace("\n", " ")

            ok = ops_experience_service.deposit(
                alert_type=alert_type or "UnknownAlert",
                service=service or "unknown",
                summary=summary,
                root_cause=root_cause,
                steps=steps,
                suggestions=suggestions,
            )
            if ok:
                logger.info(f"故障排查经验已沉淀到经验库: alert={alert_type or 'UnknownAlert'}")
            else:
                logger.warning("故障排查经验沉淀失败")
        except Exception as e:
            logger.warning(f"沉淀排查经验失败: {e}")

    @staticmethod
    def _extract_alert_type(report: str) -> str:
        """从报告中提取告警类型标识。"""
        import re
        # 优先匹配「告警名称」单元格
        m = re.search(r"\|[^|]*(High\w+|[A-Za-z]+(?:Usage|Error|Down|Timeout|Alerts?))", report)
        if m:
            return m.group(1).strip()
        # 匹配「### 告警根因分析」后的名字
        m = re.search(r"告警根因分析\d*\s*-\s*([\w\-\s]+)", report)
        if m:
            return m.group(1).strip()
        return ""

    @staticmethod
    def _extract_service(report: str) -> str:
        """从报告中提取受影响服务名。"""
        import re
        m = re.search(r"(?:受影响服务|目标服务)[^\w]*[|\]]?\s*[:：]?\s*([\w\-]+(?:-service)?)", report)
        if m:
            return m.group(1).strip()
        m = re.search(r"\|[^|]*?([\w\-]+-service)", report)
        if m:
            return m.group(1).strip()
        return ""

    @staticmethod
    def _extract_section(report: str, title: str) -> str:
        """提取报告中指定标题下的段落内容。"""
        import re
        pattern = rf"(?:#{1,4}\s*|\*\*){re.escape(title)}[\s\S]*?[:：]?\s*(.*?)(?:\n#{1,4}\s*|\n---|\Z)"
        m = re.search(pattern, report, re.DOTALL)
        if m:
            text = m.group(1).strip()
            # 去掉多余换行
            return re.sub(r"\s+", " ", text)[:200]
        return ""

    @staticmethod
    def _extract_list(report: str, title: str) -> list:
        """提取报告中指定标题下的有序列表项。"""
        import re
        pattern = rf"(?:#{1,4}\s*|\*\*){re.escape(title)}[\s\S]*?(?:\n#{1,4}\s*|\n---|\Z)"
        m = re.search(pattern, report, re.DOTALL)
        if not m:
            return []
        block = m.group(0)
        items = re.findall(r"^\s*\d+[.、]\s*(.+)$", block, re.MULTILINE)
        return [i.strip() for i in items if i.strip()]

    def _format_planner_event(self, state: Dict | None) -> Dict:
        """格式化 Planner 节点事件"""
        if not state:
            return {
                "type": "status",
                "stage": "planner",
                "message": "规划节点执行中"
            }

        plan = state.get("plan", [])

        return {
            "type": "plan",
            "stage": "plan_created",
            "message": f"执行计划已制定，共 {len(plan)} 个步骤",
            "plan": plan
        }

    def _format_executor_event(self, state: Dict | None) -> Dict:
        """格式化 Executor 节点事件"""
        if not state:
            return {
                "type": "status",
                "stage": "executor",
                "message": "执行节点运行中"
            }

        plan = state.get("plan", [])
        past_steps = state.get("past_steps", [])

        if past_steps:
            last_step, _ = past_steps[-1]
            return {
                "type": "step_complete",
                "stage": "step_executed",
                "message": f"步骤执行完成 ({len(past_steps)}/{len(past_steps) + len(plan)})",
                "current_step": last_step,
                "remaining_steps": len(plan)
            }
        else:
            return {
                "type": "status",
                "stage": "executor",
                "message": "开始执行步骤"
            }

    def _format_replanner_event(self, state: Dict | None) -> Dict:
        """格式化 Replanner 节点事件"""
        if not state:
            return {
                "type": "status",
                "stage": "replanner",
                "message": "评估节点运行中"
            }

        response = state.get("response", "")
        plan = state.get("plan", [])

        if response:
            # 已生成最终响应
            return {
                "type": "report",
                "stage": "final_report",
                "message": "最终报告已生成",
                "report": response
            }
        else:
            # 重新规划
            return {
                "type": "status",
                "stage": "replanner",
                "message": f"评估完成，{'继续执行剩余步骤' if plan else '准备生成最终响应'}",
                "remaining_steps": len(plan)
            }


# 全局单例
aiops_service = AIOpsService()
