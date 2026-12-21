from __future__ import annotations

import os
import re
import glob
from typing import Any

import pandas as pd

from schema import TOOLS_SCHEMA  # noqa: F401


_DF = None

_CN_DIGITS = {
    "零": 0, "一": 1, "二": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}

RETURN_TYPES = {
    "total": "总收益",
    "im_long": "IM-日内多",
    "im_short": "IM-日内空",
}

RETURN_TYPE_COLUMNS = {
    "total": ("total_return", "total_trades", "total_valid", "total_invalid_reason"),
    "im_long": ("im_long_return", "im_long_trades", "im_long_valid", "im_long_invalid_reason"),
    "im_short": ("im_short_return", "im_short_trades", "im_short_valid", "im_short_invalid_reason"),
}


def _cn_to_int(s: str) -> int:
    if not s:
        raise ValueError("空字符串")
    if s.isdigit():
        return int(s)
    if len(s) == 1 and s in _CN_DIGITS:
        return _CN_DIGITS[s]
    if s.startswith("十"):
        rest = s[1:]
        return 10 + (_CN_DIGITS[rest] if rest else 0)
    if s.endswith("十"):
        return _CN_DIGITS[s[0]] * 10
    if "十" in s:
        parts = s.split("十")
        return _CN_DIGITS[parts[0]] * 10 + (_CN_DIGITS[parts[1]] if parts[1] else 0)
    raise ValueError(f"无法解析中文数字: {s}")


def _extract_period_from_filename(fname: str) -> int:
    m = re.search(r"第(\d+)期", fname)
    if m:
        return int(m.group(1))
    m = re.search(r"第([零一二三四五六七八九十]+)期", fname)
    if m:
        return _cn_to_int(m.group(1))
    raise ValueError(f"文件名无法提取期数: {fname}")


def parse_return_cell(cell: Any) -> tuple:
    if cell is None or (isinstance(cell, float) and pd.isna(cell)) or str(cell).strip() == "":
        return (None, None, False, "数据缺失")
    s = str(cell).strip()
    m = re.match(r"^(-?\d+\.?\d*)%\((\d+)\)(\s*无效\s*【(.+?)】)?$", s)
    if m:
        value = float(m.group(1)) / 100
        trades = int(m.group(2))
        is_valid = m.group(3) is None
        reason = m.group(4) if not is_valid else None
        return (value, trades, is_valid, reason)
    m = re.match(r"^(-?\d+\.?\d*)%(\s*无效\s*【(.+?)】)?$", s)
    if m:
        value = float(m.group(1)) / 100
        is_valid = m.group(2) is None
        reason = m.group(3) if not is_valid else None
        return (value, None, is_valid, reason)
    return (None, None, False, f"格式异常: {s}")


def _fmt_pct(value: Any) -> str | None:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    text = f"{num * 100:.2f}%"
    if text == "-0.00%":
        text = "0.00%"
    return text


def _load_data() -> pd.DataFrame:
    data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
    csv_files = glob.glob(os.path.join(data_dir, "第*期AI策略比赛.csv"))
    if not csv_files:
        raise FileNotFoundError(f"未在 {data_dir} 找到任何 第N期AI策略比赛.csv 文件")

    all_rows = []
    for csv_path in sorted(csv_files):
        fname = os.path.basename(csv_path)
        try:
            period = _extract_period_from_filename(fname)
        except ValueError as e:
            print(f"[警告] {e}")
            continue
        try:
            df_raw = pd.read_csv(csv_path, dtype=str, encoding="utf-8")
        except UnicodeDecodeError:
            # 兼容非UTF-8编码的CSV（如GBK/GB18030）
            try:
                df_raw = pd.read_csv(csv_path, dtype=str, encoding="gb18030")
            except Exception as e:
                print(f"[警告] 读取失败 {fname}: {e}")
                continue
        except Exception as e:
            print(f"[警告] 读取失败 {fname}: {e}")
            continue

        # 统一列名：兼容 "IM-日内多" / "IM日内多" 等写法
        rename = {}
        for c in list(df_raw.columns):
            cs = str(c).strip().replace(" ", "").replace("　", "")
            if cs in ("排名",):
                rename[c] = "排名"
            elif cs in ("姓名", "选手"):
                rename[c] = "姓名"
            elif cs in ("总收益",):
                rename[c] = "总收益"
            elif cs in ("IM-日内多", "IM日内多", "IM-日内多收益", "IM日内多收益"):
                rename[c] = "IM-日内多"
            elif cs in ("IM-日内空", "IM日内空", "IM-日内空收益", "IM日内空收益"):
                rename[c] = "IM-日内空"
        if rename:
            df_raw = df_raw.rename(columns=rename)

        required_cols = ["排名", "姓名", "总收益", "IM-日内多", "IM-日内空"]
        if not all(c in df_raw.columns for c in required_cols):
            print(f"[警告] 列名不匹配，跳过 {fname}，期望: {required_cols}，实际: {list(df_raw.columns)}")
            continue

        for _, row in df_raw.iterrows():
            try:
                # int("01")==1，int("10")==10，兼容前导零
                rank = int(str(row["排名"]).strip())
            except Exception:
                continue

            name = row.get("姓名", "")
            name_str = str(name).strip() if not (pd.isna(name) or str(name).strip() == "") else ""
            if name_str and not re.match(r"^[一二三四五六七八九十百零〇\d]+$", name_str):
                # 真实姓名作为主键，支持按姓名查询
                player = name_str
            else:
                # 姓名为空或中文序号/编号，用第N名作为主键，便于跨期与口语查询
                player = f"第{rank}名"

            total_val, total_tr, total_valid, total_reason = parse_return_cell(row["总收益"])
            im_long_val, im_long_tr, im_long_valid, im_long_reason = parse_return_cell(row["IM-日内多"])
            im_short_val, im_short_tr, im_short_valid, im_short_reason = parse_return_cell(row["IM-日内空"])

            display_name = str(name).strip() if not (pd.isna(name) or str(name).strip() == "") else player
            all_rows.append({
                "period": period,
                "rank": rank,
                "player": player,
                "name": display_name,
                "total_return": total_val,
                "total_trades": total_tr,
                "total_valid": total_valid,
                "total_invalid_reason": total_reason,
                "im_long_return": im_long_val,
                "im_long_trades": im_long_tr,
                "im_long_valid": im_long_valid,
                "im_long_invalid_reason": im_long_reason,
                "im_short_return": im_short_val,
                "im_short_trades": im_short_tr,
                "im_short_valid": im_short_valid,
                "im_short_invalid_reason": im_short_reason,
            })

    if not all_rows:
        raise ValueError("未能从任何CSV加载有效数据")

    df = pd.DataFrame(all_rows)
    print(f"[数据加载] 共加载 {len(df)} 行，期数: {sorted(df['period'].unique().tolist())}")
    return df


def refresh_data() -> int:
    global _DF
    _DF = _load_data()
    return len(_DF)


def get_df() -> pd.DataFrame:
    global _DF
    if _DF is None:
        _DF = _load_data()
    return _DF


def _match_player(player: str, df: pd.DataFrame, period: int | None = None) -> str:
    player = str(player).strip()
    if player in df["player"].values:
        return player
    m = re.match(r"^(\d+)号?$", player)
    if m:
        n = int(m.group(1))
        candidate = f"第{n}名"
        if candidate in df["player"].values:
            return candidate
        # 按排名反查：优先在指定期数内匹配
        rows = df[df["rank"] == n]
        if period is not None:
            period_rows = rows[rows["period"] == int(period)]
            if not period_rows.empty:
                return str(period_rows.iloc[0]["player"])
        if not rows.empty:
            return str(rows.iloc[0]["player"])
    m = re.match(r"^第(\d+)名$", player)
    if m:
        n = int(m.group(1))
        candidate = f"第{n}名"
        if candidate in df["player"].values:
            return candidate
        # 按排名反查：优先在指定期数内匹配
        rows = df[df["rank"] == n]
        if period is not None:
            period_rows = rows[rows["period"] == int(period)]
            if not period_rows.empty:
                return str(period_rows.iloc[0]["player"])
        if not rows.empty:
            return str(rows.iloc[0]["player"])
    raise ValueError(f"未找到选手: {player}。可用示例: 第1名、第15名 或 1号")


def _get_return_fields(return_type: str) -> tuple:
    if return_type not in RETURN_TYPE_COLUMNS:
        raise ValueError(f"无效return_type: {return_type}，可选: {list(RETURN_TYPE_COLUMNS.keys())}")
    return RETURN_TYPE_COLUMNS[return_type]


def _clean(v):
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(v, "item"):
        try:
            return v.item()
        except Exception:
            pass
    return v


def _is_total_effectively_valid(row) -> bool:
    return bool(row["total_valid"]) and bool(row["im_long_valid"]) and bool(row["im_short_valid"])


def _get_total_invalid_reasons(row) -> str | None:
    reasons = []
    if not bool(row["total_valid"]):
        r = _clean(row["total_invalid_reason"])
        if r:
            reasons.append(f"总收益:{r}")
    if not bool(row["im_long_valid"]):
        r = _clean(row["im_long_invalid_reason"])
        if r:
            reasons.append(f"IM-日内多:{r}")
    if not bool(row["im_short_valid"]):
        r = _clean(row["im_short_invalid_reason"])
        if r:
            reasons.append(f"IM-日内空:{r}")
    return "；".join(reasons) if reasons else None


def _get_effective_valid_filter(df, return_type: str):
    if return_type == "total":
        mask = df["total_valid"] & df["im_long_valid"] & df["im_short_valid"]
        return df[mask]
    _, _, valid_col, _ = _get_return_fields(return_type)
    return df[df[valid_col] == True]


def _resolve_validity(row, return_type: str) -> tuple[bool, Any, Any, Any]:
    val_col, tr_col, valid_col, reason_col = _get_return_fields(return_type)
    trades = _clean(row[tr_col])
    if return_type == "total":
        is_valid = _is_total_effectively_valid(row)
        invalid_reason = None if is_valid else _get_total_invalid_reasons(row)
        value = _clean(row[val_col])
    else:
        is_valid = bool(row[valid_col])
        invalid_reason = _clean(row[reason_col]) if not is_valid else None
        value = _clean(row[val_col])
    return is_valid, value, trades, invalid_reason


def get_player_return(period: int, player: str, return_type: str = "total") -> dict:
    df = get_df()
    player = _match_player(player, df, period=period)
    row = df[(df["period"] == int(period)) & (df["player"] == player)]
    if row.empty:
        raise ValueError(f"未找到 {player} 第{period}期数据")
    r = row.iloc[0]
    is_valid, value, trades, invalid_reason = _resolve_validity(r, return_type)
    return {
        "period": int(period),
        "player": player,
        "name": str(r["name"]),
        "rank": int(r["rank"]),
        "return_type": return_type,
        "value": value,
        "value_display": _fmt_pct(value),
        "trades": trades,
        "is_valid": is_valid,
        "invalid_reason": invalid_reason,
    }


def get_player_history(player: str, return_type: str = "total") -> dict:
    df = get_df()
    player = _match_player(player, df)
    rows = df[df["player"] == player].sort_values("period")
    result = []
    for _, r in rows.iterrows():
        is_valid, value, trades, invalid_reason = _resolve_validity(r, return_type)
        result.append({
            "period": int(r["period"]),
            "name": str(r["name"]),
            "rank": int(r["rank"]),
            "value": value,
            "value_display": _fmt_pct(value),
            "trades": trades,
            "is_valid": is_valid,
            "invalid_reason": invalid_reason,
        })
    return {"player": player, "name": str(rows.iloc[0]["name"]), "return_type": return_type, "count": len(result), "items": result}


def get_period_ranking(period: int, return_type: str = "total", top_n: int = 10) -> dict:
    df = get_df()
    val_col, tr_col, _, _ = _get_return_fields(return_type)
    period_rows = df[df["period"] == int(period)]
    valid_rows = _get_effective_valid_filter(period_rows, return_type)
    valid_rows = valid_rows.sort_values(val_col, ascending=False).head(int(top_n))
    items = []
    for rank_idx, (_, r) in enumerate(valid_rows.iterrows(), 1):
        value = _clean(r[val_col])
        items.append({
            "rank": rank_idx,
            "player": r["player"],
            "name": str(r["name"]),
            "value": value,
            "value_display": _fmt_pct(value),
            "trades": _clean(r[tr_col]),
        })
    return {"period": int(period), "return_type": return_type, "top_n": int(top_n), "count": len(items), "items": items}


def get_player_best(player: str, return_type: str = "total") -> dict:
    df = get_df()
    val_col, tr_col, _, _ = _get_return_fields(return_type)
    player = _match_player(player, df)
    valid_rows = _get_effective_valid_filter(df[df["player"] == player], return_type)
    if valid_rows.empty:
        raise ValueError(f"{player} 无有效{RETURN_TYPES[return_type]}数据")
    best = valid_rows.loc[valid_rows[val_col].idxmax()]
    value = _clean(best[val_col])
    return {
        "period": int(best["period"]),
        "player": player,
        "name": str(best["name"]),
        "rank": int(best["rank"]),
        "value": value,
        "value_display": _fmt_pct(value),
        "trades": _clean(best[tr_col]),
        "return_type": return_type,
    }


def get_player_worst(player: str, return_type: str = "total") -> dict:
    df = get_df()
    val_col, tr_col, _, _ = _get_return_fields(return_type)
    player = _match_player(player, df)
    valid_rows = _get_effective_valid_filter(df[df["player"] == player], return_type)
    if valid_rows.empty:
        raise ValueError(f"{player} 无有效{RETURN_TYPES[return_type]}数据")
    worst = valid_rows.loc[valid_rows[val_col].idxmin()]
    value = _clean(worst[val_col])
    return {
        "period": int(worst["period"]),
        "player": player,
        "name": str(worst["name"]),
        "rank": int(worst["rank"]),
        "value": value,
        "value_display": _fmt_pct(value),
        "trades": _clean(worst[tr_col]),
        "return_type": return_type,
    }


def get_period_top(period: int, return_type: str = "total") -> dict:
    df = get_df()
    val_col, tr_col, _, _ = _get_return_fields(return_type)
    valid_rows = _get_effective_valid_filter(df[df["period"] == int(period)], return_type)
    if valid_rows.empty:
        raise ValueError(f"第{period}期无有效{RETURN_TYPES[return_type]}数据")
    top = valid_rows.loc[valid_rows[val_col].idxmax()]
    value = _clean(top[val_col])
    return {
        "player": top["player"],
        "name": str(top["name"]),
        "rank": int(top["rank"]),
        "value": value,
        "value_display": _fmt_pct(value),
        "trades": _clean(top[tr_col]),
        "period": int(period),
        "return_type": return_type,
    }


def get_period_bottom(period: int, return_type: str = "total") -> dict:
    df = get_df()
    val_col, tr_col, _, _ = _get_return_fields(return_type)
    valid_rows = _get_effective_valid_filter(df[df["period"] == int(period)], return_type)
    if valid_rows.empty:
        raise ValueError(f"第{period}期无有效{RETURN_TYPES[return_type]}数据")
    bottom = valid_rows.loc[valid_rows[val_col].idxmin()]
    value = _clean(bottom[val_col])
    return {
        "player": bottom["player"],
        "name": str(bottom["name"]),
        "rank": int(bottom["rank"]),
        "value": value,
        "value_display": _fmt_pct(value),
        "trades": _clean(bottom[tr_col]),
        "period": int(period),
        "return_type": return_type,
    }


def get_global_ranking(return_type: str = "total", top_n: int = 10) -> dict:
    df = get_df()
    val_col, _, _, _ = _get_return_fields(return_type)
    valid_df = _get_effective_valid_filter(df, return_type)
    if valid_df.empty:
        return {"return_type": return_type, "top_n": int(top_n), "count": 0, "items": []}
    grouped = valid_df.groupby("player").agg(
        total_value=(val_col, "sum"),
        avg_value=(val_col, "mean"),
        valid_count=(val_col, "count"),
    ).reset_index()
    best_periods = {}
    player_names = {}
    for player in grouped["player"]:
        player_rows = valid_df[valid_df["player"] == player]
        if not player_rows.empty:
            best_row = player_rows.loc[player_rows[val_col].idxmax()]
            best_periods[player] = int(best_row["period"])
            player_names[player] = str(best_row["name"])
    grouped["best_period"] = grouped["player"].map(best_periods)
    grouped = grouped.sort_values("total_value", ascending=False).head(int(top_n))
    items = []
    for rank_idx, (_, r) in enumerate(grouped.iterrows(), 1):
        total_value = _clean(r["total_value"])
        avg_value = _clean(r["avg_value"])
        items.append({
            "rank": rank_idx,
            "player": r["player"],
            "name": player_names.get(r["player"], r["player"]),
            "total_value": total_value,
            "total_value_display": _fmt_pct(total_value),
            "avg_value": avg_value,
            "avg_value_display": _fmt_pct(avg_value),
            "valid_count": _clean(r["valid_count"]),
            "best_period": _clean(r["best_period"]),
        })
    return {"return_type": return_type, "top_n": int(top_n), "count": len(items), "items": items}


def compare_players(period: int, player_a: str, player_b: str, return_type: str = "total") -> dict:
    a = get_player_return(period, player_a, return_type)
    b = get_player_return(period, player_b, return_type)
    if not a["is_valid"] and not b["is_valid"]:
        winner, diff = "incomparable", None
        conclusion = f"{a['name']}与{b['name']}第{period}期{RETURN_TYPES[return_type]}均无效，无法比较"
    elif not a["is_valid"]:
        winner, diff = b["player"], None
        conclusion = f"{a['name']}无效，{b['name']}有效，因此{b['name']}更高"
    elif not b["is_valid"]:
        winner, diff = a["player"], None
        conclusion = f"{b['name']}无效，{a['name']}有效，因此{a['name']}更高"
    else:
        diff = round(float(a["value"]) - float(b["value"]), 6)
        if abs(diff) < 1e-12:
            winner = "tie"
            conclusion = f"{a['name']}与{b['name']}第{period}期{RETURN_TYPES[return_type]}相同（{a['value_display']}）"
        elif diff > 0:
            winner = a["player"]
            conclusion = f"{a['name']}（{a['value_display']}）高于{b['name']}（{b['value_display']}），差值{_fmt_pct(diff)}"
        else:
            winner = b["player"]
            conclusion = f"{b['name']}（{b['value_display']}）高于{a['name']}（{a['value_display']}），差值{_fmt_pct(abs(diff))}"
    return {
        "period": int(period),
        "return_type": return_type,
        "player_a": a,
        "player_b": b,
        "diff": diff,
        "diff_display": _fmt_pct(diff) if diff is not None else None,
        "winner": winner,
        "conclusion": conclusion,
    }


def get_invalid_strategies(period: int, return_type: str = "all") -> dict:
    df = get_df()
    period_rows = df[df["period"] == int(period)]
    items = []
    types = ["total", "im_long", "im_short"] if return_type == "all" else [return_type]
    for _, r in period_rows.iterrows():
        for rt in types:
            is_valid, value, trades, invalid_reason = _resolve_validity(r, rt)
            if not is_valid:
                items.append({
                    "player": r["player"],
                    "name": str(r["name"]),
                    "rank": int(r["rank"]),
                    "return_type": rt,
                    "invalid_reason": invalid_reason,
                    "trades": trades,
                })
    return {"period": int(period), "return_type": return_type, "count": len(items), "items": items}


def get_player_invalid(player: str) -> dict:
    df = get_df()
    player = _match_player(player, df)
    rows = df[df["player"] == player].sort_values("period")
    items = []
    for _, r in rows.iterrows():
        for rt in ("total", "im_long", "im_short"):
            is_valid, _, trades, invalid_reason = _resolve_validity(r, rt)
            if not is_valid:
                items.append({
                    "period": int(r["period"]),
                    "name": str(r["name"]),
                    "rank": int(r["rank"]),
                    "return_type": rt,
                    "invalid_reason": invalid_reason,
                    "trades": trades,
                })
    return {"player": player, "name": str(rows.iloc[0]["name"]), "count": len(items), "items": items}


def get_invalid_stats(return_type: str = "all") -> dict:
    df = get_df()
    items = []
    types = ["total", "im_long", "im_short"] if return_type == "all" else [return_type]
    for period in sorted(df["period"].unique()):
        period_rows = df[df["period"] == period]
        invalid_count = 0
        total_slots = 0
        reason_counter = {}
        for _, r in period_rows.iterrows():
            for rt in types:
                total_slots += 1
                is_valid, _, _, invalid_reason = _resolve_validity(r, rt)
                if not is_valid:
                    invalid_count += 1
                    key = invalid_reason or "未知原因"
                    reason_counter[key] = reason_counter.get(key, 0) + 1
        top_reasons = sorted(reason_counter.items(), key=lambda x: x[1], reverse=True)[:3]
        items.append({
            "period": int(period),
            "invalid_count": invalid_count,
            "total_count": total_slots,
            "invalid_rate": round(invalid_count / total_slots, 4) if total_slots else 0,
            "invalid_rate_display": f"{(invalid_count / total_slots * 100) if total_slots else 0:.2f}%",
            "top_reasons": [{"reason": k, "count": v} for k, v in top_reasons],
        })
    items.sort(key=lambda x: x["invalid_count"], reverse=True)
    return {"return_type": return_type, "count": len(items), "items": items}


def get_period_list() -> dict:
    df = get_df()
    items = []
    for period in sorted(df["period"].unique()):
        rows = df[df["period"] == period]
        valid_count = int(sum(_is_total_effectively_valid(r) for _, r in rows.iterrows()))
        items.append({
            "period": int(period),
            "player_count": int(len(rows)),
            "valid_count": valid_count,
            "invalid_count": int(len(rows) - valid_count),
        })
    return {"count": len(items), "items": items}


def get_period_rank_range(
    period: int,
    start_rank: int | None = None,
    end_rank: int | None = None,
    last_n: int | None = None,
    return_type: str = "total",
) -> dict:
    """查询某期指定 rank 区间或末尾N名的选手（仅有效策略，按收益降序重新编号 rank）。

    - 提供 start_rank + end_rank：返回 rank ∈ [start_rank, end_rank] 的有效选手（闭区间）。
    - 提供 last_n：返回有效榜单末尾 last_n 位（即收益最低的 last_n 位有效选手）。
    - 二者均未提供则报错。
    - rank 含义：有效策略中的新排名（1=有效策略中收益最高，与 get_period_ranking 一致）。
    - 与 get_period_ranking 的区别：本工具支持区间/末尾查询；get_period_ranking 默认返回 Top10。
    """
    df = get_df()
    val_col, tr_col, _, _ = _get_return_fields(return_type)
    period_rows = df[df["period"] == int(period)]
    if period_rows.empty:
        raise ValueError(f"未找到第{period}期数据")
    # 仅保留有效策略，按收益降序重新编号 rank
    valid_rows = _get_effective_valid_filter(period_rows, return_type)
    valid_rows = valid_rows.sort_values(val_col, ascending=False).reset_index(drop=True)
    total_count = len(valid_rows)  # 有效策略总数

    # 重新分配 rank（1=有效策略中收益最高）
    valid_rows["rank"] = valid_rows.index + 1

    if last_n is not None:
        if int(last_n) <= 0:
            raise ValueError(f"last_n 必须为正整数，收到 {last_n}")
        selected = valid_rows.tail(int(last_n)).sort_values("rank", ascending=False)
        mode = f"last_{last_n}"
    elif start_rank is not None and end_rank is not None:
        if int(start_rank) <= 0 or int(end_rank) <= 0:
            raise ValueError("start_rank/end_rank 必须为正整数")
        if int(start_rank) > int(end_rank):
            start_rank, end_rank = end_rank, start_rank
        selected = valid_rows[
            (valid_rows["rank"] >= int(start_rank))
            & (valid_rows["rank"] <= int(end_rank))
        ]
        mode = f"range_{start_rank}_{end_rank}"
    else:
        raise ValueError("必须提供 start_rank+end_rank 或 last_n 之一")

    items = []
    for _, r in selected.iterrows():
        value = _clean(r[val_col])
        trades = _clean(r[tr_col])
        items.append({
            "rank": int(r["rank"]),
            "player": r["player"],
            "name": str(r["name"]),
            "value": value,
            "value_display": _fmt_pct(value),
            "trades": trades,
            "is_valid": True,
            "invalid_reason": None,
        })
    return {
        "period": int(period),
        "return_type": return_type,
        "mode": mode,
        "total_count": total_count,
        "count": len(items),
        "items": items,
    }


def get_player_rank_summary(player: str) -> dict:
    """返回某选手的排名摘要：参赛期数、最佳/最差排名、夺冠次数、各期 rank 列表。

    用于根治"最佳排名"与"最高收益"混淆问题。本工具直接返回 rank 最小值（最佳）
    与最大值（最差），无需 LLM 自行计算。
    rank 含义：每期有效榜单排名（1=该期有效策略中收益最高），无效选手不计入。
    若该选手某期策略无效，该期 rank 仍保留 CSV 原始排名但 is_valid=false，
    最佳/最差排名统计仅在 is_valid=true 的期数中计算。
    """
    df = get_df()
    player = _match_player(player, df)
    rows = df[df["player"] == player].sort_values("period")
    if rows.empty:
        raise ValueError(f"未找到 {player} 的参赛记录")

    items = []
    valid_rank_list = []  # 仅统计有效期的 rank
    for _, r in rows.iterrows():
        period = int(r["period"])
        is_valid, value, trades, invalid_reason = _resolve_validity(r, "total")
        # 计算该期有效榜排名（仅在策略有效时）
        if is_valid:
            period_rows = df[df["period"] == period]
            valid_rows = _get_effective_valid_filter(period_rows, "total")
            valid_rows = valid_rows.sort_values("total_return", ascending=False).reset_index(drop=True)
            # 找到该选手在有效榜中的位置（rank 从1开始）
            match_idx = valid_rows.index[valid_rows["player"] == player].tolist()
            effective_rank = int(match_idx[0]) + 1 if match_idx else int(r["rank"])
            valid_rank_list.append(effective_rank)
            rank = effective_rank
        else:
            # 无效期不参与排名统计，rank 字段保留 CSV 原始值仅供参考
            rank = int(r["rank"])

        items.append({
            "period": period,
            "rank": rank,
            "value": value,
            "value_display": _fmt_pct(value),
            "is_valid": is_valid,
            "invalid_reason": invalid_reason,
        })

    best_rank = min(valid_rank_list) if valid_rank_list else None
    worst_rank = max(valid_rank_list) if valid_rank_list else None
    champion_count = sum(1 for rk in valid_rank_list if rk == 1)
    best_rank_periods = [
        item["period"] for item in items
        if item["is_valid"] and item["rank"] == best_rank
    ]

    return {
        "player": player,
        "name": str(rows.iloc[0]["name"]),
        "total_periods": len(items),
        "valid_periods": len(valid_rank_list),
        "best_rank": best_rank,
        "worst_rank": worst_rank,
        "champion_count": champion_count,
        "best_rank_periods": best_rank_periods,
        "items": items,
    }


def get_player_by_value(
    period: int,
    value: float,
    return_type: str = "total",
    tolerance: float = 0.0,
) -> dict:
    """查询某期某类收益等于指定数值的选手（包含有效和无效）。

    用于回答"收益是X%的选手是谁"等按数值查找的问题。
    value 传小数：0%传0.0，14.85%传0.1485，-6.96%传-0.0696。
    tolerance 为匹配容差，默认0（精确匹配）。如需模糊匹配可传0.005（0.5个百分点容差）。
    """
    df = get_df()
    period_rows = df[df["period"] == int(period)]
    if period_rows.empty:
        raise ValueError(f"未找到第{period}期数据")

    target = float(value)
    tol = abs(float(tolerance))
    items = []
    for _, r in period_rows.iterrows():
        is_valid, val, trades, invalid_reason = _resolve_validity(r, return_type)
        if val is None:
            continue
        try:
            val_float = float(val)
        except (TypeError, ValueError):
            continue
        if abs(val_float - target) <= tol:
            items.append({
                "player": r["player"],
                "name": str(r["name"]),
                "rank": int(r["rank"]),
                "value": val,
                "value_display": _fmt_pct(val),
                "trades": trades,
                "is_valid": is_valid,
                "invalid_reason": invalid_reason,
                "return_type": return_type,
            })
    return {
        "period": int(period),
        "value": target,
        "value_display": _fmt_pct(target),
        "return_type": return_type,
        "tolerance": tol,
        "count": len(items),
        "items": items,
    }


TOOL_REGISTRY = {
    "get_player_return": get_player_return,
    "get_player_history": get_player_history,
    "get_period_ranking": get_period_ranking,
    "get_player_best": get_player_best,
    "get_player_worst": get_player_worst,
    "get_period_top": get_period_top,
    "get_period_bottom": get_period_bottom,
    "get_global_ranking": get_global_ranking,
    "compare_players": compare_players,
    "get_invalid_strategies": get_invalid_strategies,
    "get_player_invalid": get_player_invalid,
    "get_invalid_stats": get_invalid_stats,
    "get_period_list": get_period_list,
    "get_period_rank_range": get_period_rank_range,
    "get_player_rank_summary": get_player_rank_summary,
    "get_player_by_value": get_player_by_value,
}


def dispatch_tool(name: str, args: dict) -> dict:
    if name not in TOOL_REGISTRY:
        return {"ok": False, "error": f"未知工具: {name}，可用: {list(TOOL_REGISTRY.keys())}"}
    try:
        result = TOOL_REGISTRY[name](**args)
        return {"ok": True, "data": result}
    except Exception as e:
        return {"ok": False, "error": str(e)}
