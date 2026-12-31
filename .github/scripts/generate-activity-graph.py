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


W, H = 1200, 165


def render_svg(weeks: list, days: list, theme: dict) -> str:
    """Render Monochrome Precision Telemetry Console SVG (1200x165)."""
    total_12m = sum(weeks)

    # Trailing 52-week spectrum window
    trailing_weeks = weeks[-52:] if len(weeks) >= 52 else ([0] * (52 - len(weeks)) + list(weeks))
    trailing_days = days[-(len(trailing_weeks) * 7) :] if len(days) >= len(trailing_weeks) * 7 else days

    n_bars = len(trailing_weeks)  # 52
    active_weeks = sum(1 for v in trailing_weeks if v > 0)
    peak_velocity = max(trailing_weeks) if trailing_weeks else 0
    scale_max = max(peak_velocity, 1)

    # Histogram geometry inside Cell 4 (x=660..1200)
    # 52 bars * 6.5px + 51 gaps * 3.0px = 338 + 153 = 491px -> x=684..1175
    bar_w = 6.5
    bar_gap = 3.0
    step = bar_w + bar_gap
    chart_x0 = 684.0
    chart_x1 = chart_x0 + (n_bars - 1) * step + bar_w  # 1175.0
    chart_top = 74.0
    chart_base = 134.0
    chart_h = chart_base - chart_top  # 60.0px

    # Reference guide lines (50% and 100% scale hairlines)
    mid_y = chart_top + chart_h * 0.5
    bars_svg = []
    for idx, val in enumerate(trailing_weeks):
        bx = chart_x0 + idx * step
        if val <= 0:
            # Crisp 2px resting tick above baseline for zero-commit weeks
            bh = 2.0
            by = chart_base - bh
            fill = theme["bar_zero"]
        else:
            ratio = val / scale_max
            bh = max(4.0, round(ratio * chart_h, 2))
            by = round(chart_base - bh, 2)
            if ratio >= 0.60:
                fill = theme["bar_active"]
            elif ratio >= 0.22:
                fill = theme["bar_mid"]
            else:
                fill = theme["bar_low"]
        bars_svg.append(
            f'    <rect x="{bx:.2f}" y="{by:.2f}" width="{bar_w:.1f}" height="{bh:.2f}" fill="{fill}"/>'
        )

    # Month ticks & labels along baseline
    m_labels = month_labels(trailing_days, n_bars, chart_x0 + bar_w / 2.0, chart_x1 - bar_w / 2.0)
    months_svg = []
    for abbr, mx in m_labels:
        months_svg.append(
            f'    <line x1="{mx:.2f}" y1="{chart_base:.1f}" x2="{mx:.2f}" y2="{chart_base + 4.0:.1f}" '
            f'stroke="{theme["muted"]}" stroke-width="1"/>\n'
            f'    <text x="{mx:.2f}" y="151" text-anchor="middle" font-family="{MONO_FONT}" '
            f'font-size="9.5" letter-spacing="0.6" fill="{theme["muted"]}">{abbr}</text>'
        )

    # Corner registration ticks (Swiss brutalist architectural precision)
    tick_color = theme["ink"]
    corners_svg = (
        f'  <path d="M 1 9 L 1 1 L 9 1 M 1191 1 L 1199 1 L 1199 9 '
        f'M 1 156 L 1 164 L 9 164 M 1191 164 L 1199 164 L 1199 156" '
        f'stroke="{tick_color}" stroke-width="1.5" fill="none"/>'
    )

    svg = f"""<svg width="{W}" height="{H}" viewBox="0 0 {W} {H}" fill="none" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Telemetry and Contribution Cadence Console">
  <style>
    .t-num {{ font-variant-numeric: tabular-nums; font-feature-settings: "tnum" 1; }}
    @keyframes telemetryPulse {{
      0%, 100% {{ opacity: 1; }}
      50% {{ opacity: 0.35; }}
    }}
    .sync-dot {{ animation: telemetryPulse 2.8s ease-in-out infinite; }}
    @media (prefers-reduced-motion: reduce) {{
      .sync-dot {{ animation: none; opacity: 1; }}
    }}
  </style>

  <!-- Base Canvas & Header Strip -->
  <rect x="0" y="0" width="{W}" height="{H}" fill="{theme['bg']}"/>
  <rect x="1" y="1" width="1198" height="35" fill="{theme['panel']}"/>
  <rect x="0.5" y="0.5" width="1199" height="164" stroke="{theme['frame']}" stroke-width="1" fill="none"/>
  {corners_svg}

  <!-- Structural Grid Hairlines -->
  <line x1="1" y1="36" x2="1199" y2="36" stroke="{theme['hairline']}" stroke-width="1"/>
  <line x1="230" y1="36" x2="230" y2="164" stroke="{theme['hairline']}" stroke-width="1"/>
  <line x1="450" y1="36" x2="450" y2="164" stroke="{theme['hairline']}" stroke-width="1"/>
  <line x1="660" y1="36" x2="660" y2="164" stroke="{theme['hairline']}" stroke-width="1"/>

  <!-- Top Console Header Strip (y=0..36) -->
  <rect x="24" y="13" width="6" height="10" fill="{theme['ink']}"/>
  <text x="38" y="22" font-family="{MONO_FONT}" font-size="11" font-weight="600" letter-spacing="1.6" fill="{theme['ink']}">03 // TELEMETRY &amp; CONTRIBUTION CADENCE</text>
  <text x="1160" y="22" text-anchor="end" font-family="{MONO_FONT}" font-size="10.5" letter-spacing="1.2" fill="{theme['muted']}">WINDOW: TRAILING 52 WEEKS  &#183;  SYNCED DAILY</text>
  <circle class="sync-dot" cx="1172.5" cy="18" r="2.5" fill="{theme['ink']}"/>

  <!-- Cell 1 (x=0..230): 12M Contributions -->
  <text x="24" y="58" font-family="{MONO_FONT}" font-size="10" font-weight="600" letter-spacing="1.4" fill="{theme['muted']}">12M CONTRIBUTIONS</text>
  <text class="t-num" x="24" y="106" font-family="{SANS_FONT}" font-size="34" font-weight="700" letter-spacing="-0.8" fill="{theme['ink']}">{total_12m:,}</text>
  <text x="24" y="146" font-family="{MONO_FONT}" font-size="9.5" letter-spacing="1.1" fill="{theme['secondary']}">VERIFIED GRAPHQL</text>

  <!-- Cell 2 (x=230..450): Active Cadence -->
  <text x="254" y="58" font-family="{MONO_FONT}" font-size="10" font-weight="600" letter-spacing="1.4" fill="{theme['muted']}">ACTIVE CADENCE</text>
  <text class="t-num" x="254" y="106" font-family="{SANS_FONT}" font-size="34" font-weight="700" letter-spacing="-0.8" fill="{theme['ink']}">{active_weeks} <tspan font-size="20" font-weight="500" fill="{theme['muted']}">/ 52</tspan></text>
  <text x="254" y="146" font-family="{MONO_FONT}" font-size="9.5" letter-spacing="1.1" fill="{theme['secondary']}">ACTIVE WEEKS</text>

  <!-- Cell 3 (x=450..660): Peak Velocity -->
  <text x="474" y="58" font-family="{MONO_FONT}" font-size="10" font-weight="600" letter-spacing="1.4" fill="{theme['muted']}">PEAK VELOCITY</text>
  <text class="t-num" x="474" y="106" font-family="{SANS_FONT}" font-size="34" font-weight="700" letter-spacing="-0.8" fill="{theme['ink']}">{peak_velocity}</text>
  <text x="474" y="146" font-family="{MONO_FONT}" font-size="9.5" letter-spacing="1.1" fill="{theme['secondary']}">MAX WEEKLY COMMITS</text>

  <!-- Cell 4 (x=660..1200): 52-Week Frequency Spectrum -->
  <text x="684" y="58" font-family="{MONO_FONT}" font-size="10" font-weight="600" letter-spacing="1.4" fill="{theme['muted']}">52-WEEK FREQUENCY SPECTRUM</text>
  <text class="t-num" x="1175" y="58" text-anchor="end" font-family="{MONO_FONT}" font-size="9.5" letter-spacing="0.8" fill="{theme['muted']}">MAX {peak_velocity}/WK</text>

  <!-- Histogram Guide & Baseline Hairlines -->
  <line x1="{chart_x0:.1f}" y1="{chart_top:.1f}" x2="{chart_x1:.1f}" y2="{chart_top:.1f}" stroke="{theme['hairline']}" stroke-width="1" stroke-dasharray="2 3"/>
  <line x1="{chart_x0:.1f}" y1="{mid_y:.1f}" x2="{chart_x1:.1f}" y2="{mid_y:.1f}" stroke="{theme['hairline']}" stroke-width="1" stroke-dasharray="2 3"/>

  <!-- 52 Monochrome Vertical Spectrum Bars -->
  <g>
{chr(10).join(bars_svg)}
  </g>
  <line x1="{chart_x0:.1f}" y1="{chart_base:.1f}" x2="{chart_x1:.1f}" y2="{chart_base:.1f}" stroke="{theme['secondary']}" stroke-width="1"/>

  <!-- Month Axis Ticks -->
  <g>
{chr(10).join(months_svg)}
  </g>
</svg>
"""
    return svg


def main():
    print(f"Fetching contributions for {USERNAME}...")
    days = fetch_contributions(USERNAME, TOKEN)
    weeks = weekly_totals(days)
    print(f"  {len(days)} days -> {len(weeks)} weekly buckets, total={sum(weeks)}")

    os.makedirs(OUT_DIR, exist_ok=True)

    for theme_name, theme in THEMES.items():
        svg = render_svg(weeks, days, theme)
        path = os.path.join(OUT_DIR, f"telemetry-{theme_name}.svg")
        with open(path, "w", encoding="utf-8") as f:
            f.write(svg)
        print(f"  Written {path}")

    print("Done.")


if __name__ == "__main__":
    main()
