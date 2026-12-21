import os
import time
import json
import re
import uuid
import asyncio
from typing import AsyncGenerator

import httpx
from dotenv import load_dotenv
from openai import AsyncOpenAI

import tools
from schema import TOOLS_SCHEMA

load_dotenv()

# ==============================
# LLM 配置（读 backend/.env）
# 当前可在 DeepSeek / 本地ngrok 间切换，改 .env 即可
# ==============================
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.deepseek.com")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "deepseek-chat")
APP_VERSION = "2.2"

# 是否走系统代理：
# - 本地 / ngrok 默认 False
# - 公网 DeepSeek 等可用 True，也可在 .env 用 LLM_TRUST_ENV=true/false 强制
_url_l = (LLM_BASE_URL or "").lower()
_is_local_or_ngrok = any(
    x in _url_l
    for x in ("localhost", "127.0.0.1", "0.0.0.0", "ngrok-free.dev", "ngrok.io", "ngrok-free.app")
)
_trust_env_env = os.getenv("LLM_TRUST_ENV", "").strip().lower()
if _trust_env_env in ("1", "true", "yes", "on"):
    LLM_TRUST_ENV = True
elif _trust_env_env in ("0", "false", "no", "off"):
    LLM_TRUST_ENV = False
else:
    LLM_TRUST_ENV = not _is_local_or_ngrok

_default_headers = {}
# ngrok 免费域名需要跳过浏览器警告页，否则部分请求会失败/异常
if "ngrok-free.dev" in _url_l or "ngrok.io" in _url_l or "ngrok-free.app" in _url_l:
    _default_headers = {"ngrok-skip-browser-warning": "true"}

# 本地模型推理较慢，超时设为 600 秒（与测试客户端一致），避免长推理被中断
# 使用 AsyncClient 配合 AsyncOpenAI，避免同步调用阻塞 FastAPI 事件循环
_http_client = httpx.AsyncClient(
    timeout=httpx.Timeout(600.0, connect=30.0),
    trust_env=LLM_TRUST_ENV,
    headers=_default_headers,
)

_client = AsyncOpenAI(
    base_url=LLM_BASE_URL,
    api_key=LLM_API_KEY or "EMPTY",
    http_client=_http_client,
)

print(f"[LLM] base_url={LLM_BASE_URL}")
print(f"[LLM] model={LLM_MODEL}")
print(f"[LLM] trust_env={LLM_TRUST_ENV} headers={list(_default_headers.keys())}")

# LLM 并发上限：同时最多 N 个提问在处理，超出排队
# 内网多人使用时保护 DeepSeek API / 本地 LLM 不被刷爆
LLM_MAX_CONCURRENCY = int(os.getenv("LLM_MAX_CONCURRENCY", "3"))
_LLM_SEMAPHORE = asyncio.Semaphore(LLM_MAX_CONCURRENCY)
print(f"[LLM] max_concurrency={LLM_MAX_CONCURRENCY}")

# 数据查询场景以事实为主，默认温度 0，保证同一问题回答稳定、评测可重复
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0"))

_PROMPT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompt.md")
with open(_PROMPT_PATH, "r", encoding="utf-8-sig") as f:
    SYSTEM_PROMPT = f.read().rstrip()

_SESSIONS: dict = {}
MAX_TOKENS = 6000
SESSION_TTL = 600  # 10 分钟不活跃即过期


def _empty_slots() -> dict:
    return {
        "current_player": None,
        "current_period": None,
        "current_return_type": "total",
    }


def get_session(session_id: str) -> dict:
    # 访问时检测过期：超时立即清除并重建，不依赖后台扫描
    if session_id in _SESSIONS:
        s = _SESSIONS[session_id]
        if time.time() - s["last_active"] > SESSION_TTL:
            del _SESSIONS[session_id]
    if session_id not in _SESSIONS:
        _SESSIONS[session_id] = {
            "messages": [],
            "slots": _empty_slots(),
            "last_active": time.time(),
        }
    return _SESSIONS[session_id]


def clear_session(session_id: str) -> bool:
    if session_id in _SESSIONS:
        _SESSIONS[session_id]["messages"] = []
        _SESSIONS[session_id]["slots"] = _empty_slots()
        _SESSIONS[session_id]["last_active"] = time.time()
        return True
    return False


def build_system_prompt(session: dict) -> str:
    slots = session["slots"]
    slots_str = ""
    if slots["current_player"]:
        slots_str += f"\n【当前讨论选手】{slots['current_player']}"
    if slots["current_period"]:
        slots_str += f"\n【当前讨论期数】第{slots['current_period']}期"
    slots_str += f"\n【当前收益类型】{slots['current_return_type']}"
    slots_str += (
        "\n【再次强调】只回答AI策略收益比赛数据问题；"
        "对投资建议/闲聊/无关问题必须拒绝，不要给通用投资注意事项。"
    )
    return SYSTEM_PROMPT + slots_str


def update_slots(session: dict, tool_name: str, args: dict, result: dict):
    slots = session["slots"]
    player_keys = ("player", "player_a", "player_b")
    player_tools = {
        "get_player_return", "get_player_history", "get_player_best",
        "get_player_worst", "get_player_invalid", "compare_players",
        "get_player_rank_summary",
    }
    period_tools = {
        "get_player_return", "get_period_ranking", "get_period_top",
        "get_period_bottom", "get_invalid_strategies", "compare_players",
        "get_period_rank_range", "get_player_by_value",
    }
    if tool_name in player_tools:
        for key in player_keys:
            if key in args and args[key]:
                slots["current_player"] = args[key]
                break
        if tool_name == "compare_players" and args.get("player_a"):
            slots["current_player"] = args["player_a"]
    if tool_name in period_tools and "period" in args:
        slots["current_period"] = args["period"]
    if tool_name in ("get_player_best", "get_player_worst") and isinstance(result, dict):
        if result.get("period") is not None:
            slots["current_period"] = result.get("period")
    if "return_type" in args and args["return_type"] in ("total", "im_long", "im_short"):
        slots["current_return_type"] = args["return_type"]


def count_tokens(messages: list) -> int:
    total = 0
    for m in messages:
        content = str(m.get("content", "")) + str(m.get("tool_calls", ""))
        cn = sum(1 for c in content if "\u4e00" <= c <= "\u9fff")
        en = len(content) - cn
        # 中文实际约 1.5-2 token/字，按 *2 估算更接近真实
        total += cn * 2 + en // 4 + 10
    return total


def has_old_tool_result(messages: list) -> bool:
    tool_msg_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    # 门槛 4：至少累积 4 条 tool 结果才触发压缩，避免刚有 2 条就压
    return len(tool_msg_indices) > 4


def compress_oldest_tool_result(messages: list):
    for i, m in enumerate(messages):
        if m.get("role") == "assistant" and m.get("tool_calls"):
            tool_results = []
            for j in range(i + 1, len(messages)):
                if messages[j].get("role") == "tool":
                    tool_results.append(messages[j])
                else:
                    break
            if tool_results:
                summary_parts = []
                for tc in m["tool_calls"]:
                    fname = tc["function"]["name"]
                    fargs = tc["function"]["arguments"]
                    summary_parts.append(f"调用{fname}({fargs})")
                for tr in tool_results:
                    content = tr.get("content", "")
                    if len(content) > 100:
                        content = content[:100] + "...(已压缩)"
                    summary_parts.append(f"结果摘要:{content}")
                new_msg = {"role": "assistant", "content": "[历史工具调用] " + " | ".join(summary_parts)}
                num_tool_msgs = len(tool_results)
                messages[i:i + 1 + num_tool_msgs] = [new_msg]
                return
            break


def drop_oldest_dialog_pair(messages: list):
    for i, m in enumerate(messages):
        # 跳过压缩生成的 assistant 摘要，只删真实 user→assistant 对话
        if m.get("role") == "user":
            for j in range(i + 1, len(messages)):
                if messages[j].get("role") == "assistant" and not messages[j].get("tool_calls"):
                    del messages[i:j + 1]
                    return
            del messages[i]
            return


def trim_messages(session: dict):
    msgs = session["messages"]
    while count_tokens(msgs) > MAX_TOKENS and len(msgs) > 4:
        before = (len(msgs), count_tokens(msgs))
        if has_old_tool_result(msgs):
            compress_oldest_tool_result(msgs)
        else:
            drop_oldest_dialog_pair(msgs)
        # 兜底：本轮没压缩掉任何内容时（例如 tool 结果缺少可压缩的父级 assistant 消息），
        # 强制丢弃最老一对；仍然不动就直接退出，避免 while 空转把请求卡死。
        if (len(msgs), count_tokens(msgs)) == before:
            drop_oldest_dialog_pair(msgs)
            if (len(msgs), count_tokens(msgs)) == before:
                break


async def cleanup_expired_sessions():
    while True:
        await asyncio.sleep(600)  # 每 10 分钟扫描一次，清理不再访问的僵尸 session
        now = time.time()
        expired = [sid for sid, s in _SESSIONS.items() if now - s["last_active"] > SESSION_TTL]
        for sid in expired:
            del _SESSIONS[sid]
        if expired:
            print(f"[清理] 删除{len(expired)}个过期session")


def _sse(event_type: str, data: dict) -> str:
    return f"event: {event_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _parse_text_tool_calls(content: str) -> list:
    """解析本地弱模型把工具调用写进正文的情况。

    支持例如：
    - {"name": "get_period_list", "arguments": {}}
    - {"tool": "get_period_list", "parameters": {...}}
    - ```json ... ```
    - <tool_call>...</tool_call>
    """
    if not content or not str(content).strip():
        return []
    text = str(content).strip()
    text = re.sub(r"```(?:json|tool|function)?\s*", "", text, flags=re.I)
    text = text.replace("```", "").strip()
    text = re.sub(r"</?tool_call>", "", text, flags=re.I).strip()

    candidates = [text]
    for m in re.finditer(r"\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", text, flags=re.S):
        candidates.append(m.group(0))

    parsed = []
    seen = set()
    known = set(tools.TOOL_REGISTRY.keys()) if hasattr(tools, "TOOL_REGISTRY") else set()

    for raw in candidates:
        raw = raw.strip()
        if not raw.startswith("{"):
            continue
        obj = None
        try:
            obj = json.loads(raw)
        except Exception:
            try:
                obj = json.loads(raw.replace("'", '"'))
            except Exception:
                continue
        if not isinstance(obj, dict):
            continue

        name = obj.get("name") or obj.get("tool") or obj.get("function")
        if isinstance(name, dict):
            args = name.get("arguments") or name.get("parameters") or name.get("args") or {}
            name = name.get("name")
        else:
            args = (
                obj.get("arguments")
                or obj.get("parameters")
                or obj.get("args")
                or {}
            )

        if not name or not isinstance(name, str):
            continue
        name = name.strip()
        if known and name not in known:
            continue
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except Exception:
                args = {}
        if not isinstance(args, dict):
            args = {}
        key = (name, json.dumps(args, ensure_ascii=False, sort_keys=True))
        if key in seen:
            continue
        seen.add(key)
        parsed.append({"name": name, "arguments": args})

    return parsed


def _is_probably_raw_tool_payload(content: str) -> bool:
    """正文是否几乎只是工具调用 JSON（不应直接展示给用户）。"""
    if not content:
        return False
    text = str(content).strip()
    if not _parse_text_tool_calls(text):
        return False
    cleaned = re.sub(r"`.*?`", "", text, flags=re.S)
    cleaned = re.sub(r"\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", "", cleaned, flags=re.S)
    cleaned = cleaned.strip()
    # 去掉 JSON 后仍有较完整中文说明，则不是纯工具调用文本
    if re.search(r"[\u4e00-\u9fff]{4,}", cleaned):
        return False
    return True


async def _call_llm(messages: list, stream: bool = False):
    return await _client.chat.completions.create(
        model=LLM_MODEL,
        messages=messages,
        tools=TOOLS_SCHEMA,
        stream=stream,
        temperature=LLM_TEMPERATURE,
    )


async def _stream_answer(session: dict, messages_for_llm: list) -> AsyncGenerator[str, None]:
    yield _sse("thinking", {"content": "正在生成回答..."})
    try:
        stream_resp = await _call_llm(messages_for_llm, stream=True)
        full_answer = ""
        async for chunk in stream_resp:
            if chunk.choices and chunk.choices[0].delta.content:
                delta = chunk.choices[0].delta.content
                full_answer += delta
                yield _sse("answer", {"delta": delta})
        if not full_answer:
            full_answer = "（无回答）"
            yield _sse("answer", {"delta": full_answer})
        session["messages"].append({"role": "assistant", "content": full_answer})
    except Exception as e:
        answer = f"生成回答失败: {e}"
        session["messages"].append({"role": "assistant", "content": answer})
        yield _sse("answer", {"delta": answer})


async def run_agent(session_id: str, query: str) -> AsyncGenerator[str, None]:
    session = get_session(session_id)
    session["messages"].append({"role": "user", "content": query})
    session["last_active"] = time.time()
    max_rounds = 10

    # 并发控制：超出上限时先提示"排队中"，获取信号量后才开始处理
    if _LLM_SEMAPHORE.locked():
        yield _sse("queueing", {"message": "排队中，请稍候..."})
    async with _LLM_SEMAPHORE:
        yield _sse("thinking", {"content": "正在分析问题..."})

        for round_idx in range(max_rounds):
            try:
                system_prompt = build_system_prompt(session)
                trim_messages(session)
                messages_for_llm = [{"role": "system", "content": system_prompt}] + session["messages"]
                resp = await _call_llm(messages_for_llm, stream=False)
                msg = resp.choices[0].message

                # 标准 tool_calls；若无，则解析本地模型输出的“文本版工具调用”
                effective_tool_calls = []
                if msg.tool_calls:
                    for tc in msg.tool_calls:
                        try:
                            args = json.loads(tc.function.arguments or "{}")
                        except json.JSONDecodeError:
                            args = {}
                        effective_tool_calls.append({
                            "id": getattr(tc, "id", None) or f"call_{uuid.uuid4().hex[:12]}",
                            "name": tc.function.name,
                            "arguments": args,
                        })
                elif msg.content:
                    for item in _parse_text_tool_calls(msg.content):
                        effective_tool_calls.append({
                            "id": f"call_{uuid.uuid4().hex[:12]}",
                            "name": item["name"],
                            "arguments": item.get("arguments") or {},
                        })

                if effective_tool_calls:
                    # 只要解析出工具调用，强制清空 content，避免"文本+工具调用"混合消息
                    # 强化小模型走标准 tool_calls 的习惯，不纵容把工具 JSON 写进正文
                    session["messages"].append({
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": tc["id"],
                                "type": "function",
                                "function": {
                                    "name": tc["name"],
                                    "arguments": json.dumps(tc["arguments"], ensure_ascii=False),
                                },
                            }
                            for tc in effective_tool_calls
                        ],
                    })
                    for tc in effective_tool_calls:
                        tool_name = tc["name"]
                        tool_args = tc["arguments"] if isinstance(tc["arguments"], dict) else {}
                        if "top_n" in tool_args and isinstance(tool_args["top_n"], (int, float)) and tool_args["top_n"] > 20:
                            tool_args["top_n"] = 20
                        yield _sse("tool_call", {"tool": tool_name, "args": tool_args, "round": round_idx + 1})
                        result = await asyncio.to_thread(tools.dispatch_tool, tool_name, tool_args)
                        try:
                            result_str = json.dumps(result, ensure_ascii=False, default=str)
                            result_clean = json.loads(result_str)
                        except Exception:
                            result_str = str(result)
                            result_clean = {"raw": result_str}
                        yield _sse("tool_result", {"tool": tool_name, "result": result_clean, "round": round_idx + 1})
                        if result_clean.get("ok"):
                            update_slots(session, tool_name, tool_args, result_clean.get("data", {}))
                        session["messages"].append({
                            "role": "tool",
                            "tool_call_id": tc["id"] if isinstance(tc, dict) else tc.id,
                            "content": result_str,
                        })
                    session["last_active"] = time.time()
                    continue

                if msg.content and not _is_probably_raw_tool_payload(msg.content):
                    yield _sse("thinking", {"content": "正在生成回答..."})
                    answer = msg.content
                    session["messages"].append({"role": "assistant", "content": answer})
                    chunk_size = 20
                    for i in range(0, len(answer), chunk_size):
                        yield _sse("answer", {"delta": answer[i:i + chunk_size]})
                        await asyncio.sleep(0)
                    session["last_active"] = time.time()
                    yield _sse("done", {"rounds": round_idx + 1})
                    return

                async for event in _stream_answer(session, messages_for_llm):
                    yield event
                session["last_active"] = time.time()
                yield _sse("done", {"rounds": round_idx + 1})
                return
            except Exception as e:
                yield _sse("error", {"message": f"第{round_idx + 1}轮调用失败: {str(e)}"})
                msgs = session["messages"]
                if msgs and msgs[-1].get("role") == "assistant" and msgs[-1].get("tool_calls"):
                    msgs.pop()
                if msgs and msgs[-1].get("role") == "user":
                    msgs.pop()
                return
        yield _sse("error", {"message": f"达到最大轮次{max_rounds}，可能存在死循环"})


async def check_llm_health() -> dict:
    try:
        await _client.chat.completions.create(
            model=LLM_MODEL,
            messages=[{"role": "user", "content": "ping"}],
            max_tokens=5,
        )
        return {
            "ok": True,
            "model": LLM_MODEL,
            "base_url": LLM_BASE_URL,
            "version": APP_VERSION,
            "trust_env": LLM_TRUST_ENV,
        }
    except Exception as e:
        err = str(e)
        hint = ""
        if "10061" in err or "积极拒绝" in err or "Connection refused" in err.lower():
            hint = "连接被拒绝：请确认本地模型服务/ngrok 已启动；若使用系统代理，可在 .env 设置 LLM_TRUST_ENV=false"
        elif "ngrok" in (LLM_BASE_URL or "").lower() and ("403" in err or "browser" in err.lower()):
            hint = "ngrok 拦截：请确认已启用 ngrok-skip-browser-warning 请求头"
        elif "NotFound" in err or "model" in err.lower() and "not" in err.lower():
            hint = "模型名可能不正确：请对照 /v1/models 返回的 id 填写 LLM_MODEL"
        return {
            "ok": False,
            "error": err,
            "hint": hint,
            "model": LLM_MODEL,
            "base_url": LLM_BASE_URL,
            "version": APP_VERSION,
            "trust_env": LLM_TRUST_ENV,
        }
