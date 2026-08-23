# 前端工程（Vue 3 + TypeScript + Vite）

企业智能助手的前端，基于 **Vue 3 + TypeScript + Vite** 组件化重构，替换原来的原生 JS 静态页面。

## 技术栈

- **Vue 3**：组合式 API（`<script setup>`）+ 组件化开发
- **TypeScript**：全程类型约束
- **Vite**：开发热更新 + 生产构建
- **Pinia**：全局状态管理（会话、链路演示）
- **Vue Router**：SPA 路由（对话 / AIOps / 演示 / 图谱）
- **Composable**：`useSSE`（SSE 流式封装）、`useMarkdown`、`useGraph` 复用逻辑

## 目录结构

```
frontend/
├── index.html            # 入口（CDN 加载 vis-network）
├── vite.config.ts        # Vite 配置（/api 代理到后端）
├── src/
│   ├── main.ts           # 应用入口
│   ├── App.vue           # 布局骨架（侧边栏 + 路由出口）
│   ├── router/           # 路由
│   ├── stores/           # Pinia：chat / demo
│   ├── views/            # 页面：ChatView / AIOpsView / DemoView / GraphView
│   ├── components/       # 组件：Sidebar / ChatMessage / DemoStepCard ...
│   ├── composables/      # 逻辑复用：useSSE / useMarkdown / useGraph
│   └── assets/           # 全局样式
```

## 开发（热更新）

```bash
cd frontend
npm install
npm run dev        # 默认 http://localhost:5173，/api 代理到后端 9900
```

开发时需先启动后端服务（`make start` 或 `start.bat`），Vite 会把 `/api` 请求代理到 `http://127.0.0.1:9900`。

## 生产构建

```bash
npm run build      # 输出到 frontend/dist
```

构建产物由后端 FastAPI 托管。启动后端后访问 `http://localhost:9900` 即为 Vue 应用（`app/main.py` 会优先挂载 `frontend/dist`）。
