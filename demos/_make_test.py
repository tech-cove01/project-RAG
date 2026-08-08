"""生成 RAG 清洗模块演示素材（用文件脚本避免 shell 转义问题）。"""
import io, sys
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
import fitz

# 案例1: 真实原生表格（带 CSS 边框，find_tables 可识别中文）
css = "td,th{border:1px solid black;padding:2px}"
html = (
    "<p>第一章 运维监控概述</p>"
    "<p>本节介绍核心监控指标。探 - 索 智能运维，需要关注 指标 与 日志。</p>"
    '<table style="border:1px solid black;border-collapse:collapse">'
    '<tr><th style="border:1px solid black">指标</th>'
    '<th style="border:1px solid black">阈值</th>'
    '<th style="border:1px solid black">说明</th></tr>'
    '<tr><td style="border:1px solid black">CPU</td>'
    '<td style="border:1px solid black">80%</td>'
    '<td style="border:1px solid black">使用率过高告警</td></tr>'
    '<tr><td style="border:1px solid black">内存</td>'
    '<td style="border:1px solid black">70%</td>'
    '<td style="border:1px solid black">OOM 风险</td></tr>'
    '<tr><td style="border:1px solid black">磁盘</td>'
    '<td style="border:1px solid black">60%</td>'
    '<td style="border:1px solid black">容量预警</td></tr>'
    "</table>"
    "<p>结语：系统监控需要关注 指标 与 日志。</p>"
)
doc = fitz.open()
page = doc.new_page()
page.insert_htmlbox(fitz.Rect(50, 50, 560, 760), html, css=css)
doc.save("test_real_table.pdf")
print("test_real_table.pdf created")

# 案例2: 文本里用 | 画的表格（落入 text 分支，演示不误判为 table）
# 用 insert_htmlbox 保证中文可提取（insert_text 默认字体不嵌中文会方块）
html2 = (
    "<p>附录：常用命令对照</p>"
    "<p>命令 | 作用 | 示例</p>"
    "<p>python run.py | 启动服务 | python run.py --debug</p>"
    "<p>docker up | 启容器 | docker compose up</p>"
)
doc2 = fitz.open()
p2 = doc2.new_page()
p2.insert_htmlbox(fitz.Rect(50, 50, 540, 760), html2)
doc2.save("test_text_table.pdf")
print("test_text_table.pdf created")

# 案例3: 纯文本 md（断词+标点+余弦去重）
with open("test_doc.md", "w", encoding="utf-8") as f:
    f.write(
        "# 智能运维手册\n\n"
        "探 - 索 大模型在运维中的应用，需要关注 指标 与 日志；这是核心能力。\n\n"
        "系统监控需要关注 指标 与 日志；这是核心能力。\n\n"
        "（重复测试去重）系统监控需要关注 指标 与 日志；这是核心能力。\n"
    )
print("demo_doc.md created")
