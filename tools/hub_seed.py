"""Collect agent output and knowledge-base items for the Jarvis hub artifact.

Usage:  python tools/hub_seed.py [out_dir]      (default: ./hub-seed)

Writes one JSON file per document, laid out as <collection>/<doc_id>.json, plus
writes.json: the list of {op, collection, doc_id, file_path} entries to send to the
hub's database in batches of up to 50.

Sources (all local, read-only):
  ~/knowledgeBase/A_raw/inbox/**.md      captures waiting to be scored (A layer)
  ~/knowledgeBase/B_sediment, C_templates, D_outputs   later layers
  ~/WorkBuddy AI/AI Trading/gold_signals  signal log + research decision
  ~/WorkBuddy AI/*/douyin-reports/_status.md
  this repo's git log
"""
import csv
import html
import json
import re
import subprocess
import sys
from pathlib import Path

HOME = Path.home()
KB = HOME / "knowledgeBase"
WB = HOME / "WorkBuddy AI"
GOLD = WB / "AI Trading" / "gold_signals"
REPO = Path(__file__).resolve().parent.parent


def frontmatter(text):
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    if not m:
        return {}, text
    fm = {}
    for line in m.group(1).splitlines():
        km = re.match(r'^([a-z_]+):\s*"?(.*?)"?\s*$', line)
        if km and km.group(2):
            fm[km.group(1)] = km.group(2)
    fm["suggested_route"] = (re.search(r'suggested_route:\s*"([^"]+)"', m.group(1)) or [None, None])[1]
    fm["item_id"] = (re.search(r'item_id:\s*"([^"]+)"', m.group(1)) or [None, None])[1]
    return fm, m.group(2)


def excerpt(body):
    part = html.unescape(body.split("## Content", 1)[-1])
    part = re.split(r"--- Top Comments ---|## WorkBuddy processing", part, 1)[0].strip()
    part = re.sub(r"submitted by\s+/u/\S+|\[link\]|\[comments\]", "", part)
    part = re.sub(r"\s+", " ", part).strip()
    return part[:280]


def kb_items():
    rows = []
    for layer, root in [("A", KB / "A_raw" / "inbox"), ("B", KB / "B_sediment"),
                        ("C", KB / "C_templates"), ("D", KB / "D_outputs")]:
        for p in sorted(root.rglob("*.md")):
            if p.name == "index.md":
                continue
            fm, body = frontmatter(p.read_text(encoding="utf-8", errors="ignore"))
            title = fm.get("title") or p.stem
            source = fm.get("source_type") or p.parent.name
            rows.append({
                "title": title,
                "layer": layer,
                "source": source,
                "url": fm.get("source_url", ""),
                "date": fm.get("created", ""),
                "status": fm.get("status", "inbox" if layer == "A" else "kept"),
                "route": (fm.get("suggested_route") or "").replace("B_sediment/", ""),
                "excerpt": excerpt(body),
                "path": str(p.relative_to(KB)).replace("\\", "/"),
            })
    return rows


def gold_signals():
    with open(GOLD / "signals_log.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return rows


def douyin_runs():
    runs = []
    for p in WB.glob("*/douyin-reports/_status.md"):
        for line in p.read_text(encoding="utf-8").splitlines():
            m = re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d) — (.+)", line)
            if m:
                runs.append({"at": m.group(1), "result": m.group(2)})
    return runs


def git_last():
    out = subprocess.run(["git", "log", "-5", "--format=%h|%cI|%s"], cwd=REPO,
                         capture_output=True, text=True, encoding="utf-8").stdout
    return [dict(zip(["sha", "at", "subject"], l.split("|", 2))) for l in out.splitlines()]


def slug(s, n=60):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:n] or "item"


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else REPO / "hub-seed"
    docs = []

    # Knowledge base
    kb = kb_items()
    for r in kb:
        docs.append(("kb", slug(Path(r["path"]).stem, 80), r))
    waiting = sum(1 for r in kb if r["layer"] == "A")
    kept = sum(1 for r in kb if r["layer"] != "A")

    # Gold signal agent
    sig = gold_signals()
    last = sig[-1]
    by_int = {}
    for r in sig:
        by_int.setdefault(r["interval"], []).append(r)
    series = [{"at": r["logged_at"], "close": float(r["close"]), "conviction": int(r["conviction"]),
               "action": r["action"]} for r in sig if r["interval"] == last["interval"]][-30:]
    sells = 0
    for r in reversed(sig):
        if r["action"] != "SELL":
            break
        sells += 1

    douyin = douyin_runs()
    commits = git_last()

    agents = [
        {"id": "gold-signal", "name": "Gold Signal", "role": "Calls buy / sell / no trade on COMEX gold",
         "cadence": "Every 15 min, weekdays", "last_run": last["logged_at"], "state": "alert",
         "headline": f'{last["action"]} · conviction {last["conviction"]} · close {float(last["close"]):,.1f}',
         "source": "WorkBuddy AI/AI Trading/gold_signals", "order": 1},
        {"id": "gold-research", "name": "Gold Research", "role": "Backtests and compares signal configurations",
         "cadence": "On request", "last_run": "2026-10-28 00:00", "state": "ok",
         "headline": "Gate on, 4-hour bars has the best Sharpe (+1.37)",
         "source": "WorkBuddy AI/AI Trading/gold_signals/DECISION.md", "order": 2},
        {"id": "horizon", "name": "Horizon Radar", "role": "Scans Hacker News and RSS, files items into the knowledge base",
         "cadence": "Daily", "last_run": "2026-10-26 19:59", "state": "attention",
         "headline": f"{waiting} captures waiting to be scored",
         "source": "kb-horizon", "order": 3},
        {"id": "kb-keeper", "name": "Knowledge Keeper", "role": "Scores captures and promotes keepers to sediment",
         "cadence": "After each Horizon run", "last_run": "2026-10-26 19:00", "state": "attention",
         "headline": f"{kept} notes kept so far, scoring not yet run",
         "source": "knowledgeBase/00_system/processing-log.md", "order": 4},
        {"id": "douyin", "name": "Douyin Intel", "role": "Watches saved Douyin videos and writes reports",
         "cadence": "Daily 20:00", "last_run": douyin[-1]["at"] if douyin else "", "state": "idle",
         "headline": f'{len(douyin)} runs in a row with no new material' if douyin else "No runs logged",
         "source": "WorkBuddy AI/*/douyin-reports", "order": 5},
        {"id": "skills-repo", "name": "Skills Workshop", "role": "Your Claude Code skills repo",
         "cadence": "When you commit", "last_run": commits[0]["at"][:16].replace("T", " ") if commits else "",
         "state": "ok", "headline": commits[0]["subject"] if commits else "",
         "source": "skills (git)", "order": 6},
    ]
    for a in agents:
        docs.append(("agents", a["id"], a))

    reports = [
        {"agent": "gold-signal", "kind": "alert", "at": last["logged_at"],
         "title": f'Gold: {last["action"]} on the last {sells} logged checks',
         "summary": f'Latest {last["interval"]} call is {last["action"]} at {float(last["close"]):,.1f} with conviction {last["conviction"]}/100. '
                    f'Reason given: {last["reason"]}.',
         "series": series},
        {"agent": "gold-research", "kind": "report", "at": "2026-10-28 00:00",
         "title": "Holding gold still beats every trading setup on total return",
         "summary": "25 years of COMEX gold: buy and hold returned +1,354% against +167% for the best daily setup. "
                    "Trading wins on drawdown (-6.3% with macro and positioning filters vs -44.4% holding). "
                    "Turning the sell gate off made every number worse.",
         "body": "Best Sharpe: gate on, 4-hour bars (+1.37, +9.1% CAGR, -10.8% max drawdown).\n"
                 "Lowest drawdown: gate on, daily + macro + positioning (-6.3%).\n"
                 "Sub-hourly rows cover under a month of data and are not comparable."},
        {"agent": "horizon", "kind": "report", "at": "2026-10-26 19:59",
         "title": f"Horizon filed {waiting} items into the inbox",
         "summary": "Sources: Hacker News top stories and RSS. Suggested routes: 37 references, 4 tools, 4 concepts. "
                    "None are scored yet, so nothing has reached sediment."},
        {"agent": "kb-keeper", "kind": "todo", "at": "2026-10-26 19:00",
         "title": "Scoring has not run yet",
         "summary": "The knowledge base was initialized empty. Run the score stage so items scoring 7 or more "
                    "become sediment notes."},
        {"agent": "douyin", "kind": "info", "at": douyin[-1]["at"] if douyin else "",
         "title": "No new Douyin material",
         "summary": "Runs: " + ", ".join(r["at"] for r in douyin) + ". Drop new videos into douyin-inbox to give it work."},
    ]
    for c in commits[:3]:
        reports.append({"agent": "skills-repo", "kind": "info", "at": c["at"][:16].replace("T", " "),
                        "title": c["subject"], "summary": f"Commit {c['sha']} in the skills repo."})
    for i, r in enumerate(reports):
        docs.append(("reports", f"{r['agent']}-{slug(r['at'], 20)}-{i}", r))

    briefing = {
        "at": "2026-11-08 09:00",
        "text": (f"Gold Signal is still on SELL across the last {sells} logged checks, last close {float(last['close']):,.1f}, conviction {last['conviction']}. "
                 f"Your research note says holding gold has beaten every trading setup on total return. "
                 f"The knowledge base has {waiting} Horizon captures waiting and none scored, which is the main backlog. "
                 f"Douyin Intel has had nothing to read for {len(douyin)} runs."),
        "focus": [
            {"label": "Score the Horizon inbox", "agent": "kb-keeper"},
            {"label": "Review the gold SELL streak", "agent": "gold-signal"},
            {"label": "Feed Douyin Intel new videos", "agent": "douyin"},
        ],
    }
    docs.append(("briefing", "today", briefing))

    writes = []
    for coll, doc_id, data in docs:
        p = out / coll / f"{doc_id}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        writes.append({"op": "set", "collection": coll, "doc_id": doc_id, "file_path": str(p)})
    (out / "writes.json").write_text(json.dumps(writes, indent=1), encoding="utf-8")
    print(f"{len(docs)} documents: {len(kb)} kb, {len(agents)} agents, {len(reports)} reports, 1 briefing")


if __name__ == "__main__":
    main()
