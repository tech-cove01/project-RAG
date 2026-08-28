"""tests/data 批量入库脚本（稳健版）：清洗 + 分割 + 去重入库，单文件失败不中断。

用途：
- 先把 tests/data 下所有文件清洗切块入库，构建可评估的 RAG 知识库。
- 支持控制范围：只入前 N 个、只入某几种类型，便于先验证少量文件效果再全量。

用法（在项目根目录）：
    python scripts/bulk_ingest.py                    # 入库全部文件
    python scripts/bulk_ingest.py --limit 5          # 只入库前 5 个文件（按排序）
    python scripts/bulk_ingest.py --types md,txt      # 只入库 md 和 txt
    python scripts/bulk_ingest.py --data tests/data   # 指定数据目录（默认 tests/data）

说明：
- PDF 走完整清洗链路（含无文本层时的 RapidOCR 提取）。
- 单页 OCR 卡死会自动跳过（不拖垮整份文档）。
- 每文件先删旧数据再写入（去重覆盖），统计写入/跳过/覆盖数。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

# 强制 UTF-8 输出，避免 Windows 控制台 GBK 乱码
if hasattr(sys.stdout, "buffer"):
    sys.stdout = __import__("io").TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 支持的扩展名 -> 类型
EXT_TYPE = {
    ".md": "md", ".markdown": "md",
    ".txt": "txt",
    ".pdf": "pdf",
    ".png": "img", ".jpg": "img", ".jpeg": "img", ".gif": "img", ".webp": "img", ".bmp": "img",
}


def collect_files(data_dir: Path, types: List[str], limit: int, excludes: List[str] = None) -> List[Path]:
    """按类型和数量收集待入库文件，按 (类型, 文件名) 排序保证稳定顺序。
    excludes: 文件名包含任一关键词的文件将被排除（如跳过需 OCR 的大 PDF）。"""
    excludes = excludes or []
    files = []
    for f in data_dir.rglob("*"):
        if not f.is_file():
            continue
        ext = f.suffix.lower()
        t = EXT_TYPE.get(ext)
        if t is None:
            continue
        if types and t not in types:
            continue
        if any(k in f.name for k in excludes):
            continue
        files.append((t, f))
    files.sort(key=lambda x: (x[0], x[1].name))
    if limit > 0:
        files = files[:limit]
    return [f for _, f in files]


def build_content(cleaned) -> str:
    """把清洗结果拼装为可分割文本（table 用 summary + md）。"""
    parts = []
    for c in cleaned.chunks:
        if c.type == "table":
            if c.table_summary:
                parts.append(c.table_summary)
            if c.table_md:
                parts.append(c.table_md)
        else:
            parts.append(c.content)
    return "\n\n".join(p for p in parts if p and p.strip())


def _is_image_only_pdf(f: Path) -> bool:
    """检测 PDF 是否无文本层（纯图片/扫描件，需要 OCR）。"""
    try:
        import fitz
        doc = fitz.open(f)
        has_text = any(doc[i].get_text().strip() for i in range(min(doc.page_count, 5)))
        doc.close()
        return not has_text
    except Exception:
        return False


def _ocr_pdf_text(f: Path) -> Tuple[str, int, int]:
    """对无文本层 PDF 逐页 OCR（每页线程池+25s超时，卡死页跳过），返回 (拼接文本, 有效页数, 总页数)。

    不依赖 data_cleaning_service._clean_pdf，避免其同步 OCR 在连续处理大量页时的死锁问题。
    """
    import fitz
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout
    from app.services.rapid_ocr_service import rapid_ocr_service

    doc = fitz.open(f)
    texts = []
    total = doc.page_count
    for pnum in range(total):
        raw = doc[pnum].get_text().strip()
        if raw:
            texts.append(raw)
            continue
        try:
            with ThreadPoolExecutor(max_workers=1) as ex:
                pix = doc[pnum].get_pixmap()
                img_bytes = pix.tobytes("png")
                fut = ex.submit(rapid_ocr_service.ocr_bytes, img_bytes)
                text = fut.result(timeout=25)
            if text and text.strip():
                texts.append(text.strip())
        except FutTimeout:
            pass  # 单页卡死：跳过，不拖垮整份
        except Exception:
            pass
    doc.close()
    return "\n\n".join(texts), len(texts), total


def process_file(f: Path, verbose: bool = True) -> Dict[str, Any]:
    """清洗 + 分割 + 入库单个文件，返回统计。"""
    from app.services.data_cleaning_service import data_cleaning_service
    from app.services.document_splitter_service import document_splitter_service
    from app.services.vector_store_manager import vector_store_manager

    t0 = time.time()
    name = f.name
    row: Dict[str, Any] = {"file": name, "status": "ok", "type": EXT_TYPE.get(f.suffix.lower(), "?")}

    try:
        # 1. 清洗
        # 无文本层 PDF（纯图片/扫描件）走独立逐页 OCR（避免 _clean_pdf 同步 OCR 死锁）
        if f.suffix.lower() == ".pdf" and _is_image_only_pdf(f):
            content, ocr_pages, total_pages = _ocr_pdf_text(f)
            row["clean_chunks"] = ocr_pages
            row["ocr_used"] = True
            row["low_conf"] = total_pages - ocr_pages
            if not content.strip():
                row["status"] = "empty"
                row["error"] = "OCR 后内容为空"
                return row
        else:
            cleaned = data_cleaning_service.clean_file(str(f))
            stats = cleaned.cleaning_stats
            row["clean_chunks"] = stats.total_chunks
            row["ocr_used"] = stats.ocr_used
            row["low_conf"] = stats.low_confidence_count
            content = build_content(cleaned)
            if not content.strip():
                row["status"] = "empty"
                row["error"] = "清洗后内容为空"
                return row

        # 2. 分割
        docs = document_splitter_service.split_document(content, f.as_posix())
        row["split_chunks"] = len(docs)

        # 3. 去重入库
        if docs:
            res = vector_store_manager.ingest_documents_with_dedup(docs)
            row["inserted"] = res.get("inserted", 0)
            row["skipped"] = res.get("skipped_duplicates", 0)
            row["deleted_old"] = res.get("deleted_old", 0)
        else:
            row["inserted"] = 0
            row["status"] = "no_chunks"

    except Exception as e:
        row["status"] = "error"
        row["error"] = f"{type(e).__name__}: {e}"

    row["elapsed_s"] = round(time.time() - t0, 1)
    if verbose:
        msg = (f"  [{row['type']:3s}] {name:45s} 清洗{row.get('clean_chunks',0)}块/"
               f"切块{row.get('split_chunks',0)} 写入{row.get('inserted',0)}"
               f" 状态={row['status']} 耗时{row['elapsed_s']}s")
        if row.get("ocr_used"):
            msg += " [OCR]"
        print(msg, flush=True)
    return row


def main() -> None:
    ap = argparse.ArgumentParser(description="tests/data 批量入库")
    ap.add_argument("--data", default="tests/data", help="数据目录")
    ap.add_argument("--types", default="", help="逗号分隔类型: md,txt,pdf,img")
    ap.add_argument("--limit", type=int, default=0, help="只入库前 N 个文件")
    ap.add_argument("--files", default="", help="指定具体文件路径（逗号分隔，优先于 types/limit）")
    ap.add_argument("--exclude", default="", help="排除文件名包含这些关键词的文件（逗号分隔）")
    ap.add_argument("--json", default="bulk_ingest_result.json", help="结果 JSON 输出路径")
    args = ap.parse_args()

    data_dir = Path(args.data)
    if not data_dir.is_dir():
        print(f"数据目录不存在: {data_dir}")
        return

    types = [t.strip() for t in args.types.split(",") if t.strip()]
    if args.files:
        # 优先用 --files 指定的文件（剥离可能残留的包裹引号）
        files = []
        for fp in args.files.split(","):
            fp = fp.strip().strip('"').strip("'")
            p = Path(fp)
            if not p.is_absolute():
                p = data_dir / p
            if p.is_file():
                files.append(p)
            else:
                print(f"  警告: 文件不存在，跳过 {fp}")
        print(f"指定 {len(files)} 个文件")
    else:
        excludes = [k.strip() for k in args.exclude.split(",") if k.strip()]
        files = collect_files(data_dir, types, args.limit, excludes)

    type_stats: Dict[str, int] = {}
    for f in files:
        t = EXT_TYPE.get(f.suffix.lower(), "?")
        type_stats[t] = type_stats.get(t, 0) + 1
    print(f"待入库 {len(files)} 个文件，类型分布: {type_stats}")
    if args.limit:
        print(f"（限制只入库前 {args.limit} 个）")

    total_ok = total_inserted = total_fail = 0
    results = []
    for f in files:
        row = process_file(f)
        results.append(row)
        if row["status"] == "ok":
            total_ok += 1
            total_inserted += row.get("inserted", 0)
        else:
            total_fail += 1

    # 输出汇总 JSON
    summary = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total_files": len(files),
        "ok": total_ok,
        "failed": total_fail,
        "total_inserted": total_inserted,
        "type_distribution": type_stats,
        "results": results,
    }
    out = Path(args.json)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n===== 入库完成 =====")
    print(f"  成功 {total_ok} / 失败 {total_fail}，共写入 {total_inserted} 个分片")
    print(f"  明细: {out}")
    if total_fail:
        print("\n  失败文件:")
        for r in results:
            if r["status"] != "ok":
                print(f"    {r['file']}: {r.get('error','')}")


if __name__ == "__main__":
    main()
