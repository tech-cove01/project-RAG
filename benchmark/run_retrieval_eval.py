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
def _detect_lang(text: str) -> str:
    """根据中文字符占比判断文本语言（zh / en）。"""
    cn = len(re.findall(r"[\u4e00-\u9fff]", text))
    total = len(text)
    if total == 0:
        return "en"
    return "zh" if (cn / total) > 0.05 else "en"


def _extract_query(content: str) -> str:
    """从分片内容生成一个「问题式」检索查询（启发式，无需 LLM）。

    关键：按文档语言生成对应语言的查询（英文文档→英文问句，中文文档→中文问句），
    避免跨语言导致的评估失真（如中文查询匹配英文文档，Rerank 判断不准）。
    """
    lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
    if not lines:
        return content[:60]
    # 优先取标题/加粗/序号标题作为主题
    topic = None
    for ln in lines:
        if re.match(r"^#{1,6}\s", ln) or ln.startswith("**"):
            t = re.sub(r"^#{1,6}\s*", "", ln).strip(" *#")
            if 4 <= len(t) <= 60:
                topic = t
                break
        elif re.match(r"^\d+[\.\)]\s", ln):
            t = re.sub(r"^\d+[\.\)]\s*", "", ln).strip()
            if 4 <= len(t) <= 60:
                topic = t
                break
    if topic is None:
        first = lines[0]
        topic = re.split(r"[。.!?；;]", first)[0][:60]

    # 去掉标题里常见的格式符号
    topic = re.sub(r"[{}#*\n]", "", topic).strip()
    if not topic:
        topic = content[:60]

    # 按文档语言选模板
    if _detect_lang(topic) == "zh":
        zh_templates = [
            "什么是{t}",
            "{t}的原理是什么",
            "{t}的最佳实践",
            "如何实现{t}",
            "{t}有哪些要点",
        ]
        rng = random.Random(hash(topic) & 0xFFFF)
        return zh_templates[rng.randrange(len(zh_templates))].format(t=topic)

    # 英文模板（覆盖主要场景）
    en_templates = [
        "What is {t}",
        "How does {t} work",
        "Best practices for {t}",
        "How to implement {t}",
        "Key points of {t}",
    ]
    rng = random.Random(hash(topic) & 0xFFFF)
    return en_templates[rng.randrange(len(en_templates))].format(t=topic)


def _is_valid_query(query: str) -> bool:
    """过滤低质量查询：纯版本号/时间戳/过短/无实义词的查询没有区分度，不应入评估集。"""
    q = query.strip()
    if len(q) < 6:
        return False
    # 去掉问题模板前缀后再看主题词（"What is X" / "如何实现X" 中 X 才是主题）
    topic = re.sub(
        r"^(什么是|如何实现|What is|How does|How to|Best practices for|Key points of)\s*",
        "", q, flags=re.I)
    topic = re.sub(r"的(原理|最佳实践|要点)$", "", topic)
    topic = topic.strip().strip("？?。.")
    if len(topic) < 3:
        return False
    # 主题词里必须有字母（英文文档）或有意义的中文，纯数字/版本号/时间戳视为无效
    alpha = re.findall(r"[A-Za-z\u4e00-\u9fff]", topic)
    if len(alpha) < 3:
        return False
    # 纯版本号/日期（如 "0.95.0 (2023-03-18)"）排除
    if re.fullmatch(r"[\d\.\-\(\)\s年月日]+", topic):
        return False
    return True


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

    # 固定 seed，保证可复现；多抽候选以便过滤掉低质量查询后仍能凑够 DSET_SIZE 条
    rng = random.Random(42)
    rng.shuffle(samples)
    pool = samples[: max(DSET_SIZE * 3, DSET_SIZE * 2)]

    cases: List[Dict[str, Any]] = []
    for doc in pool:
        if len(cases) >= DSET_SIZE:
            break
        cid = doc.get("id")
        content = doc.get("content", "")
        if not content or not cid:
            continue
        query = _extract_query(content)
        if not query or not _is_valid_query(query):
            continue  # 过滤低质量查询（版本号/时间戳/过短/无实义词）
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
def _hit_source(hit) -> str:
    """从 Milvus hit 的 metadata 中提取来源文件名（_source）。"""
    md = hit.entity.get("metadata")
    if isinstance(md, dict):
        src = md.get("_source", "") or ""
        return str(src)
    return ""


def _run_variant_dense(query: str, top_k: int, collection, emb_service) -> List[tuple]:
    qv = emb_service.embed_query(query)
    hits = collection.search(
        data=[qv], anns_field="vector",
        param={"metric_type": "L2", "params": {"nprobe": 10}},
        limit=top_k, output_fields=["id", "metadata"],
    )
    out = []
    for h in hits[0]:
        sim = 1.0 / (1.0 + (h.distance or 0.0))
        out.append((str(h.entity.get("id")), _hit_source(h), sim))
    return out


def _run_variant_bm25(query: str, top_k: int, collection) -> List[tuple]:
    hits = collection.search(
        data=[query], anns_field="sparse",
        param={"metric_type": "BM25", "params": {}},
        limit=top_k, output_fields=["id", "metadata"],
    )
    out = []
    for h in hits[0]:
        out.append((str(h.entity.get("id")), _hit_source(h), float(h.distance or 0.0)))
    return out


def _run_variant_rrf(query: str, top_k: int, collection, emb_service) -> List[tuple]:
    """Dense + BM25 + RRF 融合（无 Rerank），返回 (id, source)。"""
    # Dense
    qv = emb_service.embed_query(query)
    dh = collection.search(
        data=[qv], anns_field="vector",
        param={"metric_type": "L2", "params": {"nprobe": 10}},
        limit=top_k * 4, output_fields=["id", "metadata"],
    )
    # BM25
    bh = collection.search(
        data=[query], anns_field="sparse",
        param={"metric_type": "BM25", "params": {}},
        limit=top_k * 4, output_fields=["id", "metadata"],
    )
    # RRF
    k = 60
    scores: Dict[str, float] = {}
    src_map: Dict[str, str] = {}
    for rank, hit in enumerate(dh[0], start=1):
        hid = str(hit.entity.get("id"))
        scores[hid] = scores.get(hid, 0.0) + 1.0 / (k + rank)
        src_map.setdefault(hid, _hit_source(hit))
    for rank, hit in enumerate(bh[0], start=1):
        hid = str(hit.entity.get("id"))
        scores[hid] = scores.get(hid, 0.0) + 1.0 / (k + rank)
        src_map.setdefault(hid, _hit_source(hit))
    ordered = sorted(scores, key=lambda x: -scores[x])
    out = []
    for i, hid in enumerate(ordered[:top_k], start=1):
        out.append((hid, src_map.get(hid, ""), 1.0 / i))  # RRF 分数用排名代理
    return out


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
        # 完整链路（含 Rerank）—— 从 SearchResult.metadata 提取 source 与 score
        full = []
        try:
            rs = vector_search_service.search_similar_documents(q, top_k=top_k)
            for rank, r in enumerate(rs, start=1):
                src = ""
                if isinstance(r.metadata, dict):
                    src = str(r.metadata.get("_source", "") or "")
                full.append((str(r.id), src, float(r.score or 0.0)))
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
def _match_gt(result: tuple, gt_source: str) -> bool:
    """判断单个检索结果 (id, source, score) 是否命中预期来源文档（source 子串匹配）。"""
    if not gt_source:
        return False
    return gt_source in result[1]


def _recall_at_k(hits: List[tuple], gt_source: str, k: int) -> float:
    return 1.0 if any(_match_gt(h, gt_source) for h in hits[:k]) else 0.0


def _mrr_at_k(hits: List[tuple], gt_source: str, k: int) -> float:
    for rank, h in enumerate(hits[:k], start=1):
        if _match_gt(h, gt_source):
            return 1.0 / rank
    return 0.0


def _precision_at_k(hits: List[tuple], gt_source: str, k: int) -> float:
    return (1.0 / k) if _recall_at_k(hits, gt_source, k) else 0.0


def compute_metrics(run_result: Dict[str, Any], cases: List[Dict[str, Any]], k: int) -> Dict[str, Any]:
    """计算指标。相关查询（gt_source）算 Recall/MRR/Precision/HitRate；
    无关查询（expected=none）算拒答率（Top-K 有任一命中即算误应答）。
    """
    variant_names = run_result["variant_names"]
    metrics: Dict[str, Dict[str, float]] = {}

    for v in variant_names:
        per_case = run_result["results"][v]
        rec, mrr, prec, hit, rej = [], [], [], [], []
        for (cid, hits, _), case in zip(per_case, cases):
            if case.get("expected") == "none":
                # 无关查询：拒答率 = 正确识别出"无答案"的比例（Top-K 不应命中任何 gt_source）
                # 无关查询没有 gt_source，判据：检索结果最高分低于阈值视为拒答成功
                # 此处用保守方式：只要 Top-K 非空且分数低则拒答；分数来自排序，简化按"是否命中已知来源"判断
                # 这里以"未命中任何相关来源"近似拒答，具体由 score 阈值决定
                rej.append(_is_reject(hits, k))
            else:
                gt_source = case.get("gt_source", "")
                rec.append(_recall_at_k(hits, gt_source, k))
                mrr.append(_mrr_at_k(hits, gt_source, k))
                prec.append(_precision_at_k(hits, gt_source, k))
                hit.append(_recall_at_k(hits, gt_source, k))
        metrics[v] = {
            "recall@K": round(sum(rec) / len(rec), 4) if rec else 0.0,
            "precision@K": round(sum(prec) / len(prec), 4) if prec else 0.0,
            "mrr@K": round(sum(mrr) / len(mrr), 4) if mrr else 0.0,
            "hit_rate@K": round(sum(hit) / len(hit), 4) if hit else 0.0,
            "reject_rate": round(sum(rej) / len(rej), 4) if rej else 0.0,
        }
    return metrics


def _is_reject(hits: List[tuple], k: int, threshold: float = 0.30) -> float:
    """无关查询的拒答判断：Top-1 相似度低于阈值，说明系统没找到真正相关的答案，视为正确拒答。

    无关查询（天气/诗歌/菜谱等）在知识库中无对应内容，理想情况下检索返回的分数应较低。
    若最高分 < threshold，判定系统"识别出无答案"（拒答成功）；否则视为误应答。
    """
    if not hits:
        return 1.0
    top_score = hits[0][2] if len(hits[0]) > 2 else 0.0
    return 1.0 if top_score < threshold else 0.0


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
        reject_html = f"<td>{m.get('reject_rate',0)*100:.1f}%</td>" if m.get("reject_rate") is not None else "<td>—</td>"
        rows += (
            f"<tr><td style='color:{colors[v]};font-weight:600'>{labels[v]}</td>"
            f"<td>{m.get('recall@K',0)*100:.1f}%</td>"
            f"<td>{m.get('precision@K',0)*100:.1f}%</td>"
            f"<td>{m.get('mrr@K',0):.4f}</td>"
            f"<td>{m.get('hit_rate@K',0)*100:.1f}%</td>"
            f"{reject_html}</tr>"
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
  .bar-label{{flex:0 0 240px;font-size:13px;color:#374151;text-align:left}}
  .bar-track{{flex:1 1 auto;height:22px;background:#f3f4f6;border-radius:6px;position:relative;overflow:hidden}}
  .bar{{height:100%;border-radius:6px;background:#10b981}}
  .bar-val{{flex:0 0 56px;font-size:13px;font-weight:600;text-align:right}}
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
      <tr><th style="text-align:left">链路</th><th>Recall@{EVAL_K}</th><th>Precision@{EVAL_K}</th><th>MRR@{EVAL_K}</th><th>HitRate@{EVAL_K}</th><th>无关拒答率</th></tr>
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
            f"<div class='bar-track'><div class='bar' style='width:{max(2,pct)}%;background:{colors[v]}'></div></div>"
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

    # 1. 评估集：优先用手写真实评估集 human_eval_set.json，否则自动构建
    human_path = BASE_DIR / "test_sets" / "human_eval_set.json"
    if human_path.exists():
        dset = json.loads(human_path.read_text(encoding="utf-8"))
        print(f"[评估集] 使用手写真实评估集: {len(dset.get('cases', []))} 条 @ human_eval_set.json")
        n_rel = sum(1 for c in dset["cases"] if c.get("expected") != "none")
        n_irr = sum(1 for c in dset["cases"] if c.get("expected") == "none")
        print(f"       相关查询 {n_rel} 条 + 无关查询 {n_irr} 条")
    else:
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
    print("\n===== 检索链路评估摘要（手写真实评估集） =====")
    for v, m in metrics.items():
        line = (f"  {v:8s} Recall@{EVAL_K}={m['recall@K']*100:.1f}%  "
                f"Prec@{EVAL_K}={m['precision@K']*100:.1f}%  "
                f"MRR={m['mrr@K']:.4f}  Hit={m['hit_rate@K']*100:.1f}%")
        if m.get("reject_rate") is not None:
            line += f"  拒答率={m['reject_rate']*100:.1f}%"
        print(line)
    print(f"\n报告已生成: {report_path}")
    print(f"历史快照: {snap_path}")


if __name__ == "__main__":
    main()
