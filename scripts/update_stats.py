#!/usr/bin/env python3
"""Keep the "render log" of the profile README up to date.

Fetches your GitHub contribution calendar, followers and stars, then rewrites
the render-log numbers in:
  - assets/breakdown-script-dark.svg
  - assets/breakdown-script-light.svg
  - README.md (the image description of the Comp script picture)

Nothing else is touched. Standard library only.
Run from the repo root (or pass --root). Needs GH_TOKEN in the environment,
unless --sample is used for offline testing.
"""
import argparse
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone, date
from pathlib import Path

SVG_FILES = [
    "assets/breakdown-script-dark.svg",
    "assets/breakdown-script-light.svg",
]
README = "README.md"
CHAR_W = 6.7          # width of one monospace character at font-size 11
PREFIX = 9            # "[render] " or nine spaces in front of every log line

QUERY = """
query($login: String!) {
  user(login: $login) {
    createdAt
    followers { totalCount }
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC) {
      nodes { stargazerCount }
    }
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
}
"""


def die(msg):
    sys.exit(f"ERROR: {msg}")


def plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


# ---------------------------------------------------------------- fetching

def fetch(login, token):
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": QUERY, "variables": {"login": login}}).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "profile-render-log",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.load(resp)
    if payload.get("errors"):
        die(f"GraphQL error: {payload['errors']}")
    user = (payload.get("data") or {}).get("user")
    if not user:
        die(f"user '{login}' not found")
    return {
        "calendar": user["contributionsCollection"]["contributionCalendar"],
        "followers": user["followers"]["totalCount"],
        "stars": sum(n["stargazerCount"] for n in user["repositories"]["nodes"]),
        "since": int(user["createdAt"][:4]),
    }


# ----------------------------------------------------------------- numbers

def compute(data):
    cal = data["calendar"]
    # Runner clock is UTC; +1 day keeps "today" for timezones ahead of UTC (IST).
    limit = datetime.now(timezone.utc).date() + timedelta(days=1)
    days = sorted(
        (date.fromisoformat(d["date"]), d["contributionCount"])
        for w in cal["weeks"]
        for d in w["contributionDays"]
        if date.fromisoformat(d["date"]) <= limit
    )
    end = days[-1][0]
    start = end - timedelta(days=364)           # frames 1001..1365 = 365 days
    days = [x for x in days if x[0] >= start]

    active = sum(1 for _, c in days if c > 0)

    longest_streak = streak = 0
    longest_break = brk = 0
    seen = False
    for _, c in days:
        if c > 0:
            seen = True
            streak += 1
            brk = 0
        else:
            streak = 0
            if seen:
                brk += 1
        longest_streak = max(longest_streak, streak)
        longest_break = max(longest_break, brk)

    peak_date, peak_count = max(days, key=lambda x: (x[1], x[0]))
    frame = min(max(1001 + (peak_date - start).days, 1001), 1365)

    return {
        "total": cal["totalContributions"],
        "active": active,
        "longest_streak": longest_streak,
        "longest_break": longest_break,
        "peak_date": peak_date,
        "peak_count": peak_count,
        "peak_frame": frame,
        "followers": data["followers"],
        "stars": data["stars"],
        "since": data["since"],
    }


# ------------------------------------------------------------ text helpers

def log_lines(s):
    """The four editable lines of the render log, keyed by clip-path number."""
    return {
        1: f"{s['total']:,} {'contribution' if s['total'] == 1 else 'contributions'} on {plural(s['active'], 'active day')}",
        2: f"longest streak {plural(s['longest_streak'], 'day')} · longest break {plural(s['longest_break'], 'day')}",
        3: f"peak frame {s['peak_frame']} · {s['peak_date'].day} {s['peak_date'].strftime('%b').upper()}"
           f" · {s['peak_count']} {'contribution' if s['peak_count'] == 1 else 'contributions'}",
        4: f"{plural(s['followers'], 'follower')} · {plural(s['stars'], 'star')} · since {s['since']}",
    }


LINE_PATTERNS = {
    1: re.compile(r"[\d,]+ contributions? on \d+ active days?"),
    2: re.compile(r"longest streak \d+ days? · longest break \d+ days?"),
    3: re.compile(r"peak frame \d+ · \d+ [A-Z]{3} · \d+ contributions?"),
    4: re.compile(r"\d+ followers? · \d+ stars? · since \d{4}"),
}


def sub_once(pattern, repl, text, what):
    new, n = pattern.subn(lambda _m: repl, text)
    if n != 1:
        die(f"expected exactly 1 match for {what}, found {n}")
    return new


def patch_svg(svg, s):
    lines = log_lines(s)
    for idx, pattern in LINE_PATTERNS.items():
        text = lines[idx]
        svg = sub_once(pattern, text, svg, f"render log line {idx}")
        # The typewriter animation reveals the line through a clip-path that
        # is sized to the text, so resize it to the new text length.
        chars = PREFIX + len(text)
        clip = re.compile(
            rf'(<clipPath id="lg{idx}"><rect class="type" style="animation-delay:[\d.]+s;'
            rf'animation-timing-function:steps\()\d+(\)" x="40" y="\d+" width=")[\d.]+(")'
        )
        svg, n = clip.subn(lambda m: f"{m.group(1)}{chars}{m.group(2)}{round(chars * CHAR_W, 1)}{m.group(3)}", svg)
        if n != 1:
            die(f"clip-path lg{idx} not found")

    # Accessibility label at the top of the SVG
    svg = sub_once(
        re.compile(r"[\d,]+ contributions? over \d+ active days?"),
        f"{s['total']:,} contributions over {plural(s['active'], 'active day')}",
        svg, "aria-label contributions",
    )
    svg = sub_once(
        re.compile(r"Render log: longest streak \d+ days?, longest break \d+ days?, \d+ followers?, \d+ stars?"),
        f"Render log: longest streak {plural(s['longest_streak'], 'day')}, "
        f"longest break {plural(s['longest_break'], 'day')}, "
        f"{plural(s['followers'], 'follower')}, {plural(s['stars'], 'star')}",
        svg, "aria-label render log",
    )
    return svg


def patch_readme(text, s):
    return sub_once(
        re.compile(
            r"[\d,]+ contributions? on \d+ active days?, longest streak \d+ days?, "
            r"longest break \d+ days?, peak day [A-Za-z]+ \d+ with \d+, "
            r"\d+ followers?, \d+ stars?, on GitHub since \d{4}"
        ),
        f"{s['total']:,} contributions on {plural(s['active'], 'active day')}, "
        f"longest streak {plural(s['longest_streak'], 'day')}, "
        f"longest break {plural(s['longest_break'], 'day')}, "
        f"peak day {s['peak_date']:%B} {s['peak_date'].day} with {s['peak_count']}, "
        f"{plural(s['followers'], 'follower')}, {plural(s['stars'], 'star')}, "
        f"on GitHub since {s['since']}",
        text, "README render log",
    )


def write_if_changed(path, new):
    old = path.read_text(encoding="utf-8")
    if old != new:
        path.write_text(new, encoding="utf-8")
        return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", default=os.environ.get("GH_USER", "SheikhAz"))
    ap.add_argument("--root", default=".")
    ap.add_argument("--sample", help="JSON file with the same shape as the API data (testing)")
    args = ap.parse_args()

    if args.sample:
        data = json.loads(Path(args.sample).read_text())
    else:
        token = os.environ.get("GH_TOKEN")
        if not token:
            die("GH_TOKEN is not set")
        data = fetch(args.user, token)

    stats = compute(data)
    root = Path(args.root)

    changed = []
    for rel in SVG_FILES:
        p = root / rel
        if write_if_changed(p, patch_svg(p.read_text(encoding="utf-8"), stats)):
            changed.append(rel)
    p = root / README
    if write_if_changed(p, patch_readme(p.read_text(encoding="utf-8"), stats)):
        changed.append(README)

    print(
        f"total={stats['total']} active={stats['active']} streak={stats['longest_streak']} "
        f"break={stats['longest_break']} peak={stats['peak_count']} on {stats['peak_date']} "
        f"(frame {stats['peak_frame']}) followers={stats['followers']} stars={stats['stars']} "
        f"since={stats['since']}"
    )
    print("changed: " + (", ".join(changed) if changed else "nothing"))


if __name__ == "__main__":
    main()
