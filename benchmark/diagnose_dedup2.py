"""深入诊断语义去重删除环节（第二次诊断）。

修复 self.SEMANTIC_DEDUP_THRESHOLD -> SEMANTIC_DEDUP_THRESHOLD 后，
_dedup_existing 不再报 AttributeError，但 seed 可能仍未在删除环节被清除。

本脚本逐环节观测：
1. seed 写入后按 service 的条数
2. 手动调用 _dedup_existing 模拟 variant 去重，观察 doc.id 能否提取、删除是否生效
3. variant 写入后按 service 的条数
"""
import io
import sys

if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.ops_experience_service import ops_experience_service


def count_service(svc: str) -> int:
    client = ops_experience_service._get_client()
    if client is None:
        return -1
    res = client.query(
        collection_name=ops_experience_service.collection_name,
        filter=f'metadata["_doc_type"] == "ops_experience" and metadata["_service"] == "{svc}"',
        output_fields=["id", "metadata"],
    )
    return len(res)


def main() -> None:
    svc = "diag2-service"
    client = ops_experience_service._get_client()

    # 清理
    if client is not None:
        client.delete(
            collection_name=ops_experience_service.collection_name,
            filter=f'metadata["_doc_type"] == "ops_experience" and metadata["_service"] == "{svc}"',
        )

    # 1) seed
    ops_experience_service.deposit(
        alert_type="HighCPUUsage", service=svc,
        summary="CPU 使用率持续超过 80%，导致应用响应变慢、请求超时增加",
        root_cause="CPU 高", steps=["s1"], suggestions=["a1"],
    )
    print(f"seed 后 count(service) = {count_service(svc)}")

    # 2) 手动观测 _dedup_existing 的检索与 doc.id 提取
    variant_content = (
        "【告警类型】HighCPUUsageLevel\n"
        f"【受影响服务】{svc}\n"
        "【现象摘要】CPU 使用率过高，应用响应变慢、请求超时增多\n"
        "【根因】CPU 高\n"
        "【排查流程】\n1. s1\n"
        "【处置建议】\n1. a1"
    )
    docs = ops_experience_service.vector_store.similarity_search_with_score(variant_content, k=5)
    print("\n=== 检索到的经验文档与 id 提取情况 ===")
    for doc, score in docs:
        sim = 1.0 / (1.0 + score)
        did = getattr(doc, "id", None)
        meta_id = doc.metadata.get("id") or doc.metadata.get("pk")
        print(
            f"  alert={doc.metadata.get('_alert_type')} service={doc.metadata.get('_service')} "
            f"sim={sim:.4f} doc.id={did!r} meta.id={meta_id!r}"
        )

    # 3) variant 写入（走完整 deposit，触发 _dedup_existing）
    print("\n=== variant 写入（完整 deposit）===")
    ops_experience_service.deposit(
        alert_type="HighCPUUsageLevel", service=svc,
        summary="CPU 使用率过高，应用响应变慢、请求超时增多",
        root_cause="CPU 高", steps=["s1"], suggestions=["a1"],
    )
    print(f"variant 后 count(service) = {count_service(svc)}")

    # 4) 列出该 service 的所有 id
    if client is not None:
        res = client.query(
            collection_name=ops_experience_service.collection_name,
            filter=f'metadata["_doc_type"] == "ops_experience" and metadata["_service"] == "{svc}"',
            output_fields=["id", "metadata"],
        )
        print("\n=== 该 service 现存实体 ===")
        for r in res:
            print(f"  id={r.get('id')!r} alert={r.get('metadata', {}).get('_alert_type')}")

    # 清理
    if client is not None:
        client.delete(
            collection_name=ops_experience_service.collection_name,
            filter=f'metadata["_doc_type"] == "ops_experience" and metadata["_service"] == "{svc}"',
        )
    print("\n已清理")


if __name__ == "__main__":
    main()
