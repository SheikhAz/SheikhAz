#!/usr/bin/env python3
"""Refresh live GitHub contribution stats.

Fetches the contribution calendar for a user, then:
  1. rewrites the <!--CONTRIB-->...<!--/CONTRIB--> marker in README.md
  2. renders assets/live-stats.svg (light/dark aware stat card)

Standard library only. Run from the repo root, or pass --root.
Needs GH_TOKEN in the environment (unless --sample is used for testing).
"""
import argparse
import json
import os
import re
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone
from html import escape
from pathlib import Path

QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
}
"""


def fetch_calendar(login, token):
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": QUERY, "variables": {"login": login}}).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "profile-stats-updater",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.load(resp)
    if payload.get("errors"):
        sys.exit(f"GraphQL error: {payload['errors']}")
    user = (payload.get("data") or {}).get("user")
    if not user:
        sys.exit(f"User '{login}' not found")
    return user["contributionsCollection"]["contributionCalendar"]


def compute_stats(cal):
    # Runner clock is UTC; +1 day keeps "today" for timezones ahead of UTC (e.g. IST).
    limit = datetime.now(timezone.utc).date() + timedelta(days=1)

    weeks, days = [], []
    for week in cal["weeks"]:
        counts = []
        for d in week["contributionDays"]:
            dt = date.fromisoformat(d["date"])
            if dt <= limit:
                days.append((dt, d["contributionCount"]))
                counts.append(d["contributionCount"])
        if counts:
            weeks.append(sum(counts))
    days.sort()

    active = sum(1 for _, c in days if c > 0)

    longest_streak = streak = 0
    longest_break = brk = 0
    seen_active = False
    for _, c in days:
        if c > 0:
            seen_active = True
            streak += 1
            brk = 0
        else:
            streak = 0
            if seen_active:
                brk += 1
        longest_streak = max(longest_streak, streak)
        longest_break = max(longest_break, brk)

    # Current streak: today may still be empty, so don't punish it.
    rev = list(reversed(days))
    i = 1 if rev and rev[0][1] == 0 else 0
    current = 0
    while i < len(rev) and rev[i][1] > 0:
        current += 1
        i += 1

    peak_date, peak_count = max(days, key=lambda x: (x[1], x[0]))

    return {
        "total": cal["totalContributions"],
        "active": active,
        "longest_streak": longest_streak,
        "longest_break": longest_break,
        "current_streak": current,
        "peak_date": peak_date,
        "peak_count": peak_count,
        "weeks": weeks,
        "updated": days[-1][0],
    }


def render_svg(s):
    W, H, M = 760, 230, 20
    tile_w, gap, tile_h, tile_y = 136, 10, 66, 52
    tiles = [
        (f"{s['total']:,}", "contributions"),
        (f"{s['active']:,}", "active days"),
        (f"{s['current_streak']} d", "current streak"),
        (f"{s['longest_streak']} d", "longest streak"),
        (
            f"{s['peak_count']}",
            f"peak · {s['peak_date']:%b} {s['peak_date'].day}",
        ),
    ]

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" '
        f'height="{H}" role="img" aria-label="GitHub contributions in the last year: '
        f'{s["total"]:,} contributions on {s["active"]} active days, longest streak '
        f'{s["longest_streak"]} days, current streak {s["current_streak"]} days.">',
        "<style>"
        "text{font-family:-apple-system,'Segoe UI',Helvetica,Arial,sans-serif}"
        ".t{font-size:14px;font-weight:600}.m{font-size:11px}.v{font-size:22px;font-weight:700}"
        ".bg{fill:#ffffff;stroke:#d0d7de}.card{fill:#f6f8fa;stroke:#d0d7de}"
        ".t,.v{fill:#1f2328}.m{fill:#656d76}.bar{fill:#2da44e}.bar0{fill:#aceebb}"
        "@media (prefers-color-scheme:dark){"
        ".bg{fill:#0d1117;stroke:#30363d}.card{fill:#161b22;stroke:#30363d}"
        ".t,.v{fill:#e6edf3}.m{fill:#8b949e}.bar{fill:#3fb950}.bar0{fill:#0e4429}}"
        "</style>",
        f'<rect class="bg" x="0.5" y="0.5" width="{W-1}" height="{H-1}" rx="12"/>',
        f'<text class="t" x="{M}" y="32">Contributions · last 12 months</text>',
        f'<text class="m" x="{W-M}" y="32" text-anchor="end">updated {s["updated"]:%Y-%m-%d}</text>',
    ]

    for idx, (value, label) in enumerate(tiles):
        x = M + idx * (tile_w + gap)
        out.append(
            f'<rect class="card" x="{x}" y="{tile_y}" width="{tile_w}" height="{tile_h}" rx="8"/>'
            f'<text class="v" x="{x+14}" y="{tile_y+32}">{escape(value)}</text>'
            f'<text class="m" x="{x+14}" y="{tile_y+52}">{escape(label)}</text>'
        )

    # Weekly activity bars
    weeks = s["weeks"]
    chart_x, chart_w = M, W - 2 * M
    base_y, max_h = H - 18, 52
    n = max(len(weeks), 1)
    slot = chart_w / n
    bar_w = max(slot - 3, 2)
    peak_week = max(weeks) or 1
    for i, total in enumerate(weeks):
        h = max(total / peak_week * max_h, 2)
        cls = "bar" if total > 0 else "bar0"
        x = chart_x + i * slot
        out.append(
            f'<rect class="{cls}" x="{x:.1f}" y="{base_y - h:.1f}" width="{bar_w:.1f}" '
            f'height="{h:.1f}" rx="1.5"><title>{total} contributions</title></rect>'
        )
    out.append(
        f'<text class="m" x="{M}" y="{H-4}">oldest week</text>'
        f'<text class="m" x="{W-M}" y="{H-4}" text-anchor="end">this week</text>'
    )
    out.append("</svg>")
    return "\n".join(out)


def update_readme(path, total):
    if not path.exists():
        print(f"README not found at {path}, skipping", file=sys.stderr)
        return
    text = path.read_text(encoding="utf-8")
    pattern = re.compile(r"(<!--CONTRIB-->).*?(<!--/CONTRIB-->)", re.S)
    if not pattern.search(text):
        print("CONTRIB markers not found in README, skipping", file=sys.stderr)
        return
    path.write_text(pattern.sub(rf"\g<1>{total:,}\g<2>", text), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", default=os.environ.get("GH_USER", "SheikhAz"))
    ap.add_argument("--root", default=".")
    ap.add_argument("--sample", help="JSON calendar file for offline testing")
    args = ap.parse_args()

    if args.sample:
        cal = json.loads(Path(args.sample).read_text())
    else:
        token = os.environ.get("GH_TOKEN")
        if not token:
            sys.exit("GH_TOKEN is not set")
        cal = fetch_calendar(args.user, token)

    stats = compute_stats(cal)

    root = Path(args.root)
    (root / "assets").mkdir(parents=True, exist_ok=True)
    (root / "assets" / "live-stats.svg").write_text(render_svg(stats), encoding="utf-8")
    update_readme(root / "README.md", stats["total"])

    print(
        f"total={stats['total']} active={stats['active']} "
        f"longest_streak={stats['longest_streak']} current={stats['current_streak']} "
        f"longest_break={stats['longest_break']} "
        f"peak={stats['peak_count']} on {stats['peak_date']}"
    )


if __name__ == "__main__":
    main()