# MCP Servers

为 AIOps 智能诊断提供日志查询和监控数据工具。

## 📚 服务列表

### CLS Server (`cls_server.py`)
**日志查询服务** - 端口 8003

**核心工具：**
- `get_current_timestamp` - 获取当前时间戳
- `get_topic_info_by_name` - 查询日志主题
- `search_log` - 日志搜索
- `search_service_logs` - 服务日志查询（支持级别筛选）
- `analyze_log_pattern` - 日志模式分析

### Monitor Server (`monitor_server.py`)
**监控数据服务** - 端口 8004

**数据来源：psutil 本机真实采集**（CPU / 内存 / 磁盘 / 进程均为操作系统实时数据）

**核心工具：**
- `query_cpu_metrics` - CPU 使用率查询（psutil 匹配本机真实进程或全机指标，采集后写入图谱）
- `query_memory_metrics` - 内存使用查询（psutil 匹配本机真实进程或全机指标，采集后写入图谱）
- `query_prometheus_alerts` - 活跃告警查询（基于本机真实指标与阈值动态判定，写入图谱）
- `query_knowledge_graph` - **运维知识图谱查询**（围绕告警/服务/指标/经验展开 1~2 跳关联关系，故障关联分析）

## 🚀 快速开始

### 安装依赖
```bash
pip install fastmcp psutil
```

### 启动服务

**方式一：使用 Makefile（推荐）**
```bash
make mcp-start   # 启动所有 MCP 服务
make mcp-stop    # 停止所有 MCP 服务
make mcp-status  # 查看服务状态
```

**方式二：手动启动**
```bash
python mcp_servers/cls_server.py
python mcp_servers/monitor_server.py
```

## 💡 使用示例

### AIOps 诊断场景

```
用户: data-sync-service 出现告警，请排查

Agent 自动执行:
1. list_all_services() → 查看所有服务状态
2. get_service_info("data-sync-service") → 获取服务详情
3. query_cpu_metrics("data-sync-service") → CPU 趋势分析
4. search_service_logs("data-sync-service", level="error") → 错误日志
5. analyze_log_pattern("data-sync-service") → 日志模式分析
6. search_historical_tickets(service_name="data-sync-service") → 历史工单
7. 综合分析 → 生成诊断报告和修复建议
```

### 工具参数示例

**查询 CPU 指标：**
```python
query_cpu_metrics(
    service_name="data-sync-service",
    start_time="2024-02-14 02:00:00",
    interval="1m"
)
```

**搜索错误日志：**
```python
search_service_logs(
    service_name="data-sync-service",
    log_level="error",
    keyword="timeout",
    limit=100
)
```

**搜索历史工单：**
```python
search_historical_tickets(
    service_name="data-sync-service",
    issue_type="cpu",
    limit=10
)
```

## 🔧 高级配置

### 数据来源说明

- **Monitor Server（`monitor_server.py`）**：已接入 **psutil 本机真实采集**，
  CPU / 内存 / 磁盘 / 进程均为操作系统实时数据；`query_prometheus_alerts` 基于
  本机真实指标与阈值规则动态判定告警，返回数据含 `data_source: "psutil"` 标识。
- **运维知识图谱（轻量 SQLite 图存储）**：`query_knowledge_graph` 围绕告警/服务/指标/经验
  四类实体建图，来源包括服务拓扑配置、aiops-docs 运维文档、monitor 实时采集、经验沉淀闭环；
  支持 1~2 跳关联查询与子图展开，弥补向量检索无法处理的关系查询。
- **CLS Server（`cls_server.py`）**：日志部分仍为模拟数据（本地无真实日志存储）。

### 接入真实 API

接入真实日志/监控 API 步骤：

**腾讯云 CLS：**
```bash
# 安装 SDK
pip install tencentcloud-sdk-python

# 配置环境变量
export TENCENTCLOUD_SECRET_ID="your-id"
export TENCENTCLOUD_SECRET_KEY="your-key"

# 在 cls_server.py 中集成
from tencentcloud.cls.v20201016 import cls_client
```

**其他监控系统：**
- Prometheus
- Grafana
- 云监控（腾讯云/阿里云/AWS）
- 自建监控平台

### 自定义 Mock 数据

Monitor Server 已使用 psutil 真实采集；如需模拟特定故障场景（如演示 CPU 突增告警），
可临时调整 `monitor_server.py` 中 `ALERT_RULES` 的阈值，或为 CLS Server 编写模拟数据。

## 📚 参考资料

- [FastMCP 文档](https://github.com/jlowin/fastmcp)
- [MCP 协议](https://modelcontextprotocol.io/)
- [LangGraph 文档](https://langchain-ai.github.io/langgraph/)
- [主项目 README](../README.md)

---

**注意**: Monitor Server 已接入 psutil 本机真实采集；CLS Server 日志部分仍为模拟数据，生产环境需配置真实 API。
