"""Scan this skills repo and write the JSON files behind the Skills Command Center dashboard.

Usage:  python tools/dashboard_data.py [out_dir]     (default: ./dashboard-data)

Writes:
  inventory.json   one row per kind (skills, agents, commands, rule sets): in repo / installed
  categories.json  skills per catalog section (from CATALOG.md), flagged ECC or own
  own_skills.json  your own skills: group, files, lines of code, scripts, last change
  commits.json     every commit: date, subject, files changed, lines added/removed
"""
import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HOME_CLAUDE = Path.home() / ".claude"
CODE_EXT = {".py", ".sh", ".zsh", ".js", ".ts", ".ps1"}


def git(*args):
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, encoding="utf-8").stdout


def installed(kind, name):
    return (HOME_CLAUDE / kind / name).exists()


def inventory():
    skills = sorted(p.name for p in (REPO / "skills").iterdir() if p.is_dir())
    agents = sorted(p.name for p in (REPO / "agents").glob("*.md"))
    commands = sorted(p.name for p in (REPO / "commands").glob("*.md"))
    rules = sorted(p.name for p in (REPO / "rules").iterdir() if p.is_dir())
    return [
        {"kind": "Skills", "in_repo": len(skills), "installed": sum(installed("skills", n) for n in skills)},
        {"kind": "Agents", "in_repo": len(agents), "installed": sum(installed("agents", n) for n in agents)},
        {"kind": "Commands", "in_repo": len(commands), "installed": sum(installed("commands", n) for n in commands)},
        {"kind": "Rule sets", "in_repo": len(rules), "installed": sum(installed("rules", n) for n in rules)},
    ]


def categories():
    rows, section, count = [], None, 0
    for line in (REPO / "CATALOG.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            if section and count:
                rows.append({"category": section, "skills": count,
                             "origin": "Own" if section.startswith("Own skills") else "ECC"})
            section, count = line[3:].strip(), 0
            if section in ("Contents", "Agents", "Slash commands"):
                section = None
        elif section and line.startswith("| [`"):
            count += 1
    if section and count:
        rows.append({"category": section, "skills": count, "origin": "Own" if section.startswith("Own") else "ECC"})
    for r in rows:
        if r["category"].startswith("Own skills"):
            r["category"] = "Own skills"
    return sorted(rows, key=lambda r: -r["skills"])


def own_skill_names():
    text = (REPO / "CATALOG.md").read_text(encoding="utf-8")
    block = text.split("## Own skills", 1)[1].split("\n## ", 1)[0]
    return re.findall(r"\| \[`([^`]+)`\]", block)


def own_skills():
    rows = []
    for name in own_skill_names():
        d = REPO / "skills" / name
        files = [p for p in d.rglob("*") if p.is_file()]
        code = [p for p in files if p.suffix in CODE_EXT]
        lines = sum(len(p.read_text(encoding="utf-8", errors="ignore").splitlines()) for p in code)
        last = git("log", "-1", "--format=%cs", "--", f"skills/{name}").strip()
        rows.append({
            "skill": name,
            "group": "Trading pipeline" if name.startswith("trader-") else "Tools & marketing",
            "files": len(files),
            "scripts": len(code),
            "code_lines": lines,
            "installed": "yes" if installed("skills", name) else "no",
            "last_changed": last,
        })
    return sorted(rows, key=lambda r: -r["code_lines"])


def commits():
    out = git("log", "--format=@@%h|%cI|%s", "--shortstat")
    rows = []
    for chunk in out.split("@@")[1:]:
        head, _, stat = chunk.partition("\n")
        sha, date, subject = head.split("|", 2)
        num = lambda pat: int(m.group(1)) if (m := re.search(pat, stat)) else 0
        rows.append({"sha": sha, "date": date[:10], "subject": subject,
                     "files": num(r"(\d+) files? changed"),
                     "added": num(r"(\d+) insertion"), "removed": num(r"(\d+) deletion")})
    return rows


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else REPO / "dashboard-data"
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in [("inventory", inventory()), ("categories", categories()),
                       ("own_skills", own_skills()), ("commits", commits())]:
        (out / f"{name}.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
        print(f"{name}.json: {len(rows)} rows")


if __name__ == "__main__":
    main()
