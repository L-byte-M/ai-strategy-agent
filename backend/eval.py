"""离线评测脚本：量化工具层与 Agent 链路在合成数据上的表现。

两种模式，均无需外网：

1. ``python eval.py --tools``
   不调用大模型，直接 ``import tools`` → ``tools.dispatch_tool(name, args)``，
   逐条校验「工具是否被正确调用」+「关键字段数值是否与期望一致」。
   适合 CI / 无 LLM 环境下的回归测试。

2. ``python eval.py --agent``
   真跑 ``agent.run_agent()``（需在 ``backend/.env`` 配置 LLM，会消耗 token），
   解析 SSE 事件流，统计工具调用成功率、平均工具轮次、答案是否带出期望数值。

用法（在 backend 目录下执行，依赖 pandas / fastapi 等已安装）：

    python eval.py --tools
    python eval.py --agent
    python eval.py --tools --qa eval/qa.jsonl     # 指定其他用例文件

用例文件为 JSONL（每行一条），字段约定：

    {
      "id": 1,                                   # 用例编号
      "query": "第一期李四的总收益是多少？",       # 中文问题（--agent 模式用）
      "tool": "get_player_return",               # 期望调用的工具名
      "args": {...},                             # 期望参数（--tools 模式直接执行）
      "expect": {"value_display": "7.89%"},      # 期望字段，键支持 "items.0.name" 点路径
      "answer_must_contain": ["7.89"]            # 答案必须包含的字符串（--agent 模式用）
    }
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid
from typing import Any

# 让 eval.py 以 `python eval.py` 直接运行时也能 import 到同目录下的 tools / agent / schema
_BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

# 用例文件固定放在 backend/eval/qa.jsonl
DEFAULT_QA_PATH = os.path.join(_BACKEND_DIR, "eval", "qa.jsonl")

# 数值比较容差，用于规避 float 表示误差（如 0.0877 vs 0.08770000000000001）
_FLOAT_TOL = 1e-6


def load_cases(path: str) -> list[dict]:
    """读取 JSONL 用例文件，返回用例列表。

    使用 utf-8-sig 打开，兼容带 BOM 与不带 BOM 两种文件。
    空行与以 # 开头的注释行会被跳过。
    """
    cases: list[dict] = []
    with open(path, "r", encoding="utf-8-sig") as f:
        for line_no, line in enumerate(f, 1):
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            try:
                cases.append(json.loads(text))
            except json.JSONDecodeError as e:
                raise ValueError(f"{path} 第{line_no}行不是合法 JSON: {e}") from e
    return cases


def resolve_path(data: Any, path: str) -> tuple[bool, Any]:
    """按点路径取字段值，返回 (是否取到, 值)。

    支持 dict 键与 list 下标混合，例如 ``items.0.value_display``。
    """
    cur = data
    for seg in path.split("."):
        if isinstance(cur, dict):
            if seg not in cur:
                return False, None
            cur = cur[seg]
        elif isinstance(cur, list):
            try:
                idx = int(seg)
            except ValueError:
                return False, None
            if idx < 0 or idx >= len(cur):
                return False, None
            cur = cur[idx]
        else:
            return False, None
    return True, cur


def match_value(expected: Any, actual: Any) -> bool:
    """比较期望值与实际值：数值按容差比较，布尔/字符串严格相等。"""
    if isinstance(expected, bool) or isinstance(actual, bool):
        return bool(expected) == bool(actual)
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return abs(float(expected) - float(actual)) <= _FLOAT_TOL
    return str(expected) == str(actual)


def check_expect(data: Any, expect: dict) -> list[str]:
    """逐字段校验 expect，返回失败描述列表（空列表表示全部通过）。"""
    failures: list[str] = []
    for path, expected in (expect or {}).items():
        found, actual = resolve_path(data, path)
        if not found:
            failures.append(f"字段 {path} 不存在")
            continue
        if not match_value(expected, actual):
            failures.append(f"字段 {path} 期望 {expected!r}，实际 {actual!r}")
    return failures


def _pct(part: int, total: int) -> str:
    """格式化百分比，total 为 0 时返回 '-'，避免除零。"""
    if total <= 0:
        return "-"
    return f"{part / total * 100:.2f}%"


def run_tool_mode(cases: list[dict]) -> int:
    """--tools 模式：直接调用工具层，不经过大模型。返回进程退出码。"""
    import tools

    tools.refresh_data()  # 预热：数据加载不计入单条用例耗时

    tool_ok_count = 0
    assert_total = 0
    assert_ok_count = 0
    failures: list[str] = []

    for case in cases:
        case_id = case.get("id")
        tool_name = case.get("tool", "")
        args = case.get("args", {}) or {}
        expect = case.get("expect", {}) or {}
        assert_total += len(expect)

        result = tools.dispatch_tool(tool_name, args)
        if not result.get("ok"):
            failures.append(f"[#{case_id}] {case.get('query', '')} → 工具 {tool_name} 调用失败: {result.get('error')}")
            continue
        tool_ok_count += 1

        problems = check_expect(result.get("data"), expect)
        assert_ok_count += len(expect) - len(problems)
        if problems:
            failures.append(f"[#{case_id}] {case.get('query', '')} → " + "；".join(problems))

    total = len(cases)
    passed_cases = total - len(failures)
    print("=" * 66)
    print("eval --tools（离线：直接调用工具层，不调用大模型）")
    print("=" * 66)
    print(f"用例数: {total}")
    print(f"工具选择正确率: {tool_ok_count}/{total} ({_pct(tool_ok_count, total)})")
    print(f"数值断言通过率: {assert_ok_count}/{assert_total} ({_pct(assert_ok_count, assert_total)})")
    print(f"整条用例通过率: {passed_cases}/{total} ({_pct(passed_cases, total)})")
    if failures:
        print(f"\n失败用例清单（{len(failures)} 条）:")
        for msg in failures:
            print(f"  - {msg}")
    else:
        print("\n失败用例清单: 无")
    return 0 if not failures else 1


def parse_sse(raw: str) -> tuple[str, dict]:
    """把 agent 产出的一条 SSE 文本解析成 (事件名, 数据字典)。

    形如 ``event: tool_call\ndata: {...}\n\n``；解析失败时返回 (事件名, {})。
    """
    event = ""
    data_lines: list[str] = []
    for line in raw.splitlines():
        if line.startswith("event:"):
            event = line[len("event:"):].strip()
        elif line.startswith("data:"):
            data_lines.append(line[len("data:"):].strip())
    if not data_lines:
        return event, {}
    try:
        return event, json.loads("\n".join(data_lines))
    except json.JSONDecodeError:
        return event, {}


async def run_agent_mode(cases: list[dict]) -> int:
    """--agent 模式：真跑 agent.run_agent()，统计端到端表现。返回进程退出码。"""
    import agent

    total_tool_calls = 0
    ok_tool_calls = 0
    answer_checked = 0
    answer_hit = 0
    failures: list[str] = []

    for case in cases:
        case_id = case.get("id")
        query = case.get("query", "")
        need = [str(x) for x in (case.get("answer_must_contain") or [])]
        session_id = f"eval-{case_id}-{uuid.uuid4().hex[:8]}"

        answer_parts: list[str] = []
        errors: list[str] = []
        try:
            async for raw in agent.run_agent(session_id, query):
                event, data = parse_sse(raw)
                if event == "tool_call":
                    total_tool_calls += 1
                elif event == "tool_result":
                    if (data.get("result") or {}).get("ok"):
                        ok_tool_calls += 1
                elif event == "answer":
                    answer_parts.append(str(data.get("delta", "")))
                elif event == "error":
                    errors.append(str(data.get("message", "")))
        finally:
            agent.clear_session(session_id)

        answer = "".join(answer_parts)
        missing = [item for item in need if item not in answer]
        if need:
            answer_checked += 1
            if not missing:
                answer_hit += 1
        if errors or missing:
            detail = []
            if errors:
                detail.append("错误: " + " | ".join(errors))
            if missing:
                detail.append("答案缺少: " + ", ".join(missing))
            failures.append(f"[#{case_id}] {query} → " + "；".join(detail))

    total = len(cases)
    print("=" * 66)
    print("eval --agent（端到端：真实调用 LLM + 工具）")
    print("=" * 66)
    print(f"用例数: {total}")
    print(f"工具调用成功率: {ok_tool_calls}/{total_tool_calls} ({_pct(ok_tool_calls, total_tool_calls)})")
    print(f"平均工具轮次: {(total_tool_calls / total):.2f}" if total else "平均工具轮次: -")
    print(f"答案数值命中率: {answer_hit}/{answer_checked} ({_pct(answer_hit, answer_checked)})"
          f"  （分母已排除 answer_must_contain 为空的用例）")
    if failures:
        print(f"\n失败用例清单（{len(failures)} 条）:")
        for msg in failures:
            print(f"  - {msg}")
    else:
        print("\n失败用例清单: 无")
    return 0 if not failures else 1


def main() -> int:
    """解析命令行参数并执行对应评测模式。"""
    try:  # Windows 控制台默认 GBK，避免中文输出报 UnicodeEncodeError
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    parser = argparse.ArgumentParser(description="AI策略查询助手离线评测脚本")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--tools", action="store_true", help="只测工具层，不调用大模型")
    mode.add_argument("--agent", action="store_true", help="端到端跑 agent，需要 .env 中的 LLM 配置")
    parser.add_argument("--qa", default=DEFAULT_QA_PATH, help="用例文件路径，默认 backend/eval/qa.jsonl")
    args = parser.parse_args()

    cases = load_cases(args.qa)
    if not cases:
        print(f"用例文件为空: {args.qa}")
        return 1

    if args.tools:
        return run_tool_mode(cases)
    return asyncio.run(run_agent_mode(cases))


if __name__ == "__main__":
    raise SystemExit(main())
