"""临时验证脚本：启动 monitor MCP server 并通过 fastmcp 客户端调用工具。"""
import asyncio
import subprocess
import sys
import time

BASE = r"d:/桌面/The ALL/project/agentic RAG/agentic RAG/Agentic RAG"
SERVER = BASE + r"/mcp_servers/monitor_server.py"


async def main():
    proc = subprocess.Popen(
        [sys.executable, SERVER],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    time.sleep(4)  # 等待 server 就绪
    try:
        from fastmcp import Client
        async with Client("http://127.0.0.1:8004/mcp") as client:
            tools = await client.list_tools()
            names = [t.name for t in tools]
            print("== 已注册工具 ==")
            print(names)

            for tool_name, args in [
                ("query_cpu_metrics", {"service_name": "python"}),
                ("query_memory_metrics", {"service_name": "python"}),
                ("query_prometheus_alerts", {}),
            ]:
                try:
                    res = await client.call_tool(tool_name, args)
                    texts = [c.text for c in res.content if hasattr(c, "text")]
                    print(f"\n== {tool_name} ==")
                    for t in texts:
                        print(t[:600])
                except Exception as e:
                    print(f"\n== {tool_name} 调用失败: {e}")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    asyncio.run(main())
