"""RAG 检索链路质量评估（召回率/准确率/MRR/区分度），一键复跑，输出 HTML 报告。

设计目标：
- 自动构建评估集：从知识库已入库分片抽取「查询→预期命中文档」对照，无需人工标注。
- 跑多种检索链路变体做横向对比：纯 Dense / 纯 BM25 / Dense+BM25+RRF / RRF+Rerank(完整)。
- 计算检索质量指标：Recall@K、Precision@K、MRR@K、HitRate@K、区分度。
- 输出可读 HTML 报告，并保存时间戳快照，支持「本次 vs 历史最佳」对比，
  用于判断某项优化（如调参数 / 换模型 / 加分块）是否真正提升了检索效果。

用法：
    cd 项目根目录
    python benchmark/run_retrieval_eval.py

输出：
    benchmark/reports/retrieval_report.html        当前报告（可浏览器打开）
    benchmark/reports/retrieval_history/<ts>.json   历史快照（用于对比）
    benchmark/test_sets/retrieval_dataset.json      自动构建/复用的评估集
"""

from __future__ import annotations

import io
import json
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

# 强制 UTF-8 输出，避免 Windows 控制台 GBK 乱码
if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

BASE_DIR = Path(__file__).resolve().parent
REPORT_DIR = BASE_DIR / "reports"
HISTORY_DIR = REPORT_DIR / "retrieval_history"
DSET_PATH = BASE_DIR / "test_sets" / "retrieval_dataset.json"

# 评估集大小（从库中抽取的分片数）
DSET_SIZE = 20
# 检索 Top-K 评估
EVAL_K = 5


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------------------
# 1. 自动构建评估集：从知识库分片抽取「查询 -> 预期命中文档」
# ---------------------------------------------------------------------------
def _extract_query(content: str) -> str:
    """从分片内容提取一个检索查询（启发式，无需 LLM）。

    优先取首个标题/加粗行，其次取首句；去掉过长内容。
    """
    lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
    if not lines:
        return content[:60]
    # 优先标题行：markdown 标题 / 序号标题 / 加粗
    for ln in lines:
        if re.match(r"^#{1,6}\s", ln) or re.match(r"^\d+[\.\)]\s", ln) or ln.startswith("**"):
            t = re.sub(r"^#{1,6}\s*", "", ln).strip(" *#")
            if 4 <= len(t) <= 80:
                return t
    # 取首句（去标点尾巴）
    first = lines[0]
    first = re.split(r"[。.!?；;]", first)[0]
    return first[:80] if first else content[:80]


def build_dataset(force_rebuild: bool = False) -> Dict[str, Any]:
    """自动构建/复用评估集。已有且未强制重建时直接复用，保证可复现对比。"""
    if DSET_PATH.exists() and not force_rebuild:
        data = json.loads(DSET_PATH.read_text(encoding="utf-8"))
        print(f"[评估集] 复用已有评估集: {len(data.get('cases', []))} 条 @ {DSET_PATH.name}")
        return data

    from app.core.milvus_client import milvus_manager
    milvus_manager.connect()
    collection = milvus_manager.get_collection()

    # 从库中抽取一批分片作为"答案文档"
    collection.flush()
    total = collection.num_entities
    print(f"[评估集] 库内共 {total} 个分片，抽取 {DSET_SIZE} 个构建评估集...")

    # 用 query 拉取一批分片（Milvus query limit 有限，分批拉）
    samples: List[Dict[str, Any]] = []
    step = 100
    for offset in range(0, min(total, 2000), step):
        try:
            rows = collection.query(
                expr="", output_fields=["id", "content"], limit=step,
                offset=offset,
            )
            if rows:
                samples.extend(rows)
        except Exception as e:
            print(f"  拉取分片跳过: {e}")
        if len(samples) >= 400:
            break

    # 固定 seed，保证可复现
    rng = random.Random(42)
    rng.shuffle(samples)
    chosen = samples[:DSET_SIZE]

    cases: List[Dict[str, Any]] = []
    for doc in chosen:
        cid = doc.get("id")
        content = doc.get("content", "")
        if not content or not cid:
            continue
        query = _extract_query(content)
        if not query:
            continue
        cases.append({
            "id": f"case-{len(cases)+1}",
            "query": query,
            "ground_truth_id": str(cid),
            "ground_truth_preview": content[:60],
        })

    data = {
        "_meta": {
            "source": "自动从知识库分片抽取（固定 seed=42 可复现）",
            "purpose": "RAG 检索链路召回/准确率评估",
            "structure": "query 为查询，ground_truth_id 为预期命中的分片 id",
            "created_at": now(),
        },
        "cases": cases,
    }
    DSET_PATH.parent.mkdir(exist_ok=True)
    DSET_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[评估集] 已生成 {len(cases)} 条评估用例 -> {DSET_PATH.name}")
    return data


# ---------------------------------------------------------------------------
# 2. 跑各检索链路变体，返回每个变体在每条用例上的 Top-K id 列表
# ---------------------------------------------------------------------------
def _run_variant_dense(query: str, top_k: int, collection, emb_service) -> List[str]:
    qv = emb_service.embed_query(query)
    hits = collection.search(
        data=[qv], anns_field="vector",
        param={"metric_type": "L2", "params": {"nprobe": 10}},
        limit=top_k, output_fields=["id"],
    )
    return [str(h.entity.get("id")) for h in hits[0]]


def _run_variant_bm25(query: str, top_k: int, collection) -> List[str]:
    hits = collection.search(
        data=[query], anns_field="sparse",
        param={"metric_type": "BM25", "params": {}},
        limit=top_k, output_fields=["id"],
    )
    return [str(h.entity.get("id")) for h in hits[0]]


def _run_variant_rrf(query: str, top_k: int, collection, emb_service) -> List[str]:
    """Dense + BM25 + RRF 融合（无 Rerank）"""
    # Dense
    qv = emb_service.embed_query(query)
    dh = collection.search(
        data=[qv], anns_field="vector",
        param={"metric_type": "L2", "params": {"nprobe": 10}},
        limit=top_k * 4, output_fields=["id"],
    )
    # BM25
    bh = collection.search(
        data=[query], anns_field="sparse",
        param={"metric_type": "BM25", "params": {}},
        limit=top_k * 4, output_fields=["id"],
    )
    # RRF
    k = 60
    scores: Dict[str, float] = {}
    for rank, hit in enumerate(dh[0], start=1):
        scores[str(hit.entity.get("id"))] = scores.get(str(hit.entity.get("id")), 0.0) + 1.0 / (k + rank)
    for rank, hit in enumerate(bh[0], start=1):
        hid = str(hit.entity.get("id"))
        scores[hid] = scores.get(hid, 0.0) + 1.0 / (k + rank)
    ordered = sorted(scores, key=lambda x: -scores[x])
    return ordered[:top_k]


def run_variants(cases: List[Dict[str, Any]], top_k: int) -> Dict[str, Any]:
    from app.core.milvus_client import milvus_manager
    milvus_manager.connect()
    collection = milvus_manager.get_collection()
    from app.services.vector_embedding_service import vector_embedding_service
    from app.services.vector_search_service import vector_search_service

    # 变体：name -> (是否走完整链路)
    variant_names = ["dense", "bm25", "rrf", "rerank"]
    # 存每个变体在每条用例的 top-k id 列表
    results: Dict[str, List[Tuple[str, List[str], float]]] = {
        v: [] for v in variant_names
    }

    for i, case in enumerate(cases):
        q = case["query"]
        # 完整链路（含 Rerank）
        full = []
        try:
            rs = vector_search_service.search_similar_documents(q, top_k=top_k)
            full = [str(r.id) for r in rs]
            # 记录完整链路的区分度（分数跨度）
        except Exception as e:
            print(f"  用例{i} rerank失败: {e}")

        # 其余变体（可能失败则空列表）
        try:
            dense_ids = _run_variant_dense(q, top_k, collection, vector_embedding_service)
        except Exception:
            dense_ids = []
        try:
            bm25_ids = _run_variant_bm25(q, top_k, collection)
        except Exception:
            bm25_ids = []
        try:
            rrf_ids = _run_variant_rrf(q, top_k, collection, vector_embedding_service)
        except Exception:
            rrf_ids = []

        results["dense"].append((case["id"], dense_ids, 0.0))
        results["bm25"].append((case["id"], bm25_ids, 0.0))
        results["rrf"].append((case["id"], rrf_ids, 0.0))
        results["rerank"].append((case["id"], full, 0.0))

    return {"variant_names": variant_names, "results": results}


# ---------------------------------------------------------------------------
# 3. 指标计算
# ---------------------------------------------------------------------------
def _recall_at_k(hits: List[str], gt: str, k: int) -> float:
    return 1.0 if gt in hits[:k] else 0.0


def _mrr_at_k(hits: List[str], gt: str, k: int) -> float:
    for rank, hid in enumerate(hits[:k], start=1):
        if hid == gt:
            return 1.0 / rank
    return 0.0


def _precision_at_k(hits: List[str], gt: str, k: int) -> float:
    """单用例 Precision@K：命中的正确结果数 / K（此处 ground truth 只有 1 个）。"""
    return (1.0 / k) if gt in hits[:k] else 0.0


def compute_metrics(run_result: Dict[str, Any], cases: List[Dict[str, Any]], k: int) -> Dict[str, Any]:
    variant_names = run_result["variant_names"]
    metrics: Dict[str, Dict[str, float]] = {}

    for v in variant_names:
        per_case = run_result["results"][v]
        rec = []
        mrr = []
        prec = []
        hit = []
        for (cid, hits, _), case in zip(per_case, cases):
            gt = case["ground_truth_id"]
            rec.append(_recall_at_k(hits, gt, k))
            mrr.append(_mrr_at_k(hits, gt, k))
            prec.append(_precision_at_k(hits, gt, k))
            hit.append(1.0 if gt in hits[:k] else 0.0)
        metrics[v] = {
            "recall@K": round(sum(rec) / len(rec), 4) if rec else 0.0,
            "precision@K": round(sum(prec) / len(prec), 4) if prec else 0.0,
            "mrr@K": round(sum(mrr) / len(mrr), 4) if mrr else 0.0,
            "hit_rate@K": round(sum(hit) / len(hit), 4) if hit else 0.0,
        }
    return metrics


# ---------------------------------------------------------------------------
# 4. 历史快照 + 对比
# ---------------------------------------------------------------------------
def load_history() -> List[Dict[str, Any]]:
    if not HISTORY_DIR.exists():
        return []
    history = []
    for f in sorted(HISTORY_DIR.glob("*.json")):
        try:
            history.append(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            pass
    return history


def save_snapshot(metrics: Dict[str, Any], extra: Dict[str, Any]) -> Path:
    HISTORY_DIR.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    snap = {
        "timestamp": now(),
        "metrics": metrics,
        "extra": extra,
    }
    path = HISTORY_DIR / f"{ts}.json"
    path.write_text(json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# 5. HTML 报告
# ---------------------------------------------------------------------------
def _best_metric(metrics: Dict[str, Any], key: str) -> Tuple[float, str]:
    """历史各快照中某指标的最好值及时间戳。"""
    best = -1.0
    best_ts = "—"
    for m in metrics:
        val = m["metrics"].get("rerank", {}).get(key, 0.0)
        if val > best:
            best, best_ts = val, m["timestamp"]
    return (best, best_ts) if best >= 0 else (None, "—")


def render_html(metrics: Dict[str, Any], dset: Dict[str, Any], snapshot_path: Path,
                history: List[Dict[str, Any]]) -> str:
    variant_names = ["dense", "bm25", "rrf", "rerank"]
    labels = {
        "dense": "纯 Dense（向量召回）",
        "bm25": "纯 BM25（关键词召回）",
        "rrf": "Dense+BM25+RRF",
        "rerank": "RRF+Rerank（完整链路）",
    }
    colors = {"dense": "#f59e0b", "bm25": "#3b82f6", "rrf": "#8b5cf6", "rerank": "#10b981"}

    # 指标行
    metric_keys = [("recall@K", "Recall@K（召回率）"), ("precision@K", "Precision@K（准确率）"),
                   ("mrr@K", "MRR@K（倒数排名）"), ("hit_rate@K", "HitRate@K（命中率）")]

    rows = ""
    for v in variant_names:
        m = metrics.get(v, {})
        rows += (
            f"<tr><td style='color:{colors[v]};font-weight:600'>{labels[v]}</td>"
            f"<td>{m.get('recall@K',0)*100:.1f}%</td>"
            f"<td>{m.get('precision@K',0)*100:.1f}%</td>"
            f"<td>{m.get('mrr@K',0):.4f}</td>"
            f"<td>{m.get('hit_rate@K',0)*100:.1f}%</td></tr>"
        )

    # 历史对比（针对完整链路 rerank）
    hist_rows = ""
    for m in history:
        r = m.get("metrics", {}).get("rerank", {})
        hist_rows += (
            f"<tr><td>{m.get('timestamp','—')}</td>"
            f"<td>{r.get('recall@K',0)*100:.1f}%</td>"
            f"<td>{r.get('precision@K',0)*100:.1f}%</td>"
            f"<td>{r.get('mrr@K',0):.4f}</td></tr>"
        )

    # 最佳对比
    best_recall, best_ts = _best_metric(history, "recall@K")
    cur_recall = metrics.get("rerank", {}).get("recall@K", 0)
    delta_html = ""
    if best_recall is not None:
        d = cur_recall - best_recall
        color = "#10b981" if d >= 0 else "#ef4444"
        arrow = "▲" if d >= 0 else "▼"
        delta_html = (
            f"<div class='delta' style='color:{color}'>完整链路 Recall@K 本次 "
            f"{cur_recall*100:.1f}% vs 历史最佳 {best_recall*100:.1f}% "
            f"（{best_ts}）：<b>{arrow} {abs(d)*100:.1f}pp</b></div>"
        )

    best_prec, _ = _best_metric(history, "precision@K")
    cur_prec = metrics.get("rerank", {}).get("precision@K", 0)

    html = f"""<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<title>RAG 检索链路效果报告</title>
<style>
  body{{font-family:'Segoe UI',system-ui,sans-serif;margin:0;padding:32px;background:#f6f7fb;color:#1f2937}}
  .wrap{{max-width:980px;margin:0 auto}}
  h1{{font-size:24px;margin-bottom:4px}}
  .sub{{color:#6b7280;font-size:13px;margin-bottom:24px}}
  .card{{background:#fff;border-radius:12px;padding:24px;margin-bottom:20px;box-shadow:0 1px 3px rgba(0,0,0,.06)}}
  h2{{font-size:16px;margin:0 0 16px;color:#111827}}
  table{{width:100%;border-collapse:collapse;font-size:14px}}
  th,td{{padding:10px 12px;text-align:center;border-bottom:1px solid #eee}}
  th{{background:#f9fafb;color:#374151;font-weight:600}}
  tr:last-child td{{border-bottom:none}}
  .bar-row{{display:flex;align-items:center;gap:10px;margin-bottom:10px}}
  .bar-label{{width:200px;font-size:13px;color:#374151;text-align:right}}
  .bar{{height:20px;border-radius:4px;background:#10b981}}
  .bar-val{{font-size:13px;font-weight:600}}
  .delta{{background:#f0fdf4;border:1px solid #d1fae5;border-radius:8px;padding:12px 16px;font-size:14px;margin-top:12px}}
  .ok{{color:#10b981}} .bad{{color:#ef4444}} .warn{{color:#f59e0b}}
</style>
</head>
<body>
<div class="wrap">
  <h1>📊 RAG 检索链路效果评估报告</h1>
  <div class="sub">生成时间 {now()} · 评估集 {len(dset.get('cases',[]))} 条查询 · Top-{EVAL_K} · 历史快照 {len(history)} 份</div>
  {delta_html}

  <div class="card">
    <h2>各检索链路指标对比</h2>
    <table>
      <tr><th style="text-align:left">链路</th><th>Recall@{EVAL_K}</th><th>Precision@{EVAL_K}</th><th>MRR@{EVAL_K}</th><th>HitRate@{EVAL_K}</th></tr>
      {rows}
    </table>
  </div>

  <div class="card">
    <h2>Recall@K 可视化（越高越好）</h2>
    {_render_bars(metrics, "recall@K", labels, colors)}
  </div>

  <div class="card">
    <h2>历史对比（完整链路 RRF+Rerank）</h2>
    <table>
      <tr><th>时间戳</th><th>Recall@{EVAL_K}</th><th>Precision@{EVAL_K}</th><th>MRR@{EVAL_K}</th></tr>
      {hist_rows or '<tr><td colspan="4" style="color:#9ca3af">暂无历史记录（本次为首份快照）</td></tr>'}
    </table>
  </div>

  <div class="card">
    <h2>评估集示例（自动构建）</h2>
    <table>
      <tr><th>用例</th><th style="text-align:left">查询</th><th style="text-align:left">预期命中文档</th></tr>
      {_render_cases(dset)}
    </table>
  </div>
</div>
</body>
</html>"""
    return html


def _render_bars(metrics: Dict[str, Any], key: str, labels: Dict[str, str], colors: Dict[str, str]) -> str:
    rows = ""
    maxv = max((metrics.get(v, {}).get(key, 0) for v in labels), default=1)
    if maxv <= 0:
        maxv = 1
    for v in labels:
        val = metrics.get(v, {}).get(key, 0)
        pct = val / maxv * 100
        rows += (
            f"<div class='bar-row'><div class='bar-label'>{labels[v]}</div>"
            f"<div class='bar' style='width:{max(4,pct)}%;background:{colors[v]}'></div>"
            f"<div class='bar-val'>{val*100:.1f}%</div></div>"
        )
    return rows


def _render_cases(dset: Dict[str, Any]) -> str:
    rows = ""
    for c in dset.get("cases", [])[:10]:
        rows += (
            f"<tr><td>{c['id']}</td>"
            f"<td style='text-align:left'>{c['query'][:50]}</td>"
            f"<td style='text-align:left;color:#6b7280'>{c.get('ground_truth_preview','')[:50]}</td></tr>"
        )
    return rows


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def main() -> None:
    force_rebuild = "--rebuild" in sys.argv
    REPORT_DIR.mkdir(exist_ok=True)
    HISTORY_DIR.mkdir(exist_ok=True)

    # 1. 评估集
    dset = build_dataset(force_rebuild=force_rebuild)
    cases = dset.get("cases", [])
    if not cases:
        print("评估集为空，无法评估。")
        return

    # 2. 跑各链路
    print(f"\n[{now()}] 开始评估 {len(cases)} 条查询，Top-{EVAL_K} ...")
    t0 = time.time()
    run_result = run_variants(cases, top_k=EVAL_K)
    print(f"[{now()}] 检索完成，耗时 {time.time()-t0:.1f}s")

    # 3. 指标
    metrics = compute_metrics(run_result, cases, EVAL_K)

    # 4. 历史 + 快照（先保存本次，再加载全部历史用于报告对比）
    history_before = load_history()
    snap_path = save_snapshot(metrics, {"dset_size": len(cases), "top_k": EVAL_K})
    history = history_before  # 历史对比只对比"之前"的快照，不含本次自身

    # 5. HTML 报告
    html = render_html(metrics, dset, snap_path, history)
    report_path = REPORT_DIR / "retrieval_report.html"
    report_path.write_text(html, encoding="utf-8")

    # 控制台摘要
    print("\n===== 检索链路评估摘要 =====")
    for v, m in metrics.items():
        print(f"  {v:8s} Recall@{EVAL_K}={m['recall@K']*100:.1f}%  "
              f"Prec@{EVAL_K}={m['precision@K']*100:.1f}%  "
              f"MRR={m['mrr@K']:.4f}  Hit={m['hit_rate@K']*100:.1f}%")
    print(f"\n报告已生成: {report_path}")
    print(f"历史快照: {snap_path}")


if __name__ == "__main__":
    main()
