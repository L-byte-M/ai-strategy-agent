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


def _ratio(part: int, total: int) -> float:
    """返回 0~1 的比率，total 为 0 时返回 0，用于多轮汇总。"""
    return part / total if total > 0 else 0.0


def run_tool_mode(cases: list[dict]) -> int:
    """--tools 模式：直接调用工具层，不经过大模型。返回进程退出码。"""
    import tools

    tools.refresh_data()  # 预热：数据加载不计入单条用例耗时

    tool_ok_count = 0
    assert_total = 0
    assert_ok_count = 0
    failures: list[str] = []
    total_units = sum(len(iter_turns(c)) for c in cases)

    for case in cases:
        case_id = case.get("id")
        for idx, turn in enumerate(iter_turns(case), 1):
            label = f"#{case_id}" if len(iter_turns(case)) == 1 else f"#{case_id}-{idx}"
            tool_name = turn.get("tool", "")
            args = turn.get("args", {}) or {}
            expect = turn.get("expect", {}) or {}
            assert_total += len(expect)

            result = tools.dispatch_tool(tool_name, args)
            if not result.get("ok"):
                failures.append(f"[{label}] {turn.get('query', '')} → 工具 {tool_name} 调用失败: {result.get('error')}")
                continue
            tool_ok_count += 1

            problems = check_expect(result.get("data"), expect)
            assert_ok_count += len(expect) - len(problems)
            if problems:
                failures.append(f"[{label}] {turn.get('query', '')} → " + "；".join(problems))

    total = total_units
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


def _missing_items(need: list, answer: str) -> list[str]:
    """检查答案是否命中所有断言。

    `need` 的元素可以是字符串（必须出现），也可以是列表（任一出现即算命中），
    用于接受同义表达，例如 ["第2期", "第二期"]、"不在/未进入"。
    比较前会去掉空白并统一全角字符，避免 "第 2 期"、全角数字导致的误判。
    """
    def norm(s: str) -> str:
        s = str(s)
        out = []
        for ch in s:
            if '\uff01' <= ch <= '\uff5e':      # 全角 ASCII → 半角
                ch = chr(ord(ch) - 0xFEE0)
            elif ch == '\u3000':
                ch = ' '
            out.append(ch)
        return "".join(out).replace(" ", "").replace("\n", "").replace("\t", "")

    ans = norm(answer)
    missing: list[str] = []
    for item in need:
        alts = item if isinstance(item, (list, tuple)) else [item]
        if not any(norm(a) in ans for a in alts):
            missing.append(" / ".join(str(a) for a in alts))
    return missing


def iter_turns(case: dict) -> list[dict]:
    """把单轮用例与多轮用例统一成"轮"的列表。

    - 单轮：直接返回 [case]（字段 query/tool/args/expect/answer_must_contain）
    - 多轮：返回 case["turns"]，每轮结构同单轮；同一 case 的所有轮共用一个会话
    """
    turns = case.get("turns")
    return turns if turns else [case]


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


async def _run_agent_once(cases: list[dict]) -> dict:
    """跑一轮 --agent 评测，返回统计字典（不打印）。"""
    import agent

    total_tool_calls = 0
    ok_tool_calls = 0
    answer_checked = 0
    answer_hit = 0
    failures: list[str] = []

    for case in cases:
        case_id = case.get("id")
        turns = iter_turns(case)
        # 同一 case 的所有轮共用一个 session，才能验证多轮上下文是否生效
        session_id = f"eval-{case_id}-{uuid.uuid4().hex[:8]}"
        try:
            for idx, turn in enumerate(turns, 1):
                label = f"#{case_id}" if len(turns) == 1 else f"#{case_id}-{idx}"
                query = turn.get("query", "")
                need = turn.get("answer_must_contain") or []

                answer_parts: list[str] = []
                errors: list[str] = []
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

                answer = "".join(answer_parts)
                missing = _missing_items(need, answer)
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
                    failures.append(f"[{label}] {query} → " + "；".join(detail))
        finally:
            agent.clear_session(session_id)

    total = len(cases)
    return {
        "total": total,
        "units": sum(len(iter_turns(c)) for c in cases),
        "tool_calls": total_tool_calls,
        "ok_tool_calls": ok_tool_calls,
        "answer_checked": answer_checked,
        "answer_hit": answer_hit,
        "failures": failures,
    }


def _print_agent_stats(st: dict) -> None:
    """打印单轮统计。"""
    total = st["total"]
    print("=" * 66)
    print("eval --agent（端到端：真实调用 LLM + 工具）")
    print("=" * 66)
    print(f"用例数: {total}（轮数 {st.get('units', total)}）")
    print(f"工具调用成功率: {st['ok_tool_calls']}/{st['tool_calls']} "
          f"({_pct(st['ok_tool_calls'], st['tool_calls'])})")
    print(f"平均工具轮次: {(st['tool_calls'] / st['units']):.2f}" if st.get("units") else "平均工具轮次: -")
    print(f"答案数值命中率: {st['answer_hit']}/{st['answer_checked']} "
          f"({_pct(st['answer_hit'], st['answer_checked'])})"
          f"  （分母已排除 answer_must_contain 为空的用例）")
    failures = st["failures"]
    if failures:
        print(f"\n失败用例清单（{len(failures)} 条）:")
        for msg in failures:
            print(f"  - {msg}")
    else:
        print("\n失败用例清单: 无")


async def run_agent_mode(cases: list[dict], repeat: int = 1) -> int:
    """--agent 模式：跑 repeat 轮并汇总（模型输出有随机性，单轮数字不稳定）。"""
    rounds: list[dict] = []
    for i in range(repeat):
        if repeat > 1:
            print(f"\n---- 第 {i + 1}/{repeat} 轮 ----")
        st = await _run_agent_once(cases)
        rounds.append(st)
        _print_agent_stats(st)

    if repeat > 1:
        n = len(rounds)
        hit_rate = sum(_ratio(r["answer_hit"], r["answer_checked"]) for r in rounds) / n
        tool_rate = sum(_ratio(r["ok_tool_calls"], r["tool_calls"]) for r in rounds) / n
        avg_rounds = sum(r["tool_calls"] / r["units"] if r.get("units") else 0 for r in rounds) / n
        # 同一条用例只要有一轮通过就算通过（pass@N）
        failed_sets = [{f.split("]")[0] for f in r["failures"]} for r in rounds]
        never_passed = set.intersection(*failed_sets) if failed_sets else set()
        print("\n" + "=" * 66)
        print(f"汇总（{repeat} 轮）")
        print("=" * 66)
        print(f"工具调用成功率: {tool_rate * 100:.2f}%（均值）")
        print(f"平均工具轮次: {avg_rounds:.2f}（均值）")
        print(f"答案数值命中率: {hit_rate * 100:.2f}%（均值）")
        print(f"{repeat} 轮全部未通过的用例: {len(never_passed)} 条"
              + (f"（{', '.join(sorted(never_passed))}）" if never_passed else ""))
        return 0 if (hit_rate >= 1.0 and tool_rate >= 1.0) else 1

    return 0 if not rounds[0]["failures"] else 1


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
    parser.add_argument("--repeat", type=int, default=1, help="--agent 模式下重复轮数，多轮取均值（模型输出有随机性）")
    args = parser.parse_args()

    cases = load_cases(args.qa)
    if not cases:
        print(f"用例文件为空: {args.qa}")
        return 1

    if args.tools:
        return run_tool_mode(cases)
    return asyncio.run(run_agent_mode(cases, max(1, args.repeat)))


if __name__ == "__main__":
    raise SystemExit(main())
