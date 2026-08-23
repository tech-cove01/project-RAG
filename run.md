#  启动 Milvus 向量数据库（Docker Compose）
docker compose -f vector-database.yml up -d

#  启动 Redis（可选，用于会话级分布式语义缓存；未启动时自动回退到进程内缓存）
# Windows 可用 Memurai / Redis for Windows，或 Docker： docker run -d -p 6379:6379 redis
# 默认连接 localhost:6379，可在 .env 配置 REDIS_HOST / REDIS_PORT / REDIS_PASSWORD

#  等待 Milvus 启动完成（约 5-10 秒）
timeout /t 10

#  启动 MCP 服务
# 启动 CLS 日志查询服务（新开一个 PowerShell 窗口）
python mcp_servers/cls_server.py

# 启动 Monitor 监控服务（新开一个 PowerShell 窗口）
python mcp_servers/monitor_server.py

#  启动 FastAPI 主服务（新开一个 PowerShell 窗口）
# 注意：日志会自动输出到 logs\app_YYYY-MM-DD.log
python -m uvicorn app.main:app --host 0.0.0.0 --port 9900

# 上传文档到向量库（新开一个 PowerShell 窗口）
# 等待服务启动完成后执行
# 支持多种格式：txt / md / pdf / 图片(png,jpg,jpeg,bmp,gif,webp)
# 上传后会自动触发数据清洗：PDF 结构化解析、图片 OCR / 视觉描述、文本去噪去重
timeout /t 5
python -c "import requests, os, time; [requests.post('http://localhost:9900/api/upload', files={'file': open(f'aiops-docs/{f}', 'rb')}) or time.sleep(1) for f in os.listdir('aiops-docs') if f.endswith(('.md', '.txt', '.pdf'))]"

# 也可通过网页端上传（支持更多格式）
# 打开 http://localhost:9900 → 点击输入框左侧「上传文件」→ 选择 PDF / 图片 / 文档
```

### 数据清洗说明

上传的文件在入库前会经过 `app/services/data_cleaning_service.py` 自动清洗，无需手动调用：

- **PDF**：有文本层直接提取（不浪费 OCR），扫描件才走 OCR 分支；表格双形态输出（`table_md` + `table_summary`）。
- **图片**（png/jpg/jpeg/bmp/gif/webp）：无文本时调用视觉模型（智谱 GLM）生成描述，自动降级容错（VLM 限流 429 时跳过描述、不中断主流程）。
- **文本 / Markdown**：合并空行、去全角空格、合并断词、标点归一、余弦去重。

清洗结果由 `_assemble_cleaned_text` 统一组装为文本，再交给 DocumentSplitter 切分、向量化并写入 Milvus，最终用于检索增强问答。
### 访问服务
- **Web 界面**: http://localhost:9900
- **API 文档**: http://localhost:9900/docs
- **可观测指标**: http://localhost:9900/api/metrics（缓存命中率 / Token 节省 / 降级率 / 高频Q&A / 经验库条数）
- **清空会话缓存**: `DELETE /api/metrics/cache`（维护/重置入口）

python tests/test_clean.py
