# Agentic RAG · AIOps 智能运维平台

> 基于 LangGraph 的 Agentic RAG AIOps 全栈平台：RAG 知识问答 + Plan-Execute-Replan 故障诊断双工作流，打通知识库、Prometheus 指标、日志与 MCP 工具，实现问题自动应答与故障智能排查。

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.109+-green.svg)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-latest-orange.svg)](https://www.langchain.com/)
[![Vue3](https://img.shields.io/badge/Vue-3.4+-brightgreen.svg)](https://vuejs.org/)
[![MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

<div align="center">
<a href="https://tech-cove01.github.io/project-RAG/">🚀 在线项目展示</a> ·
<a href="https://github.com/tech-cove01/project-RAG">📦 GitHub 仓库</a>
</div>

## ✨ 核心特性

- 🧠 **Agentic RAG 问答** - 基于 LangGraph 构建问答 Agent，混合检索 + Rerank 精排，支持无答案识别（相似度阈值粗筛 + LLM 语义判断双层拒答，不编造）
- 🔧 **AIOps 故障诊断** - Plan-Execute-Replan 双工作流，自动制定计划、智能调用工具、动态重规划，故障响应压缩至约 2 分钟，防止推理死循环
- 📚 **多模态 RAG 数据接入** - 支持 PDF、图片、表格，全自动去噪清洗、语义边界分块、加密 PDF 安全跳过；解决图片型 PDF 入库 OCR 死锁；已入库 **90 个多格式文档、2199 个分片**（含单份 106 页图片型 PDF）
- 🧭 **检索质量评估体系** - 自动构建评估集，输出 HTML 报告并保存历史快照，支持优化前后对比
- 🔁 **运维经验自学习闭环** - 「处理 → 沉淀 → 复用」经验库，诊断后自动沉淀告警特征与排查步骤，同类告警直接复用
- 🕸️ **运维知识图谱** - 基于 SQLite 构建（8 服务 + 13 依赖边），BFS 关联检索，经验沉淀自动写回
- ⚡ **多级缓存** - Redis + Milvus 三级缓存，重复请求命中率 100%，时延降低 99.98%
- 🛡️ **智能降级** - LLM 异常时自动降级为规则模板诊断，保障服务可用性

## 🛠️ 技术栈

| 层 | 技术 |
|----|------|
| **后端框架** | Python · FastAPI · LangChain · LangGraph |
| **前端** | Vue 3 · TypeScript · Vite · Pinia · Vue Router · vis-network |
| **LLM** | 硅基流动（Qwen 系列，OpenAI 兼容） |
| **嵌入模型** | BGE-M3（1024 维，免费） |
| **重排模型** | bge-reranker（交叉编码精排） |
| **向量库** | Milvus（Dense + BM25 混合检索） |
| **缓存** | Redis |
| **图谱/存储** | SQLite |
| **工具协议** | MCP（Prometheus 指标、日志、监控） |

## 📚 多模态数据接入

支持多种格式文档，全自动完成去噪清洗 → 语义分块 → 向量化入库：

| 维度 | 说明 |
|------|------|
| **支持格式** | PDF（含纯图片/扫描件）、Markdown、TXT、图片、表格 |
| **清洗能力** | 全自动去噪、页眉页脚处理、加密 PDF 安全跳过、跨页段落/表格续接 |
| **分块策略** | 按语义边界分块，控制重叠度（默认 chunk 800 / overlap 100） |
| **OCR 兜底** | 图片型 PDF 走本地 RapidOCR 提取文字，单页超时自动跳过（解决死锁） |
| **入库规模** | 已入库 **90 个多格式文档、2199 个分片**（含单份 106 页图片型 PDF） |

## 🚀 快速开始

### 环境要求

- Python 3.10+
- 硅基流动 API Key（[获取地址](https://cloud.siliconflow.cn/)，免费模型即可）
- Docker（用于 Milvus 向量库）

### Windows 一键启动（推荐）

```powershell
# 1. 克隆项目并安装依赖
git clone https://github.com/tech-cove01/project-RAG.git
cd project-RAG
uv venv
.venv\Scripts\activate
uv pip install -e .

# 2. 配置 .env
# 编辑 .env 文件，填入硅基流动 API Key（SiliconFlow）
notepad .env

# 3. 启动服务
.\start-windows.bat
```

### Linux/macOS 一键启动

```bash
# 1. 克隆并安装
git clone https://github.com/tech-cove01/project-RAG.git
cd project-RAG
uv venv && source .venv/bin/activate && uv pip install -e .

# 2. 配置 .env（填入 SiliconFlow API Key）
vim .env

# 3. 一键初始化 + 启动
make init
make start
```

### 访问服务

- **Web 工作台**: http://localhost:9900
- **API 文档**: http://localhost:9900/docs

## 📡 API 接口

| 功能 | 方法 | 路径 | 说明 |
|------|------|------|------|
| 普通对话 | POST | `/api/chat` | RAG 问答（一次性返回） |
| 流式对话 | POST | `/api/chat_stream` | SSE 流式输出 |
| AIOps 诊断 | POST | `/api/aiops` | 自动故障诊断（流式） |
| 文件上传 | POST | `/api/upload` | 上传并索引文档 |
| 健康检查 | GET | `/api/health` | 服务状态检查 |

## 🏗️ 系统架构

```
用户 / Web 前端 (Vue3 + TS)
        │
        ├── RAG 问答 Agent ──────── Dense+BM25 → RRF → Rerank → 无答案识别
        │                              │
        └── Plan-Execute-Replan ── 多级缓存 → MCP 工具 → 经验沉淀 → 知识图谱
                                    │
                          Milvus 向量库 · Redis 缓存 · SQLite 图谱
```

## 📊 检索质量评估

基于手写真实用户风格评估集，对比多种检索链路，详见 [检索效果评估报告](https://tech-cove01.github.io/project-RAG/retrieval_report.html)：

| 检索链路 | Recall@5 | MRR@5 | 无关拒答率 |
|---------|----------|-------|-----------|
| 纯 Dense | 86.7% | 0.602 | 0% |
| 纯 BM25 | 6.7% | 0.022 | 100% |
| Dense+BM25+RRF | 86.7% | 0.613 | 0% |
| **RRF+Rerank（完整链路）** | **93.3%** | **0.656** | 0% |

> 完整评估报告与历史对比：点击上方链接查看。

## 📁 项目结构

```
project-RAG/
├── app/                        # 应用核心
│   ├── main.py                 # FastAPI 入口
│   ├── config.py               # 配置管理
│   ├── api/                    # API 路由（chat / aiops / file / health）
│   ├── services/               # 业务服务（RAG / AIOps / 向量 / 检索）
│   ├── agent/                  # Agent 模块（Planner / Executor / Replanner）
│   ├── tools/                  # Agent 工具集（知识检索 / 指标查询）
│   ├── core/                   # 核心组件（LLM / Milvus / Redis）
│   └── models/                 # 数据模型
├── frontend/                   # Vue3 + TS 前端工程
├── mcp_servers/                # MCP 服务器（日志 / 监控）
├── aiops-docs/                 # 运维知识库
├── docs/architecture/          # 在线展示页
├── benchmark/                  # 检索质量评估体系
├── scripts/                    # 工具脚本
└── README.md                   # 项目说明
```

## ⚙️ 配置说明（`.env`）

```bash
# 硅基流动 LLM（OpenAI 兼容）
SILICONFLOW_API_KEY=your-key
SILICONFLOW_MODEL=Qwen/Qwen3.5-27B        # AIOps 生成模型
SILICONFLOW_RAG_MODEL=Qwen/Qwen3-8B       # RAG 问答模型（免费）

# 嵌入模型（硅基流动 BGE-M3，免费 1024 维）
EMBEDDING_PROVIDER=siliconflow

# Milvus
MILVUS_HOST=localhost
MILVUS_PORT=19530

# RAG
RAG_TOP_K=3
CHUNK_MAX_SIZE=800
CHUNK_OVERLAP=100
```

## 🎯 AIOps 智能运维

基于 **Plan-Execute-Replan** 模式实现自动故障诊断：

```
1. Planner 制定计划 → 生成 4-6 个诊断步骤
2. Executor 执行步骤 → 调用 MCP 工具（日志查询、监控数据、指标）
3. Replanner 评估结果 → 决定继续 / 调整 / 生成报告
4. 输出诊断报告 → 根因分析 + 运维建议，并沉淀入经验库
```

## 📚 参考资源

- [LangGraph Plan-and-Execute](https://langchain-ai.github.io/langgraph/tutorials/plan-and-execute/)
- [SiliconFlow](https://cloud.siliconflow.cn/)
- [Milvus](https://milvus.io/)
- [MCP 协议](https://modelcontextprotocol.io/)

## 📄 许可证

[MIT License](LICENSE)
