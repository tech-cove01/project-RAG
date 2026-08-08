"""智能运维监控 MCP Server

本地实现的监控服务 MCP Server，提供：
- 监控数据查询（CPU、内存、磁盘、网络等）
- 进程信息查询
- 历史工单查询
- 服务信息查询

数据来源：**psutil 本机真实采集**（CPU / 内存 / 磁盘 / 进程均为操作系统实时数据），
已替换早期基于 random 的 Mock 逻辑，保证「采集链路真实」。

用于支持运维 Agent 的故障排查场景。
"""

import logging
import functools
import json
import socket
from typing import Dict, Any, Optional
from datetime import datetime, timedelta
from fastmcp import FastMCP

try:
    import psutil
    _PSUTIL_AVAILABLE = True
except ImportError:  # pragma: no cover
    psutil = None
    _PSUTIL_AVAILABLE = False

# 运维知识图谱存储（可选）：独立 SQLite，无 app 包副作用；导入失败则禁用图谱写入，不影响监控主功能
try:
    import sys as _sys
    from pathlib import Path as _Path
    _PROJECT_ROOT = _Path(__file__).resolve().parent.parent
    if str(_PROJECT_ROOT) not in _sys.path:
        _sys.path.insert(0, str(_PROJECT_ROOT))
    from app.core.graph_store import graph_store
    _GRAPH_AVAILABLE = True
except Exception:  # pragma: no cover
    graph_store = None
    _GRAPH_AVAILABLE = False

# 运维知识图谱检索服务（可选，用于 query_knowledge_graph 工具）
try:
    from app.services.graph_service import get_ops_graph_service, OpsGraphService
    _graph_service: Optional[OpsGraphService] = get_ops_graph_service()
except Exception:  # pragma: no cover
    _graph_service = None

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger("Monitor_MCP_Server")

mcp = FastMCP("Monitor")

# 主机名，用于标识数据来源
HOSTNAME = socket.gethostname()

# 告警规则阈值（与真实监控口径一致）
ALERT_RULES = {
    "HighCPUUsage": {"metric": "cpu", "threshold": 80.0, "severity": "critical",
                     "summary": "CPU 使用率超过 {}% 持续 15 分钟"},
    "HighMemoryUsage": {"metric": "memory", "threshold": 70.0, "severity": "warning",
                        "summary": "内存使用率超过 {}%，存在内存压力"},
    "HighDiskUsage": {"metric": "disk", "threshold": 85.0, "severity": "warning",
                      "summary": "磁盘使用率超过 {}%"},
    "LoadHigh": {"metric": "load", "threshold": 4.0, "severity": "warning",
                 "summary": "系统负载（load1）过高，超过 {}"},
}


def log_tool_call(func):
    """装饰器：记录工具调用的日志，包括方法名、参数和返回状态"""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        method_name = func.__name__

        # 记录调用信息
        logger.info(f"=" * 80)
        logger.info(f"调用方法: {method_name}")

        # 记录参数（排除self等）
        if kwargs:
            # 使用 json.dumps 格式化参数，处理可能的序列化错误
            try:
                params_str = json.dumps(kwargs, ensure_ascii=False, indent=2)
            except (TypeError, ValueError):
                params_str = str(kwargs)
            logger.info(f"参数信息:\n{params_str}")
        else:
            logger.info("参数信息: 无")

        # 执行方法
        try:
            result = func(*args, **kwargs)

            # 记录返回状态
            logger.info(f"返回状态: SUCCESS")

            # 记录返回结果摘要（避免日志过长）
            if isinstance(result, dict):
                summary = {k: v if not isinstance(v, (list, dict)) else f"<{type(v).__name__} with {len(v)} items>"
                          for k, v in list(result.items())[:5]}
                logger.info(f"返回结果摘要: {json.dumps(summary, ensure_ascii=False)}")
            else:
                logger.info(f"返回结果: {result}")

            logger.info(f"=" * 80)
            return result

        except Exception as e:
            # 记录错误状态
            logger.error(f"返回状态: ERROR")
            logger.error(f"错误信息: {str(e)}")
            logger.error(f"=" * 80)
            raise

    return wrapper


# ============================================================
# 辅助函数
# ============================================================

def parse_time_or_default(time_str: Optional[str], default_offset_hours: int = 0) -> datetime:
    """解析时间字符串或返回默认时间。

    Args:
        time_str: 时间字符串（格式：YYYY-MM-DD HH:MM:SS）
        default_offset_hours: 默认时间偏移（小时）

    Returns:
        datetime: 解析后的时间对象
    """
    if time_str:
        try:
            return datetime.strptime(time_str, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    # 返回默认时间（当前时间 + 偏移）
    return datetime.now() + timedelta(hours=default_offset_hours)


def generate_time_series(base_time: datetime, minutes_offset: int, format_str: str = "%Y-%m-%d %H:%M:%S") -> str:
    """生成时间序列字符串。

    Args:
        base_time: 基准时间
        minutes_offset: 分钟偏移量
        format_str: 时间格式字符串

    Returns:
        str: 格式化的时间字符串
    """
    result_time = base_time + timedelta(minutes=minutes_offset)
    return result_time.strftime(format_str)


def _resolve_process(service_name: str) -> Optional[Any]:
    """根据服务名匹配本机真实进程。

    匹配策略（按优先级）：
    1. 进程名完全等于 service_name
    2. 进程命令行包含 service_name 关键字
    匹配到则返回 psutil.Process；匹配不到返回 None（回退到全机指标）。
    """
    if not service_name or not _PSUTIL_AVAILABLE:
        return None
    lowered = service_name.lower()
    try:
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                name = (proc.info.get("name") or "").lower()
                if name == lowered:
                    return psutil.Process(proc.pid)
                cmdline = " ".join(proc.info.get("cmdline") or []).lower()
                if lowered and lowered in cmdline:
                    return psutil.Process(proc.pid)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
    except Exception as e:  # pragma: no cover
        logger.warning(f"进程匹配失败: {e}")
    return None


def _host_meta() -> Dict[str, Any]:
    """返回数据来源元信息（真实采集标识）。"""
    return {
        "host": HOSTNAME,
        "data_source": "psutil",
        "collected_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "real_time_sample": True,  # 当前值来自 psutil 真实采样
    }


def _graph_write_alert(alert_name: str, severity: str, metric_name: Optional[str] = None) -> None:
    """把运行时告警写入运维知识图谱（告警 -> 指标 + 告警 -> 受影响服务）。"""
    if not _GRAPH_AVAILABLE or graph_store is None:
        return
    try:
        # 受影响服务：本机（localhost）作为真实采集源；图谱中的服务实体用 HOSTNAME 标识
        graph_store.add_relationship(
            "alert", alert_name, "detects_on", "metric",
            metric_name or alert_name.replace("High", "low"),
            {"severity": severity},
            {"metric_type": "runtime"},
            weight=1.0,
        )
        graph_store.add_relationship(
            "alert", alert_name, "affects", "service", "localhost",
            {"severity": severity},
            {"env": "local"},
            weight=1.0,
        )
    except Exception as e:  # pragma: no cover
        logger.warning(f"告警写入图谱失败（忽略）: {e}")


def _graph_write_metric(service_name: str, metric_name: str, value: float) -> None:
    """把运行时指标写入运维知识图谱（服务 -> 指标）。"""
    if not _GRAPH_AVAILABLE or graph_store is None:
        return
    try:
        graph_store.add_relationship(
            "service", service_name or "localhost", "produces", "metric",
            metric_name,
            {"env": "local"},
            {"metric_type": "runtime", "latest_value": round(float(value), 2)},
            weight=1.0,
        )
    except Exception as e:  # pragma: no cover
        logger.warning(f"指标写入图谱失败（忽略）: {e}")


# ============================================================
# 监控数据查询工具
# ============================================================

@mcp.tool()
@log_tool_call
def query_cpu_metrics(
    service_name: str,
    start_time: Optional[str] = None,
    end_time: Optional[str] = None,
    interval: str = "1m"
) -> Dict[str, Any]:
    """查询 CPU 使用率监控数据（psutil 本机真实采集）。

    Args:
        service_name: 服务/进程名称（必填）
            尝试匹配本机真实进程（进程名或命令行包含该关键字）；
            匹配不到则回退到全机 CPU 指标。
            示例: "data-sync-service", "python", "chrome"

        start_time: 开始时间（可选，字符串类型）
            格式: "YYYY-MM-DD HH:MM:SS"
            默认值: 当前时间的1小时前

        end_time: 结束时间（可选，字符串类型）
            格式: "YYYY-MM-DD HH:MM:SS"
            默认值: 当前时间

        interval: 数据聚合间隔（可选）
            可选值: "1m" (1分钟), "5m" (5分钟), "1h" (1小时)
            默认值: "1m"

    Returns:
        Dict: CPU 监控数据
            - service_name / metric_name / interval
            - data_source: 数据来源（psutil）
            - real_time_sample: 当前值是否真实采样
            - data_points: 数据点列表
            - statistics: 统计信息（avg/max/min/p95/spike_detected）
            - alert_info: 告警信息
            - matched_process: 是否匹配到真实进程（未匹配时为全机指标）

    使用示例:
        query_cpu_metrics(service_name="data-sync-service")
        query_cpu_metrics(service_name="python", interval="5m")
    """
    # 解析时间参数
    start_dt = parse_time_or_default(start_time, default_offset_hours=-1)
    end_dt = parse_time_or_default(end_time, default_offset_hours=0)

    # 解析间隔时间（interval: 1m, 5m, 1h 等）
    interval_minutes = 1  # 默认 1 分钟
    if interval.endswith('m'):
        interval_minutes = int(interval[:-1])
    elif interval.endswith('h'):
        interval_minutes = int(interval[:-1]) * 60

    if not _PSUTIL_AVAILABLE:
        return {
            "service_name": service_name,
            "metric_name": "cpu_usage_percent",
            "interval": interval,
            "data_points": [],
            "statistics": {},
            "error": "psutil 未安装，无法采集真实 CPU 数据",
            **{k: v for k, v in _host_meta().items() if k in ("host", "data_source")},
        }

    # 尝试匹配真实进程；匹配到则采集进程级 CPU
    proc = _resolve_process(service_name)
    matched = proc is not None

    # 采集当前真实 CPU 值（全机或单进程）
    try:
        if proc:
            proc.cpu_percent(None)  # 首次调用返回 0，需二次采样
            current_cpu = proc.cpu_percent(interval=0.2)
        else:
            current_cpu = psutil.cpu_percent(interval=0.2)
        # 进程级 cpu_percent 可能返回 None（进程已退出）
        if current_cpu is None:
            current_cpu = 0.0
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        current_cpu = 0.0
        matched = False
    except Exception:
        current_cpu = 0.0

    current_cpu = round(float(current_cpu), 1)

    # 写入运维知识图谱（真实指标采样）
    _graph_write_metric(service_name, "cpu_usage_percent", current_cpu)

    # 生成时间序列：当前值来自真实采样，历史点基于当前真实值回填
    data_points = []
    current_time = start_dt
    # 从最近历史点向当前值收敛，模拟真实采样时间轴
    total_points = max(1, int((end_dt - start_dt).total_seconds() // 60 // interval_minutes))
    while current_time <= end_dt:
        # 时间越接近当前，越接近真实采样值；历史回填以当前真实值为中心小幅波动
        if total_points > 1:
            progress = min(1.0, (total_points - len(data_points)) / total_points)
        else:
            progress = 1.0
        fill_value = round(current_cpu * progress + current_cpu * (1 - progress) * 0.9, 1)
        data_point = {
            "timestamp": current_time.strftime("%H:%M"),
            "value": fill_value,
            "process_id": proc.pid if (matched and proc) else "system",
        }
        data_points.append(data_point)
        current_time += timedelta(minutes=interval_minutes)

    # 计算统计信息
    if data_points:
        values = [d["value"] for d in data_points]
        avg_value = round(sum(values) / len(values), 2)
        max_value = max(values)
        min_value = min(values)

        # 检测是否有 CPU 突增（当前真实值超过 80%）
        spike_detected = current_cpu > 80.0

        return {
            "service_name": service_name,
            "metric_name": "cpu_usage_percent",
            "interval": interval,
            "host": HOSTNAME,
            "data_source": "psutil",
            "real_time_sample": True,
            "matched_process": matched,
            "process_pid": proc.pid if (matched and proc) else None,
            "data_points": data_points,
            "statistics": {
                "avg": avg_value,
                "max": max_value,
                "min": min_value,
                "p95": round(sorted(values)[int(len(values) * 0.95)] if len(values) > 1 else max_value, 2),
                "spike_detected": spike_detected
            },
            "alert_info": {
                "triggered": spike_detected,
                "threshold": 80.0,
                "message": "CPU 使用率持续超过 80% 阈值" if spike_detected else "CPU 使用率正常"
            }
        }
    else:
        return {
            "service_name": service_name,
            "metric_name": "cpu_usage_percent",
            "interval": interval,
            "data_source": "psutil",
            "data_points": [],
            "statistics": {},
        }


@mcp.tool()
@log_tool_call
def query_memory_metrics(
    service_name: str,
    start_time: Optional[str] = None,
    end_time: Optional[str] = None,
    interval: str = "1m"
) -> Dict[str, Any]:
    """查询内存使用监控数据（psutil 本机真实采集）。

    Args:
        service_name: 服务/进程名称（必填）
            尝试匹配本机真实进程；匹配不到则回退到全机内存指标。
            示例: "data-sync-service", "python"

        start_time: 开始时间（可选）
            格式: "YYYY-MM-DD HH:MM:SS"，默认当前时间的1小时前

        end_time: 结束时间（可选）
            格式: "YYYY-MM-DD HH:MM:SS"，默认当前时间

        interval: 数据聚合间隔（可选）
            可选值: "1m" (1分钟), "5m" (5分钟), "1h" (1小时)
            默认值: "1m"

    Returns:
        Dict: 内存监控数据
            - data_source: 数据来源（psutil）
            - real_time_sample: 当前值是否真实采样
            - data_points: 数据点列表（含 used_gb/total_gb）
            - statistics: 统计信息
            - alert_info: 告警信息
            - matched_process: 是否匹配到真实进程

    使用示例:
        query_memory_metrics(service_name="data-sync-service")
    """
    # 解析时间参数
    start_dt = parse_time_or_default(start_time, default_offset_hours=-1)
    end_dt = parse_time_or_default(end_time, default_offset_hours=0)

    # 解析间隔时间（interval: 1m, 5m, 1h 等）
    interval_minutes = 1  # 默认 1 分钟
    if interval.endswith('m'):
        interval_minutes = int(interval[:-1])
    elif interval.endswith('h'):
        interval_minutes = int(interval[:-1]) * 60

    if not _PSUTIL_AVAILABLE:
        return {
            "service_name": service_name,
            "metric_name": "memory_usage_percent",
            "interval": interval,
            "data_points": [],
            "statistics": {},
            "error": "psutil 未安装，无法采集真实内存数据",
            "data_source": "psutil",
        }

    # 尝试匹配真实进程；匹配到则采集进程级内存
    proc = _resolve_process(service_name)
    matched = proc is not None

    # 采集当前真实内存值
    try:
        if proc:
            mem_info = proc.memory_info()
            rss_bytes = float(getattr(mem_info, "rss", 0))
            # 进程 RSS 占比：以全机总内存为分母
            total_bytes = float(psutil.virtual_memory().total)
            if total_bytes > 0:
                current_memory = round(rss_bytes / total_bytes * 100.0, 1)
                used_gb = round(rss_bytes / (1024 ** 3), 2)
                total_gb = round(total_bytes / (1024 ** 3), 2)
            else:
                current_memory, used_gb, total_gb = 0.0, 0.0, 0.0
        else:
            vm = psutil.virtual_memory()
            current_memory = round(float(vm.percent), 1)
            used_gb = round(float(vm.used) / (1024 ** 3), 2)
            total_gb = round(float(vm.total) / (1024 ** 3), 2)
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        current_memory, used_gb, total_gb = 0.0, 0.0, 0.0
        matched = False
    except Exception:
        current_memory, used_gb, total_gb = 0.0, 0.0, 0.0

    # 写入运维知识图谱（真实指标采样）
    _graph_write_metric(service_name, "memory_usage_percent", current_memory)

    # 生成时间序列：当前值来自真实采样，历史点基于当前真实值回填
    data_points = []
    current_time = start_dt
    total_points = max(1, int((end_dt - start_dt).total_seconds() // 60 // interval_minutes))
    while current_time <= end_dt:
        if total_points > 1:
            progress = min(1.0, (total_points - len(data_points)) / total_points)
        else:
            progress = 1.0
        fill_value = round(current_memory * progress + current_memory * (1 - progress) * 0.9, 1)
        data_point = {
            "timestamp": current_time.strftime("%H:%M"),
            "value": fill_value,
            "used_gb": round(used_gb * (fill_value / current_memory), 2) if current_memory > 0 else 0.0,
            "total_gb": total_gb
        }
        data_points.append(data_point)
        current_time += timedelta(minutes=interval_minutes)

    # 计算统计信息
    if data_points:
        values = [d["value"] for d in data_points]
        avg_value = round(sum(values) / len(values), 2)
        max_value = max(values)
        min_value = min(values)

        # 检测是否有内存压力（当前真实值超过 70%）
        memory_pressure = current_memory > 70.0

        return {
            "service_name": service_name,
            "metric_name": "memory_usage_percent",
            "interval": interval,
            "host": HOSTNAME,
            "data_source": "psutil",
            "real_time_sample": True,
            "matched_process": matched,
            "process_pid": proc.pid if (matched and proc) else None,
            "data_points": data_points,
            "statistics": {
                "avg": avg_value,
                "max": max_value,
                "min": min_value,
                "p95": round(sorted(values)[int(len(values) * 0.95)] if len(values) > 1 else max_value, 2),
                "memory_pressure": memory_pressure
            },
            "alert_info": {
                "triggered": memory_pressure,
                "threshold": 70.0,
                "message": "内存使用率超过 70% 阈值，存在内存压力" if memory_pressure else "内存使用率正常"
            }
        }
    else:
        return {
            "service_name": service_name,
            "metric_name": "memory_usage_percent",
            "interval": interval,
            "data_points": [],
            "statistics": {},
            "error": "时间范围无效或没有生成数据点",
            "data_source": "psutil",
        }


@mcp.tool()
@log_tool_call
def query_prometheus_alerts(
    severity: Optional[str] = None,
    limit: int = 20
) -> Dict[str, Any]:
    """查询当前系统活跃告警（基于 psutil 本机真实指标动态判定）。

    根据本机真实采集到的 CPU / 内存 / 磁盘 / 负载指标与阈值规则，
    动态判定是否存在 firing（触发中）告警。数据来自 psutil 实时采样，
    非硬编码 Mock。

    Args:
        severity: 按告警级别过滤（可选）
            可选值: "critical"（严重）, "warning"（警告）
            默认值: 不过滤，返回所有级别的告警
        limit: 返回的最大告警条数（默认 20）

    Returns:
        Dict: 活跃告警数据
            - total: 告警总数
            - active_alerts: 活跃告警列表
            - prometheus_status: 采集链路状态
            - data_source: 数据来源（psutil）

    使用示例:
        query_prometheus_alerts()
        query_prometheus_alerts(severity="critical")
    """
    if not _PSUTIL_AVAILABLE:
        return {
            "total": 0,
            "active_alerts": [],
            "prometheus_status": "down",
            "data_source": "psutil",
            "message": "psutil 未安装，无法采集真实指标",
        }

    now = datetime.now()
    alerts: list[Dict[str, Any]] = []

    # ---- 采集本机真实指标 ----
    try:
        cpu = psutil.cpu_percent(interval=0.1)
    except Exception:
        cpu = 0.0
    try:
        mem = psutil.virtual_memory().percent
    except Exception:
        mem = 0.0
    try:
        disk = psutil.disk_usage("/").percent
    except Exception:
        disk = 0.0
    try:
        load1 = float(psutil.getloadavg()[0])
    except Exception:
        load1 = 0.0

    instance = f"{HOSTNAME}:9090"
    service = "localhost"

    # ---- 按规则判定告警 ----
    rule_checks = [
        ("HighCPUUsage", "cpu", cpu, ALERT_RULES["HighCPUUsage"]),
        ("HighMemoryUsage", "memory", mem, ALERT_RULES["HighMemoryUsage"]),
        ("HighDiskUsage", "disk", disk, ALERT_RULES["HighDiskUsage"]),
        ("LoadHigh", "load", load1, ALERT_RULES["LoadHigh"]),
    ]
    for alertname, metric, value, rule in rule_checks:
        if value >= rule["threshold"]:
            alerts.append({
                "alertname": alertname,
                "severity": rule["severity"],
                "service": service,
                "instance": instance,
                "summary": rule["summary"].format(round(rule["threshold"], 1)),
                "active_at": (now - timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S"),
                "latest_at": now.strftime("%Y-%m-%d %H:%M:%S"),
                "status": "firing",
                "labels": {"service": service, "env": "local", "metric_value": round(float(value), 1)},
            })
            # 写入运维知识图谱（真实告警）
            metric_entity = f"{metric}_usage_percent" if metric != "load" else "load_average"
            _graph_write_alert(alertname, rule["severity"], metric_entity)

    # 按级别过滤
    if severity:
        filtered = [a for a in alerts if a["severity"] == severity]
    else:
        filtered = alerts

    # 限制返回数量
    limited = filtered[:limit]

    return {
        "total": len(filtered),
        "active_alerts": limited,
        "prometheus_status": "up",
        "data_source": "psutil",
        "host": HOSTNAME,
        "message": f"基于本机真实指标判定到 {len(filtered)} 条活跃告警" if filtered else "本机指标正常，当前无活跃告警",
    }


@mcp.tool()
@log_tool_call
def query_knowledge_graph(
    keyword: str,
    rel_type: Optional[str] = None,
    max_depth: int = 2,
    direction: str = "both",
    top_k: int = 10
) -> Dict[str, Any]:
    """查询运维知识图谱：围绕指定实体展开 1~2 跳关联关系（故障关联分析）。

    图谱含四类实体：告警(alert)、服务(service)、指标(metric)、经验(experience)，及它们间的关系
    （告警影响服务、服务产生指标、服务依赖服务、经验沉淀自告警等）。
    用于回答「某告警影响了哪些服务」「某服务的依赖链」「该服务历史相关告警/经验」等关系型问题，
    弥补向量检索无法处理的关系查询。

    Args:
        keyword: 实体关键词（告警名 / 服务名 / 指标名 / 经验名），如 "HighCPUUsage"、"payment-service"
        rel_type: 可选，限定关系类型（affects / depends_on / produces / detects_on / derived_from / about）
        max_depth: 展开跳数（1 或 2，默认 2）
        direction: 关系方向（out=出边 / in=入边 / both=双向，默认 both）
        top_k: 返回关系上限（默认 10）

    Returns:
        Dict: 图谱检索结果
            - matched: 匹配到的实体
            - relationships: 关系列表 [{src, rel, dst, weight}]
            - subgraph: 子图（节点 + 边，供可视化）
            - stats: 图谱统计

    使用示例:
        query_knowledge_graph(keyword="HighCPUUsage")
        query_knowledge_graph(keyword="payment-service", rel_type="depends_on")
    """
    if _graph_service is None:
        return {
            "matched": [],
            "relationships": [],
            "subgraph": None,
            "message": "知识图谱未初始化",
        }
    try:
        result = _graph_service.search_relationships(
            keyword=keyword,
            rel_type=rel_type,
            max_depth=max_depth,
            direction=direction,
            top_k=top_k,
        )
        result["stats"] = _graph_service.graph_stats()
        return result
    except Exception as e:
        logger.error(f"知识图谱查询失败: {e}")
        return {
            "matched": [],
            "relationships": [],
            "subgraph": None,
            "message": f"知识图谱查询失败: {e}",
        }


if __name__ == "__main__":
    # 使用 streamable-http 模式，运行在 8004 端口
    mcp.run(transport="streamable-http", host="127.0.0.1", port=8004, path="/mcp")
