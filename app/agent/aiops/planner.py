"""
Planner 节点：制定执行计划
基于 LangGraph 官方教程实现
"""

from textwrap import dedent
from typing import Dict, Any, List
from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, Field
from loguru import logger

from app.config import config
from app.core.llm_factory import llm_factory
from app.tools import DEFAULT_LOCAL_AGENT_TOOLS, retrieve_knowledge
from app.agent.mcp_client import get_mcp_client_with_retry
from .state import PlanExecuteState
from .utils import format_tools_description


class Plan(BaseModel):
    """计划的输出格式"""
    steps: List[str] = Field(
        description="完成任务所需的不同步骤。这些步骤应该按顺序执行，每一步都建立在前一步的基础上。"
    )


# Planner 提示词
planner_prompt = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            dedent("""
                作为一个专家级别的规划者，你需要将复杂的任务分解为可执行的步骤。

                可用工具列表（用于制定计划时参考）：

                {tools_description}

                注意：你的职责是制定计划，实际的工具调用由 Executor 负责执行。

                {experience_context}

                对于给定的任务，请创建一个简单的、逐步的计划来完成它。计划要求：
                - **步骤数量尽量精简，最多不超过 4 步**，避免多余的重复查询
                - 将任务分解为逻辑上独立的步骤
                - 每个步骤必须明确使用上面列出的**真实存在的工具**，不要编造工具名，最好能同时提供工具执行所需要的参数
                - 步骤之间应该有清晰的依赖关系
                - 步骤描述要具体、可操作
                - **如果有相关经验文档，请参考其中的方法和步骤制定计划**

                示例输入："分析当前系统是否运行正常，并排查告警原因"
                示例输出：
                步骤1: 使用 query_prometheus_alerts 工具查询当前系统的活跃告警清单
                步骤2: 如果存在告警，使用 query_cpu_metrics 和 query_memory_metrics 查询受影响服务的性能指标
                步骤3: 使用 search_topic_by_service_name 查找服务对应日志主题，再用 search_log 查询错误日志证据
                步骤4: 综合告警、指标、日志证据，生成结构化诊断报告
            """).strip(),
        ),
        ("placeholder", "{messages}"),
    ]
)


async def planner(state: PlanExecuteState) -> Dict[str, Any]:
    """
    规划节点：根据用户输入生成执行计划

    流程：
    1. 先查询内部文档，获取相关经验和最佳实践
    2. 基于经验文档和可用工具制定执行计划
    """
    logger.info("=== Planner：制定执行计划 ===")

    input_text = state.get("input", "")
    logger.info(f"用户输入: {input_text}")

    try:
        # 步骤1: 查询内部文档获取相关经验（业务文档库）
        logger.info("查询内部文档，寻找相关经验...")
        experience_docs = ""
        try:
            # retrieve_knowledge 使用 response_format="content_and_artifact"
            # ainvoke() 只返回 content（字符串），不是元组
            context_str = await retrieve_knowledge.ainvoke({"query": input_text})
            if context_str and context_str.strip():
                experience_docs = context_str
                logger.info(f"找到相关经验文档，长度: {len(experience_docs)}")
            else:
                logger.info("未找到相关经验文档")
        except Exception as e:
            logger.warning(f"查询内部文档失败: {e}")

        # 步骤1.5: 从运维经验库检索历史同类告警的排查经验（处理-沉淀-复用闭环）
        ops_experience = ""
        try:
            from app.services.ops_experience_service import ops_experience_service
            hits = ops_experience_service.search_experience(input_text, top_k=3)
            if hits:
                ops_exp_parts = []
                for h in hits:
                    meta = h.get("metadata", {})
                    prefix = f"【告警类型】{meta.get('_alert_type', '未知')}　【服务】{meta.get('_service', '未知')}"
                    ops_exp_parts.append(f"{prefix}\n{h.get('content', '')}")
                ops_experience = "\n\n---\n\n".join(ops_exp_parts)
                logger.info(f"从运维经验库找到 {len(hits)} 条历史同类告警排查经验")
        except Exception as e:
            logger.warning(f"检索运维经验库失败: {e}")

        # 步骤1.6: 从运维知识图谱检索关联关系（告警->服务->依赖链->历史经验），GraphRAG 轻量版
        graph_context = ""
        try:
            from app.services.graph_service import get_ops_graph_service
            gs = get_ops_graph_service()
            # 用输入中的告警/服务关键词匹配图谱实体（取前几个词做关键词）
            graph_result = gs.search_relationships(input_text, max_depth=2, top_k=8)
            rels = graph_result.get("relationships", [])
            if rels:
                lines = []
                for r in rels:
                    lines.append(f"- {r['src']}({r['src_type']}) --{r['rel']}--> {r['dst']}({r['dst_type']})")
                graph_context = "\n".join(lines)
                logger.info(f"从运维知识图谱找到 {len(rels)} 条关联关系")
        except Exception as e:
            logger.warning(f"检索运维知识图谱失败: {e}")

        # 步骤2: 获取可用工具列表
        # 获取本地工具
        local_tools = list(DEFAULT_LOCAL_AGENT_TOOLS)

        # 获取 MCP 工具
        mcp_client = await get_mcp_client_with_retry()
        mcp_tools = await mcp_client.get_tools()

        # 合并所有工具
        all_tools = local_tools + mcp_tools
        logger.info(f"可用工具数量: 本地 {len(local_tools)} + MCP {len(mcp_tools)}")

        # 格式化工具描述
        tools_description = format_tools_description(all_tools)

        # 步骤3: 格式化经验文档上下文（业务文档经验 + 运维历史排查经验）
        experience_parts = []
        if experience_docs:
            experience_parts.append(dedent(f"""
                ## 相关经验文档

                以下是从知识库中检索到的相关经验和最佳实践，请参考这些经验制定执行计划：

                {experience_docs}
            """).strip())
        if ops_experience:
            experience_parts.append(dedent(f"""
                ## 历史同类告警排查经验（复用）

                以下是从运维经验库检索到的历史同类告警的排查流程、根因与处置建议。
                **优先参考这些经验**，同类告警可直接复用其排查步骤，避免重复排查：

                {ops_experience}
            """).strip())
        if graph_context:
            experience_parts.append(dedent(f"""
                ## 运维知识图谱关联关系（故障关联分析）

                以下是从运维知识图谱检索到的实体关联关系，帮助理解「告警影响哪些服务」「服务的依赖链」，
                在制定排查计划时可用于判断故障影响范围和级联关系：

                {graph_context}
            """).strip())
        experience_context = "\n\n---\n\n".join(experience_parts)

        # 步骤4: 创建 LLM 并生成计划（硅基流动 Qwen3.5-27B）
        llm = llm_factory.create_siliconflow_model(temperature=0)

        planner_chain = planner_prompt | llm.with_structured_output(Plan)

        # 调用 LLM 生成计划
        plan_result = await planner_chain.ainvoke({
            "messages": [("user", input_text)],
            "tools_description": tools_description,
            "experience_context": experience_context
        })

        # 提取步骤列表
        if isinstance(plan_result, Plan):
            plan_steps = plan_result.steps
        else:
            # 如果返回的是字典，提取 steps 字段
            plan_steps = plan_result.get("steps", [])  # type: ignore

        logger.info(f"计划已生成，共 {len(plan_steps)} 个步骤")
        for i, step in enumerate(plan_steps, 1):
            logger.info(f"  步骤{i}: {step}")

        return {"plan": plan_steps}

    except Exception as e:
        # 注意：不能用 f"...{e}..."，loguru 会把 {e} 当模板占位符，
        # 未传 e 参数时抛 KeyError，掩盖真实异常。先转字符串再拼接。
        err_msg = str(e)
        logger.error("生成计划失败: " + err_msg, exc_info=True)
        # 返回一个默认计划
        return {
            "plan": [
                "收集相关信息",
                "分析数据",
                "生成报告"
            ]
        }
