"""探究运维经验库语义去重失效的根因（诊断脚本）。

背景：run_benchmark 测得「告警名略有差异的 variant」写入后 count 增加（去重未生效）。
本脚本直接观测 _dedup_existing 的语义去重检索过程，定位根因。

用法：
    .venv\\Scripts\\python.exe benchmark/diagnose_dedup.py
"""
import io
import sys
import time

if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.ops_experience_service import ops_experience_service


def main() -> None:
    seed_alert = "HighCPUUsage"
    seed_service = "diagnose-bench-service"

    # 1) 清理
    client = ops_experience_service._get_client()
    if client is not None:
        client.delete(
            collection_name=ops_experience_service.collection_name,
            filter=f'metadata["_doc_type"] == "ops_experience" and metadata["_service"] == "{seed_service}"',
        )

    # 2) 写 seed
    ok = ops_experience_service.deposit(
        alert_type=seed_alert,
        service=seed_service,
        summary="CPU 使用率持续超过 80%，导致应用响应变慢、请求超时增加",
        root_cause="CPU 使用率过高",
        steps=["步骤1"],
        suggestions=["建议1"],
    )
    print(f"seed 写入: {ok}")

    # 3) 构造 variant 的 content（模拟 deposit 内部会生成的 content），手动跑语义检索
    variant_content = (
        "【告警类型】HighCPUUsageLevel\n"
        "【受影响服务】diagnose-bench-service\n"
        "【现象摘要】CPU 使用率过高，应用响应变慢、请求超时增多\n"
        "【根因】CPU 使用率过高\n"
        "【排查流程】\n1. 步骤1\n"
        "【处置建议】\n1. 建议1"
    )
    print("\n=== 语义去重检索：用 variant content 检索 seed ===")
    docs = ops_experience_service.vector_store.similarity_search_with_score(variant_content, k=5)
    for doc, score in docs:
        sim = 1.0 / (1.0 + score)
        dt = doc.metadata.get("_doc_type")
        svc = doc.metadata.get("_service")
        alert = doc.metadata.get("_alert_type")
        print(f"  doc_type={dt} service={svc} alert={alert} score={score:.4f} sim={sim:.4f}")
        print(f"    content_head: {doc.page_content[:50]!r}")

    # 4) 再写 variant，看是否触发去重
    print("\n=== 写入 variant（应触发 _dedup_existing）===")
    ok2 = ops_experience_service.deposit(
        alert_type="HighCPUUsageLevel",
        service=seed_service,
        summary="CPU 使用率过高，应用响应变慢、请求超时增多",
        root_cause="CPU 使用率过高",
        steps=["步骤1"],
        suggestions=["建议1"],
    )
    print(f"variant 写入: {ok2}")

    # 5) 统计该 service 条数
    count = ops_experience_service.count()
    print(f"该 service 当前条数（全库 count={count}）")

    # 清理
    if client is not None:
        client.delete(
            collection_name=ops_experience_service.collection_name,
            filter=f'metadata["_doc_type"] == "ops_experience" and metadata["_service"] == "{seed_service}"',
        )
    print("\n已清理测试数据")


if __name__ == "__main__":
    main()
