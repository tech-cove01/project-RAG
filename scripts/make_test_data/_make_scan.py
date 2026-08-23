"""生成扫描件 PDF（无文本层）和一张独立图片，用于演示 OCR / 多模态分支。

用纯 fitz 画图（不依赖 numpy/Pixmap 字节转换），避免编码/构造问题。
"""
import sys
import fitz

w, h = 400, 300

def draw_diagram(page):
    # 浅蓝背景
    page.draw_rect(fitz.Rect(0, 0, w, h), color=(0.94, 0.96, 0.98), fill=(0.94, 0.96, 0.98))
    # 三个节点矩形（模拟流程图）
    page.draw_rect(fitz.Rect(40, 40, 160, 100), color=(0.2, 0.4, 1.0), fill=(0.78, 0.86, 1.0), width=1.5)
    page.draw_rect(fitz.Rect(200, 40, 320, 100), color=(0.2, 0.7, 0.3), fill=(0.86, 1.0, 0.86), width=1.5)
    page.draw_rect(fitz.Rect(120, 160, 280, 220), color=(1.0, 0.6, 0.2), fill=(1.0, 0.9, 0.78), width=1.5)
    # 连线
    page.draw_line(fitz.Point(160, 70), fitz.Point(200, 70), width=1.5)
    page.draw_line(fitz.Point(260, 100), fitz.Point(200, 160), width=1.5)

try:
    # 独立图片：画到临时页 -> 导出 PNG
    tmp = fitz.open()
    pg = tmp.new_page(width=w, height=h)
    draw_diagram(pg)
    pix = pg.get_pixmap()
    pix.save("test_image.png")
    tmp.close()
    print("test_image.png created")

    # 扫描件 PDF：把图片作为唯一内容，不插文字 -> 无文本层 -> 触发 OCR
    doc = fitz.open()
    page = doc.new_page(width=w, height=h)
    page.insert_image(fitz.IRect(0, 0, w, h), pixmap=pix)
    doc.save("test_scan.pdf")
    doc.close()
    print("test_scan.pdf created")
except Exception:
    import traceback
    traceback.print_exc()
    sys.exit(1)
