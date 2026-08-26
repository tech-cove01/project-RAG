"""FastAPI 应用入口

主应用程序，配置路由、中间件、静态文件等
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from contextlib import asynccontextmanager
import os

from app.config import config
from loguru import logger
from app.api import chat, health, file, aiops, demo, metrics
from app.core.milvus_client import milvus_manager


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    # 启动时执行
    logger.info("=" * 60)
    logger.info(f"🚀 {config.app_name} v{config.app_version} 启动中...")
    logger.info(f"📝 环境: {'开发' if config.debug else '生产'}")
    logger.info(f"🌐 监听地址: http://{config.host}:{config.port}")
    logger.info(f"📚 API 文档: http://{config.host}:{config.port}/docs")
    
    # 连接 Milvus
    logger.info("🔌 正在连接 Milvus...")
    milvus_manager.connect()
    logger.info("✅ Milvus 连接成功")
    
    logger.info("=" * 60)
    
    yield
    
    # 关闭时执行
    logger.info("🔌 正在关闭 Milvus 连接...")
    milvus_manager.close()
    logger.info(f"👋 {config.app_name} 关闭")


# 创建 FastAPI 应用
app = FastAPI(
    title=config.app_name,
    version=config.app_version,
    description="基于 LangChain 的企业智能问答与 AIOps 智能运维系统",
    lifespan=lifespan
)

# 配置 CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 生产环境应该限制具体域名
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册路由
app.include_router(health.router, tags=["健康检查"])
app.include_router(chat.router, prefix="/api", tags=["对话"])
app.include_router(file.router, prefix="/api", tags=["文件管理"])
app.include_router(aiops.router, prefix="/api", tags=["AIOps智能运维"])
app.include_router(demo.router, prefix="/api", tags=["链路演示"])
app.include_router(metrics.router, prefix="/api", tags=["系统可观测/指标"])

# 挂载静态文件
# 优先使用 Vue 前端构建产物（frontend/dist），否则回退到旧版静态目录
static_dir = "static"
frontend_dist = "frontend/dist"
vue_index = os.path.join(frontend_dist, "index.html")

if os.path.exists(vue_index):
    # Vue 前端已构建，挂载构建产物为根路径（SPA history 模式）
    # 先挂载 assets 等静态资源目录，确保 /assets/xxx.js 能返回真实文件
    app.mount("/assets", StaticFiles(directory=os.path.join(frontend_dist, "assets")), name="vue-assets")

    @app.get("/")
    async def root():
        return FileResponse(vue_index)

    @app.get("/{path:path}")
    async def spa_fallback(path: str):
        """SPA 路由回退：仅对无扩展名的路径返回 index.html，
        静态资源（assets 等）由上面的 mount 处理，/api、/static、/docs 返回 404"""
        if path.startswith("api/") or path.startswith("static/") or path.startswith("docs"):
            from fastapi.responses import JSONResponse
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        # 如果路径带文件扩展名（且不是 SPA 路由），尝试从 dist 读取真实文件
        if "." in path.split("/")[-1]:
            candidate = os.path.join(frontend_dist, path)
            if os.path.isfile(candidate):
                return FileResponse(candidate)
            from fastapi.responses import JSONResponse
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        # 无扩展名 → SPA 前端路由，返回 index.html
        return FileResponse(vue_index)
else:
    # 回退到旧版静态前端
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/")
    async def root():
        """返回首页"""
        index_path = os.path.join(static_dir, "index.html")
        if os.path.exists(index_path):
            return FileResponse(index_path)
        return {
            "message": f"Welcome to {config.app_name} API",
            "version": config.app_version,
            "docs": "/docs"
        }


if __name__ == "__main__":
    import uvicorn
    
    uvicorn.run(
        "app.main:app",
        host=config.host,
        port=config.port,
        reload=config.debug,
        log_level="info"
    )
