"""RAG 数据清洗模块演示脚本（一键跑通三种案例）。

用法：
    D:\Python\python.exe test_clean.py

输出：test_output.txt（UTF-8，避免控制台乱码）

演示覆盖：
    案例1: test_real_table.pdf   —— 含真实原生表格（画线构造），验证 table_md + table_summary 双输出
    案例2: test_text_table.pdf   —— 文本里用 | 画的表格，验证落入 text 分支（不做表格双输出）
    案例3: test_doc.md            —— 纯文本，验证断词合并/全角空格/标点归一 + 余弦去重
"""

import io
import sys

# 强制 UTF-8 输出，避免 Windows 控制台 GBK 乱码
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from app.config import config
from app.services.data_cleaning_service import data_cleaning_service


def run_case(name: str, file_path: str, out: io.StringIO) -> None:
    out.write(f"\n{'=' * 60}\n")
    out.write(f"案例: {name}  ({file_path})\n")
    out.write(f"{'=' * 60}\n")
    try:
        result = data_cleaning_service.clean_file(file_path)
        # 精简打印：不把整段 content 全输出，避免过长；展示结构与关键字段
        out.write(f"source         : {result.source}\n")
        out.write(f"total_chunks   : {result.cleaning_stats.total_chunks}\n")
        out.write(f"ocr_used       : {result.cleaning_stats.ocr_used}\n")
        out.write(f"low_confidence : {result.cleaning_stats.low_confidence_count}\n")
        out.write(f"encrypted_skip : {result.cleaning_stats.encrypted_skipped}\n")
        for c in result.chunks:
            out.write(f"  --- chunk_id={c.chunk_id} type={c.type} page={c.page}\n")
            if c.type == "table":
                out.write(f"      table_summary: {c.table_summary}\n")
                out.write(f"      table_md:\n{c.table_md}\n")
            else:
                preview = c.content[:80].replace("\n", "\\n")
                out.write(f"      content: {preview}{'...' if len(c.content) > 80 else ''}\n")
    except Exception as e:
        out.write(f"[ERROR] {type(e).__name__}: {e}\n")


def main() -> None:
    buf = io.StringIO()
    buf.write("RAG 数据清洗演示\n")
    _vlm_on = str(config.enable_vlm).strip().lower() == "true" and bool(config.zhipu_api_key)
    buf.write(f"enable_vlm = {_vlm_on}  (true 才会调真实视觉模型)\n")
    buf.write(f"zhipu_vlm_model = {config.zhipu_vlm_model}\n")

    run_case("真实原生表格 PDF", "test_real_table.pdf", buf)
    run_case("文本竖线表格 PDF", "test_text_table.pdf", buf)
    run_case("纯文本 MD（断词+去重）", "test_doc.md", buf)
    run_case("扫描件 PDF（无文本层→OCR）", "test_scan.pdf", buf)
    run_case("独立图片（多模态描述）", "test_image.png", buf)

    text = buf.getvalue()
    with open("test_output.txt", "w", encoding="utf-8") as f:
        f.write(text)
    # 同时打印到控制台（UTF-8）
    print(text)


if __name__ == "__main__":
    main()
