"""临时验证：端到端调用 /demo/graph SSE 端点"""
import sys, json, re
sys.path.insert(0, ".")
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.demo import router

app = FastAPI()
app.include_router(router)
client = TestClient(app)

resp = client.post("/demo/graph")
print("STATUS:", resp.status_code)
print("CONTENT-TYPE:", resp.headers.get("content-type"))
body = resp.text
print("HAS graph data:", '"graph":' in body)
print("BODY LEN:", len(body))

# 提取并解析每条 SSE 事件
events = re.findall(r"data: (\{.*?\})\n", body, re.DOTALL)
print("EVENT COUNT:", len(events))
for ev in events:
    try:
        d = json.loads(ev)
        data = d.get("data") or {}
        if d.get("step") == "graph" and d.get("status") == "success":
            g = data.get("graph", {})
            print("GRAPH step -> nodes:", len(g.get("nodes", [])), "edges:", len(g.get("edges", [])))
        else:
            print(d.get("step"), d.get("status"), "|", d.get("title"))
    except Exception as e:
        print("parse err:", e)
