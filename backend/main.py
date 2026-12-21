import os
import json
import uuid
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import StreamingResponse, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import tools
import agent
from schema import TOOLS_SCHEMA

_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
_META_PATH = os.path.join(_DATA_DIR, "_meta.json")


def _read_data_meta() -> dict:
    """读取本地 data/_meta.json（各期数据截止日期），文件缺失或损坏时返回空字典。"""
    try:
        with open(_META_PATH, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    print("[启动] 加载本地数据...")
    rows = tools.refresh_data()
    print(f"[启动] 数据加载完成，共{rows}行")
    cleanup_task = asyncio.create_task(agent.cleanup_expired_sessions())
    print("[启动] session清理任务已启动")
    print(f"[启动] 版本 {agent.APP_VERSION}，工具数 {len(TOOLS_SCHEMA)}")
    yield
    cleanup_task.cancel()
    print("[关闭] 服务停止")


app = FastAPI(title="AI策略收益比赛助手", version=agent.APP_VERSION, lifespan=lifespan)


class ChatRequest(BaseModel):
    session_id: str
    query: str


@app.post("/api/chat")
async def chat(req: ChatRequest):
    session_id = req.session_id
    query = req.query

    async def event_stream():
        try:
            async for event in agent.run_agent(session_id, query):
                yield event.encode("utf-8")
        except Exception as e:
            err = agent._sse("error", {"message": f"服务异常: {str(e)}"})
            yield err.encode("utf-8")

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/session")
async def create_session():
    session_id = str(uuid.uuid4())
    agent.get_session(session_id)
    return {"session_id": session_id}


@app.delete("/api/session/{session_id}")
async def delete_session(session_id: str):
    ok = agent.clear_session(session_id)
    return {"ok": ok, "session_id": session_id}


@app.post("/api/refresh")
async def refresh_data():
    """重新加载 backend/data 下的本地 CSV（手动兜底接口，前端不调用）。

    本仓库的数据是固定的合成数据集，因此只做本地重载，不做任何远程拉取。
    """
    try:
        rows = tools.refresh_data()
        df = tools.get_df()
        return {
            "ok": True,
            "rows": rows,
            "periods": sorted(df["period"].unique().tolist()),
            "latest_data_date": _read_data_meta().get("latest_data_date"),
            "version": agent.APP_VERSION,
        }
    except Exception as e:
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})


@app.get("/api/health")
async def health():
    llm_status = await agent.check_llm_health()
    try:
        df = tools.get_df()
        data_status = {
            "rows": len(df),
            "periods": sorted(df["period"].unique().tolist()),
            "players": int(df["player"].nunique()),
            "latest_data_date": _read_data_meta().get("latest_data_date"),
        }
    except Exception as e:
        data_status = {"error": str(e)}
    return {
        "version": agent.APP_VERSION,
        "tool_count": len(TOOLS_SCHEMA),
        "llm": llm_status,
        "data": data_status,
        "sessions": len(agent._SESSIONS),
    }


FRONTEND_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")


@app.get("/")
async def index():
    index_path = os.path.join(FRONTEND_DIR, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return JSONResponse(status_code=404, content={"error": "frontend/index.html not found"})


if os.path.exists(FRONTEND_DIR):
    app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("SERVER_PORT", "8000"))
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=False)
