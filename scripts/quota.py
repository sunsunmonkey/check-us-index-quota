#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""纳指/标普 场外 QDII 额度查询器 (天天基金 JSONP) + 额度变化追踪

用法:
    python3 quota.py                            # 查询 + 自动与上一次快照做 diff + 存档本次快照
    python3 quota.py 纳斯达克 标普500 纳指       # 自定义关键词
    python3 quota.py --json                     # 机器可读输出 (含 diff 段)
    python3 quota.py --no-snapshot              # 只查询,不存档、不 diff
    python3 quota.py --diff-only                # 只输出 diff
    python3 quota.py --history                  # 列出最近 10 次快照
    python3 quota.py --since 2026-04-20         # 与指定日期后的最早一次快照对比

快照目录: <项目根>/data/snapshots/
"""
import json, re, sys, argparse, urllib.request
from datetime import datetime, timezone
from pathlib import Path

API = ("https://fund.eastmoney.com/Data/Fund_JJJZ_Data.aspx"
       "?t=8&page=1,30000&sort=fcode,asc&js=reData")
HEADERS = {"User-Agent": "Mozilla/5.0",
           "Referer": "https://fund.eastmoney.com/Fund_sgzt_bzdm.html"}
DEFAULT_KEYWORDS = ["纳斯达克", "标普500"]
UNLIMITED = 1e10
SNAPSHOT_DIR = Path(__file__).resolve().parent.parent / "data" / "snapshots"


# -------------------- 数据抓取 (原稳定逻辑,不改) --------------------
def fetch_all():
    req = urllib.request.Request(API, headers=HEADERS)
    text = urllib.request.urlopen(req, timeout=60).read().decode("utf-8", "ignore")
    m = re.search(r"datas\s*:\s*(\[\[.*?\]\])\s*,", text)
    return json.loads(m.group(1))


def collect_hits(keywords):
    rows = fetch_all()
    hits = []
    for r in rows:
        code, name, ftype, status, limit = r[0], r[1], r[2], r[5], r[9]
        if not any(k in name for k in keywords):
            continue
        try: lv = float(limit) if limit else 0.0
        except ValueError: lv = 0.0
        hits.append({"code": code, "name": name, "type": ftype,
                     "status": status, "limit": lv})
    hits.sort(key=lambda x: (-x["limit"], x["code"]))
    return hits, len(rows)


# -------------------- 展示工具 --------------------
def fmt_limit(status, v):
    if "暂停" in status: return "暂停申购"
    if v >= UNLIMITED:   return "不限额"
    if v <= 0:           return "—"
    return f"限购 {int(v):,} 元/日"


def pad_cjk(s, width):
    out, w = [], 0
    for ch in s:
        cw = 2 if ord(ch) > 127 else 1
        if w + cw > width: out.append("…"); w += 1; break
        out.append(ch); w += cw
    return "".join(out) + " " * max(0, width - w)


# -------------------- 快照 I/O --------------------
def ensure_snapshot_dir():
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)


def prune_old_snapshots(max_age_days=7):
    """删除超过 max_age_days 天的旧快照"""
    if not SNAPSHOT_DIR.exists():
        return
    cutoff = datetime.now(timezone.utc).timestamp() - max_age_days * 86400
    for f in SNAPSHOT_DIR.glob("*.json"):
        try:
            t = datetime.strptime(f.stem, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            if t.timestamp() < cutoff:
                f.unlink()
        except ValueError:
            continue


def save_snapshot(hits, keywords):
    ensure_snapshot_dir()
    prune_old_snapshots()
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = SNAPSHOT_DIR / f"{ts}.json"
    payload = {"taken_at": datetime.now(timezone.utc).isoformat(),
               "keywords": keywords, "hits": hits}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def list_snapshots():
    if not SNAPSHOT_DIR.exists(): return []
    return sorted(SNAPSHOT_DIR.glob("*.json"))


def load_snapshot(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def pick_baseline(current_path, since=None):
    files = [f for f in list_snapshots() if f != current_path]
    if not files: return None
    if since:
        try:
            anchor = datetime.strptime(since, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            return files[-1]
        cand = []
        for f in files:
            try:
                t = datetime.strptime(f.stem, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            except ValueError: continue
            if t >= anchor: cand.append((t, f))
        cand.sort()
        return cand[0][1] if cand else files[-1]
    return files[-1]


# -------------------- Diff 计算 --------------------
def _cat(item):
    return "paused" if "暂停" in item["status"] else "open"


def compute_diff(prev_hits, curr_hits):
    prev_map = {h["code"]: h for h in prev_hits}
    curr_map = {h["code"]: h for h in curr_hits}
    diff = {"limit_up": [], "limit_down": [], "to_paused": [],
            "to_open": [], "added": [], "removed": [], "unchanged": []}

    for code, curr in curr_map.items():
        prev = prev_map.get(code)
        if not prev:
            diff["added"].append(curr); continue
        pc, cc = _cat(prev), _cat(curr)
        if pc == "open" and cc == "paused":
            diff["to_paused"].append({**curr, "prev_limit": prev["limit"], "prev_status": prev["status"]})
        elif pc == "paused" and cc == "open":
            diff["to_open"].append({**curr, "prev_limit": prev["limit"], "prev_status": prev["status"]})
        elif prev["limit"] < curr["limit"]:
            diff["limit_up"].append({**curr, "prev_limit": prev["limit"], "prev_status": prev["status"]})
        elif prev["limit"] > curr["limit"]:
            diff["limit_down"].append({**curr, "prev_limit": prev["limit"], "prev_status": prev["status"]})
        else:
            diff["unchanged"].append(curr)

    for code, prev in prev_map.items():
        if code not in curr_map:
            diff["removed"].append(prev)
    return diff


def has_changes(diff):
    return any(diff[k] for k in ("limit_up", "limit_down", "to_paused",
                                  "to_open", "added", "removed"))


def _line(icon, it):
    old = fmt_limit(it.get("prev_status", it["status"]), it.get("prev_limit", 0))
    new = fmt_limit(it["status"], it["limit"])
    return f"  {icon} {it['code']} {it['name']}:  {old}  →  {new}"


def print_diff(diff, baseline_path):
    ts = Path(baseline_path).stem if baseline_path else "(无历史)"
    print(f"\n📊 额度变化 (对比基线: {ts})")
    if not has_changes(diff):
        print("  — 较上次快照无变化 —"); return
    if diff["limit_up"]:
        print("\n📈 额度上调")
        for it in diff["limit_up"]: print(_line("↑", it))
    if diff["limit_down"]:
        print("\n📉 额度下调")
        for it in diff["limit_down"]: print(_line("↓", it))
    if diff["to_paused"]:
        print("\n⏸️  转为暂停申购")
        for it in diff["to_paused"]: print(_line("⏸", it))
    if diff["to_open"]:
        print("\n▶️  恢复申购")
        for it in diff["to_open"]: print(_line("▶", it))
    if diff["added"]:
        print("\n🆕 新命中基金")
        for it in diff["added"]:
            print(f"  + {it['code']} {it['name']}  →  {fmt_limit(it['status'], it['limit'])}")
    if diff["removed"]:
        print("\n❎ 不再命中 (改名/下架/关键词不覆盖)")
        for it in diff["removed"]:
            print(f"  - {it['code']} {it['name']}  (上次: {fmt_limit(it['status'], it['limit'])})")


# -------------------- 输出主流程 --------------------
def print_table(hits, total_rows, keywords):
    print(f"\n🎯 关键词: {' / '.join(keywords)}   全市场 {total_rows} 只, 命中 {len(hits)} 只\n")
    print(f"{'代码':<8}{pad_cjk('名称',44)}  {pad_cjk('类型',20)}  {pad_cjk('状态',10)}  限额")
    print("-" * 115)
    for h in hits:
        print(f"{h['code']:<8}{pad_cjk(h['name'],44)}  {pad_cjk(h['type'],20)}  "
              f"{pad_cjk(h['status'],10)}  {fmt_limit(h['status'], h['limit'])}")


def print_openable_summary(hits):
    openable = [h for h in hits if h["limit"] > 0 and "暂停" not in h["status"]]
    if openable:
        top = openable[0]
        print(f"\n💡 额度最宽松: {top['code']} {top['name']}  →  {fmt_limit(top['status'], top['limit'])}")
        total = int(sum(min(h["limit"], UNLIMITED) for h in openable))
        print(f"💰 全部命中基金今日可累积申购 ≈ {total:,} 元\n")


def cmd_history():
    files = list_snapshots()
    if not files: print("尚无历史快照。"); return
    print(f"📚 共 {len(files)} 份快照 (最近 10):")
    for f in files[-10:]:
        try:
            m = load_snapshot(f)
            print(f"  {f.stem}   hits={len(m.get('hits',[]))}   keywords={'/'.join(m.get('keywords',[]))}")
        except Exception as e:
            print(f"  {f.stem}   (读取失败: {e})")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("keywords", nargs="*")
    p.add_argument("--json", action="store_true")
    p.add_argument("--no-snapshot", action="store_true")
    p.add_argument("--diff-only", action="store_true")
    p.add_argument("--history", action="store_true")
    p.add_argument("--since")
    a = p.parse_args()

    if a.history:
        cmd_history(); return

    keywords = a.keywords or DEFAULT_KEYWORDS
    hits, total_rows = collect_hits(keywords)

    current_path, diff, baseline_path = None, None, None
    if not a.no_snapshot:
        current_path = save_snapshot(hits, keywords)
        baseline_path = pick_baseline(current_path, since=a.since)
        if baseline_path:
            prev = load_snapshot(baseline_path)
            diff = compute_diff(prev["hits"], hits)

    if a.json:
        payload = {
            "taken_at": datetime.now(timezone.utc).isoformat(),
            "keywords": keywords, "total_rows": total_rows, "hits": hits,
            "baseline": str(baseline_path) if baseline_path else None,
            "diff": diff,
            "snapshot_path": str(current_path) if current_path else None,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        return

    if not a.diff_only:
        print_table(hits, total_rows, keywords)
    if diff is not None:
        print_diff(diff, baseline_path)
    if not a.diff_only:
        print_openable_summary(hits)
    if current_path:
        print(f"🗂  本次快照已保存: {current_path}")


if __name__ == "__main__":
    main()
