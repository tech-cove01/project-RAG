# Agentic RAG 智能运维平台 · 项目展示

基于 LangGraph 的 Agentic RAG AIOps 平台的静态展示页面。

## 📄 页面内容

- **概览** — 项目定位与关键指标
- **核心亮点** — 5 条个人职责亮点（诊断工作流 / 经验闭环 / 多级缓存 / 智能降级与可观测 / 知识图谱）
- **系统架构** — 架构图（`architecture/` 文件夹放置原型图）
- **技术栈** — Python · FastAPI · LangChain · LangGraph · MCP · Redis · Milvus · SQLite · vis-network · Dify
- **运行实录** — 演示截图 / 录屏（材料整理中）

## 📁 目录结构

```
Agentic-RAG-display/
├── index.html        # 展示主页
├── styles.css        # 样式
├── script.js         # 交互
├── README.md         # 本说明
└── architecture/     # 系统架构原型图（待放入）
```

## 🖥️ 本地预览

直接用浏览器打开 `index.html` 即可（纯静态，无需构建）。

```bash
# 或启动一个本地静态服务器
python -m http.server 8000 --directory Agentic-RAG-display
# 访问 http://localhost:8000
```

## 🚀 部署到 GitHub Pages

页面部署在该仓库的 `Agentic-RAG-display` 分支下，可通过 GitHub Pages 对外访问。

## 🔖 技术栈

Python · FastAPI · LangChain · LangGraph · MCP · Redis · Milvus · SQLite · vis-network · Dify
