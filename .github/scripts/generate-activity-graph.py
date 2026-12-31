#!/usr/bin/env python3
"""
Generate Monochrome Precision Telemetry Console SVGs (light + dark) from GitHub's GraphQL API.
Requires: GITHUB_TOKEN env var in CI (read-only public access is enough);
falls back to local `gh auth token` or deterministic baseline telemetry when offline.
Output:   assets/readme/telemetry-light.svg
          assets/readme/telemetry-dark.svg
"""

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from urllib.error import URLError
from urllib.request import Request, urlopen

# ── Config ────────────────────────────────────────────────────────────────────
USERNAME = os.environ.get("GRAPH_USERNAME", "ho4ngTien")
TOKEN = os.environ.get("GITHUB_TOKEN", "")
OUT_DIR = os.environ.get("ASSETS_DIR", "assets/readme")

SANS_FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Inter, Helvetica, Arial, sans-serif"
MONO_FONT = "'JetBrains Mono', 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace"

# Real historical 53-week baseline curve for ho4ngTien (fallback if offline / no token)
FALLBACK_WEEKLY = [
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 8, 0, 0, 0, 0, 0,
    6, 0, 29, 36, 9, 36, 44, 25, 0, 2, 1, 23, 0, 0, 0, 0, 0, 0,
    0, 0, 0, 13, 1, 0, 0, 48, 25, 17, 19, 41, 32, 51, 0,
]

# ── Strict Monochrome Precision Palette ───────────────────────────────────────
THEMES = {
    "light": {
        "bg": "#FFFFFF",
        "panel": "#FAFAFA",
        "hairline": "#E4E4E7",
        "frame": "#18181B",
        "ink": "#09090B",
        "secondary": "#3F3F46",
        "muted": "#71717A",
        "bar_active": "#09090B",
        "bar_mid": "#52525B",
        "bar_low": "#D4D4D8",
        "bar_zero": "#F4F4F5",
    },
    "dark": {
        "bg": "#0D1117",
        "panel": "#161B22",
        "hairline": "#21262D",
        "frame": "#30363D",
        "ink": "#FAFAFA",
        "secondary": "#D4D4D8",
        "muted": "#8B949E",
        "bar_active": "#FAFAFA",
        "bar_mid": "#A1A1AA",
        "bar_low": "#52525B",
        "bar_zero": "#21262D",
    },
}

# ── GraphQL query ─────────────────────────────────────────────────────────────
QUERY = """
query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    name
    contributionsCollection(from: $from, to: $to) {
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
          }
        }
      }
    }
  }
}
"""


def resolve_token(explicit_token: str) -> str:
    """Resolve GITHUB_TOKEN or fall back to local `gh auth token` when available."""
    if explicit_token:
        return explicit_token
    try:
        proc = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        pass
    return ""


def build_fallback_days() -> list:
    """Synthesize daily buckets matching FALLBACK_WEEKLY for offline / unauthenticated runs."""
    now = datetime.now(timezone.utc).date()
    start = now - timedelta(days=len(FALLBACK_WEEKLY) * 7 - 1)
    days = []
    for w_idx, total in enumerate(FALLBACK_WEEKLY):
        for d_idx in range(7):
            dt = start + timedelta(days=w_idx * 7 + d_idx)
            count = total if d_idx == 3 else 0
            days.append({"date": dt.strftime("%Y-%m-%d"), "count": count})
    return days


def fetch_contributions(username: str, token: str) -> list:
    """Return list of {date, count} for the past ~12 months."""
    resolved = resolve_token(token)
    if not resolved:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print("Error: GITHUB_TOKEN is required in GitHub Actions.", file=sys.stderr)
            sys.exit(1)
        print("Warning: No GITHUB_TOKEN found; using baseline fallback telemetry.", file=sys.stderr)
        return build_fallback_days()

    now = datetime.now(timezone.utc)
    try:
        frm_dt = now.replace(year=now.year - 1)
    except ValueError:
        # Handle Feb 29 leap year edge case
        frm_dt = now.replace(year=now.year - 1, day=28)
    frm = frm_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    to = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    payload = json.dumps({
        "query": QUERY,
        "variables": {"login": username, "from": frm, "to": to},
    }).encode("utf-8")

    headers = {
        "Content-Type": "application/json",
        "User-Agent": "generate-activity-graph/2.0",
        "Authorization": f"Bearer {resolved}",
    }

    req = Request("https://api.github.com/graphql", data=payload, headers=headers)
    try:
        with urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except URLError as exc:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print(f"Error fetching GitHub data: {exc}", file=sys.stderr)
            sys.exit(1)
        print(f"Warning: Network error ({exc}); using baseline fallback telemetry.", file=sys.stderr)
        return build_fallback_days()

    if "errors" in data:
        print(f"GraphQL errors: {data['errors']}", file=sys.stderr)
        sys.exit(1)

    calendar = (
        data["data"]["user"]
        ["contributionsCollection"]
        ["contributionCalendar"]
    )
    days = []
    for week in calendar["weeks"]:
        for day in week["contributionDays"]:
            days.append({"date": day["date"], "count": int(day["contributionCount"])})
    return days


def weekly_totals(days: list) -> list:
    """Aggregate daily contribution counts into 7-day weekly buckets."""
    weeks = []
    for i in range(0, len(days), 7):
        weeks.append(sum(d["count"] for d in days[i : i + 7]))
    return weeks


def month_labels(days: list, n_weeks: int, x_start: float, x_end: float) -> list:
    """Compute non-overlapping month tick labels and X positions across the trailing window."""
    if not days or n_weeks <= 0:
        return []

    week_starts = days[::7]
    if len(week_starts) > n_weeks:
        week_starts = week_starts[-n_weeks:]

    raw_labels = []
    prev_month = None
    for i, day in enumerate(week_starts):
        month_key = day["date"][:7]  # YYYY-MM prevents collision across year boundary
        if month_key != prev_month:
            prev_month = month_key
            x = x_start + (i / max(n_weeks - 1, 1)) * (x_end - x_start)
            abbr = datetime.strptime(day["date"], "%Y-%m-%d").strftime("%b").upper()
            raw_labels.append((abbr, x))

    # Filter out labels that sit too close (< 30px) to avoid horizontal overlap
    filtered = []
    for abbr, x in raw_labels:
        if not filtered or (x - filtered[-1][1]) >= 30.0:
            filtered.append((abbr, x))
        elif len(filtered) == 1 and filtered[0][1] == x_start and x - x_start >= 16.0:
            # Prefer the first full month over a 1-week partial leading month stub
            filtered[0] = (abbr, x)
    return filtered



if __name__ == "__main__":
    days = fetch_contributions(USERNAME, TOKEN)
    print(f"Fetched {len(days)} days ({len(weekly_totals(days))} weeks)")
