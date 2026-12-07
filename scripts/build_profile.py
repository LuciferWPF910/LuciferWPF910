#!/usr/bin/env python3
"""
===============================================================================
 BigHat Studios - GitHub profile cards
===============================================================================

 Builds the SVG cards shown on the profile README from GitHub's API.
 Runs in GitHub Actions on a schedule (see .github/workflows/profile-stats.yml).

 Privacy rules (the whole point of this script)
   - Only numbers and labels are written: commit counts, line counts,
     languages, activity per day, and "areas" (e.g. "Models", "Textures").
   - Never written anywhere: commit messages, file names, file contents,
     branch names. Areas come from the rules in config/projects.json, so a
     file only ever shows up as its area label.
   - Nothing private is printed to the Actions log either.

 Files
   config/projects.json      which repos, blurbs, area rules
   assets/generated/*.svg    terminal, one card per project, issue tracker
   data/stats.json           last good numbers (used if the API has a hiccup)

 Usage
   python scripts/build_profile.py          real run (needs PROFILE_TOKEN)
   python scripts/build_profile.py --demo   made-up numbers, no token needed

 Standard library only.
===============================================================================
"""

import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone

# =============================================================================
#  Settings
# =============================================================================
#
# +----------------------+---------+------------------------------------------+
# | AREA_DAYS            | 14      | Days of commits used for "working on"    |
# | AREA_MAX_COMMITS     | 40      | Most commits opened for that (API calls) |
# | COMMIT_PAGES         | 3       | Pages of 100 commits read for 30 days    |
# | LINES_WEEKS          | 4       | Weeks summed for lines added / removed   |
# | TRACKER_WEEKS        | 12      | Weeks shown in the tracker chart         |
# | FIX_TIME_DAYS        | 90      | Issues closed in this window give the    |
# |                      |         | median time to fix                       |
# | STATS_RETRIES        | 6       | GitHub computes some stats on request;   |
# | STATS_WAIT           | 3 s     | retry this many times, this far apart    |
# +----------------------+---------+------------------------------------------+
AREA_DAYS = 14
AREA_MAX_COMMITS = 40
COMMIT_PAGES = 3
LINES_WEEKS = 4
TRACKER_WEEKS = 12
FIX_TIME_DAYS = 90
STATS_RETRIES = 6
STATS_WAIT = 3

# Theme: Cinder purple and pink on a near-black violet
BG = "#120e1a"
PANEL = "#1a1424"
PANEL_2 = "#221a30"
BORDER = "#3b2c52"
TEXT = "#ece6f7"
DIM = "#9a8cb3"
FAINT = "#5e5178"
PURPLE = "#a46bff"
PINK = "#ff6fb3"
GOLD = "#f6c56b"
GREEN = "#6fe0a8"
HEAT = ["#241b33", "#43306a", "#6a43a6", "#a35bd8", "#ff6fb3"]
LANG_COLOURS = [PURPLE, PINK, GOLD, GREEN, "#6fb8ff", "#c9b6ff"]

SANS = "'Segoe UI', Ubuntu, 'Helvetica Neue', Arial, sans-serif"
MONO = "'JetBrains Mono', Consolas, 'DejaVu Sans Mono', 'Courier New', monospace"

API = "https://api.github.com"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(ROOT, "config", "projects.json")
OUT_DIR = os.path.join(ROOT, "assets", "generated")
CACHE = os.path.join(ROOT, "data", "stats.json")


# =============================================================================
#  GitHub API
# =============================================================================
class Api:
    def __init__(self, token):
        self.token = token

    def get(self, path, raw=False):
        url = path if path.startswith("http") else API + path
        req = urllib.request.Request(url, headers={
            "Accept": "application/vnd.github+json",
            "Authorization": "Bearer " + self.token,
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "bighat-profile-cards",
        })
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8")
            data = json.loads(body) if body.strip() else None
            return (data, resp.status, resp.headers) if raw else data

    def stats(self, path):
        """Stats endpoints answer 202 while GitHub works them out; wait and ask again."""
        for _ in range(STATS_RETRIES):
            data, status, _ = self.get(path, raw=True)
            if status == 200 and isinstance(data, list):
                return data
            time.sleep(STATS_WAIT)
        return None

    def pages(self, path, max_pages):
        out = []
        url = API + path
        for _ in range(max_pages):
            data, _, headers = self.get(url, raw=True)
            if not data:
                break
            out.extend(data)
            nxt = None
            for part in (headers.get("Link") or "").split(","):
                if 'rel="next"' in part:
                    nxt = part[part.find("<") + 1:part.find(">")]
            if not nxt:
                break
            url = nxt
        return out


def parse_time(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


# =============================================================================
#  Collecting (numbers only)
# =============================================================================
def area_of(path, rules):
    p = path.lower()
    for rule in rules:
        if any(m.lower() in p for m in rule["match"]):
            return rule["area"]
    return "Other"


def project_stats(api, proj, now):
    repo = proj["repo"]
    meta = api.get("/repos/" + repo)
    weeks = api.stats("/repos/%s/stats/commit_activity" % repo) or []
    freq = api.stats("/repos/%s/stats/code_frequency" % repo) or []
    langs = api.get("/repos/%s/languages" % repo) or {}

    since = now - timedelta(days=30)
    commits = api.pages("/repos/%s/commits?per_page=100&since=%s" % (repo, iso(since)), COMMIT_PAGES)
    dates = [parse_time(c["commit"]["committer"]["date"]) for c in commits]

    # areas from the files touched recently (labels only, never names)
    areas = Counter()
    recent = [c for c, d in zip(commits, dates) if d >= now - timedelta(days=AREA_DAYS)]
    for c in recent[:AREA_MAX_COMMITS]:
        detail = api.get("/repos/%s/commits/%s" % (repo, c["sha"]))
        for f in detail.get("files") or []:
            areas[area_of(f.get("filename", ""), proj.get("areas", []))] += 1

    days = []
    for w in weeks:
        days.extend(w.get("days") or [0] * 7)
    adds = dels = 0
    for row in freq[-LINES_WEEKS:]:
        adds += abs(row[1])
        dels += abs(row[2])

    return {
        "repo": repo,
        "name": proj.get("name", repo.split("/")[-1]),
        "blurb": proj.get("blurb", ""),
        "commits_7": sum(1 for d in dates if d >= now - timedelta(days=7)),
        "commits_30": len(dates),
        "commits_year": sum(w.get("total", 0) for w in weeks),
        "days": days[-364:],
        "lines_added": adds,
        "lines_removed": dels,
        "languages": top_share(langs, 5),
        "areas": top_share(dict(areas), 5),
        "last_push": iso(max(dates)) if dates else meta.get("pushed_at"),
        "streak": streak(days),
        "active_days": sum(1 for d in days[-364:] if d > 0),
    }


def tracker_stats(api, repo, now):
    issues = [i for i in api.pages("/repos/%s/issues?state=all&per_page=100" % repo, 30)
              if "pull_request" not in i]
    opened = [parse_time(i["created_at"]) for i in issues]
    closed = [i for i in issues if i.get("closed_at")]
    closed_at = [parse_time(i["closed_at"]) for i in closed]

    fix_hours = sorted(
        (parse_time(i["closed_at"]) - parse_time(i["created_at"])).total_seconds() / 3600.0
        for i in closed if parse_time(i["closed_at"]) >= now - timedelta(days=FIX_TIME_DAYS))
    median = fix_hours[len(fix_hours) // 2] if fix_hours else None

    week0 = now - timedelta(weeks=TRACKER_WEEKS)
    rep, fix = [0] * TRACKER_WEEKS, [0] * TRACKER_WEEKS
    for t in opened:
        if t >= week0:
            rep[min(TRACKER_WEEKS - 1, int((t - week0).days // 7))] += 1
    for t in closed_at:
        if t >= week0:
            fix[min(TRACKER_WEEKS - 1, int((t - week0).days // 7))] += 1

    labels = Counter()
    for i in issues:
        for lab in i.get("labels") or []:
            labels[lab.get("name", "")] += 1

    return {
        "repo": repo,
        "open": sum(1 for i in issues if i.get("state") == "open"),
        "closed": len(closed),
        "reported_30": sum(1 for t in opened if t >= now - timedelta(days=30)),
        "fixed_30": sum(1 for t in closed_at if t >= now - timedelta(days=30)),
        "median_fix_hours": median,
        "weekly_reported": rep,
        "weekly_fixed": fix,
        "labels": labels.most_common(8),
        "last_fix": iso(max(closed_at)) if closed_at else None,
    }


def top_share(counts, n):
    total = float(sum(counts.values())) or 1.0
    items = sorted(counts.items(), key=lambda kv: -kv[1])
    top = [[k, v / total] for k, v in items[:n]]
    rest = 1.0 - sum(s for _, s in top)
    if rest > 0.005 and len(items) > n:
        top.append(["Other", rest])
    return top


def streak(days):
    s = 0
    trail = list(days)
    # today may not have commits yet; do not break the streak for it
    if trail and trail[-1] == 0:
        trail = trail[:-1]
    for d in reversed(trail):
        if d <= 0:
            break
        s += 1
    return s


# =============================================================================
#  Demo numbers (for previews without a token)
# =============================================================================
def demo_data(cfg, now):
    rnd = random.Random(7)
    projects = []
    for proj in cfg["projects"]:
        days = [max(0, int(rnd.gauss(3.2, 3.5))) if rnd.random() < 0.72 else 0 for _ in range(364)]
        rules = proj.get("areas", [])
        areas = {r["area"]: rnd.randint(2, 40) for r in rules[:7]}
        projects.append({
            "repo": proj["repo"], "name": proj["name"], "blurb": proj.get("blurb", ""),
            "commits_7": sum(days[-7:]), "commits_30": sum(days[-30:]), "commits_year": sum(days),
            "days": days, "lines_added": rnd.randint(9000, 26000), "lines_removed": rnd.randint(2000, 9000),
            "languages": top_share({"Java": 81, "Python": 7, "GLSL": 5, "JavaScript": 4, "Shell": 3}
                                   if "Extras" in proj["name"] else {"JavaScript": 55, "Python": 25, "JSON": 20}, 5),
            "areas": top_share(areas, 5),
            "last_push": iso(now - timedelta(minutes=rnd.randint(20, 400))),
            "streak": streak(days), "active_days": sum(1 for d in days if d > 0),
        })
    tracker = {
        "repo": cfg["tracker"]["repo"], "open": 23, "closed": 141, "reported_30": 19, "fixed_30": 26,
        "median_fix_hours": 31.0,
        "weekly_reported": [rnd.randint(2, 11) for _ in range(TRACKER_WEEKS)],
        "weekly_fixed": [rnd.randint(1, 12) for _ in range(TRACKER_WEEKS)],
        "labels": [["Bug", 64], ["Solved", 52], ["Patched", 38], ["NPC Bug", 17], ["Crash", 12], ["FPS", 9],
                   ["TPS", 7], ["Exploit", 4]],
        "last_fix": iso(now - timedelta(hours=5)),
    }
    return {"projects": projects, "tracker": tracker}


# =============================================================================
#  SVG helpers
# =============================================================================
def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def ago(stamp, now):
    if not stamp:
        return "never"
    secs = max(0, (now - parse_time(stamp)).total_seconds())
    if secs < 3600:
        return "%d min ago" % max(1, secs // 60)
    if secs < 86400:
        return "%d h ago" % (secs // 3600)
    return "%d days ago" % (secs // 86400)


def num(n):
    return "{:,}".format(int(n))


def frame(w, h, body, extra_css=""):
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">\n'
        '<style>\n'
        '.t{font-family:%s;fill:%s}.m{font-family:%s;fill:%s}.d{fill:%s}.f{fill:%s}\n'
        '.fade{opacity:0;animation:in .5s ease forwards}\n'
        '@keyframes in{to{opacity:1}}\n%s</style>\n'
        '<rect x="0.5" y="0.5" width="%d" height="%d" rx="12" fill="%s" stroke="%s"/>\n%s\n</svg>\n'
        % (w, h, w, h, SANS, TEXT, MONO, TEXT, DIM, FAINT, extra_css, w - 1, h - 1, BG, BORDER, body))


def status_pill(x, y, last_push, now):
    hours = (now - parse_time(last_push)).total_seconds() / 3600.0 if last_push else 1e9
    if hours < 3:
        label, colour = "ACTIVE NOW", GREEN
    elif hours < 48:
        label, colour = "ACTIVE", PURPLE
    else:
        label, colour = "QUIET", FAINT
    w = 14 + 7.2 * len(label)
    return ('<rect x="%.1f" y="%d" width="%.1f" height="20" rx="10" fill="%s" fill-opacity="0.15" stroke="%s"/>'
            '<circle cx="%.1f" cy="%d" r="3.5" fill="%s"><animate attributeName="opacity" values="1;0.25;1" dur="1.6s" repeatCount="indefinite"/></circle>'
            '<text x="%.1f" y="%d" class="m" font-size="10.5" fill="%s" style="fill:%s">%s</text>'
            % (x - w, y, w, colour, colour, x - w + 9, y + 10, colour, x - w + 16, y + 14, colour, colour, label))


# =============================================================================
#  Cards
# =============================================================================
def project_card(p, now, w=410, h=340):
    out = []
    out.append('<text x="22" y="38" class="t" font-size="19" font-weight="700">%s</text>' % esc(p["name"]))
    out.append('<text x="22" y="58" class="t d" font-size="11.5">%s</text>' % esc(p["blurb"]))
    out.append(status_pill(w - 18, 22, p["last_push"], now))

    # ---- numbers
    cols = [("THIS WEEK", num(p["commits_7"])), ("30 DAYS", num(p["commits_30"])), ("12 MONTHS", num(p["commits_year"]))]
    for i, (label, value) in enumerate(cols):
        x = 22 + i * 125
        out.append('<text x="%d" y="96" class="t" font-size="24" font-weight="700" style="fill:%s">%s</text>'
                   % (x, PINK if i == 0 else TEXT, value))
        out.append('<text x="%d" y="112" class="m f" font-size="9.5" letter-spacing="1">%s COMMITS</text>' % (x, label))

    # ---- activity heat strip (52 weeks x 7 days)
    days = p["days"][-364:]
    peak = max(days) if days else 1
    cell, gap, x0, y0 = 5.6, 1.3, 22, 128
    for i, d in enumerate(days):
        col, row = divmod(i, 7)
        lvl = 0 if d <= 0 else min(4, 1 + int(3.999 * d / max(1, peak)))
        out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="1.3" fill="%s"/>'
                   % (x0 + col * (cell + gap), y0 + row * (cell + gap), cell, cell, HEAT[lvl]))
    out.append('<text x="22" y="194" class="m f" font-size="9.5">%d active days  |  streak %d  |  +%s / -%s lines (%d wk)</text>'
               % (p["active_days"], p["streak"], num(p["lines_added"]), num(p["lines_removed"]), LINES_WEEKS))

    # ---- languages
    x, bw = 22.0, w - 44.0
    for i, (lang, share) in enumerate(p["languages"]):
        seg = bw * share
        out.append('<rect x="%.1f" y="206" width="%.1f" height="7" fill="%s"/>' % (x, max(0.0, seg - 1), LANG_COLOURS[i % len(LANG_COLOURS)]))
        x += seg
    lx = 22.0
    for i, (lang, share) in enumerate(p["languages"][:4]):
        label = "%s %d%%" % (lang, round(share * 100))
        out.append('<circle cx="%.1f" cy="228" r="3.5" fill="%s"/><text x="%.1f" y="232" class="t d" font-size="10.5">%s</text>'
                   % (lx + 3.5, LANG_COLOURS[i % len(LANG_COLOURS)], lx + 11, esc(label)))
        lx += 20 + 6.0 * len(label)

    # ---- working on (areas)
    out.append('<text x="22" y="258" class="m f" font-size="9.5" letter-spacing="1">WORKING ON (LAST %d DAYS)</text>' % AREA_DAYS)
    cx, cy = 22.0, 268
    for area, share in p["areas"]:
        label = "%s %d%%" % (area, round(share * 100))
        cw = 16 + 6.1 * len(label)
        if cx + cw > w - 22:
            cx, cy = 22.0, cy + 26
            if cy > 268 + 26:
                break
        out.append('<rect x="%.1f" y="%d" width="%.1f" height="20" rx="6" fill="%s" stroke="%s"/>'
                   '<text x="%.1f" y="%d" class="t" font-size="10.5">%s</text>'
                   % (cx, cy, cw, PANEL_2, BORDER, cx + 8, cy + 14, esc(label)))
        cx += cw + 6
    if not p["areas"]:
        out.append('<text x="22" y="282" class="t d" font-size="11">Resting. Back soon.</text>')

    out.append('<text x="%d" y="%d" class="m f" font-size="9" text-anchor="end">last push %s</text>' % (w - 18, h - 12, ago(p["last_push"], now)))
    return frame(w, h, "\n".join(out))


def tracker_card(t, now, url, w=840, h=250):
    out = []
    out.append('<text x="24" y="38" class="t" font-size="19" font-weight="700">Cinder Issue Tracker</text>')
    out.append('<text x="24" y="58" class="t d" font-size="11.5">Player bug reports from Discord, synced live to GitHub</text>')
    out.append('<text x="%d" y="38" class="m f" font-size="10" text-anchor="end">%s</text>' % (w - 24, esc(url)))

    fix = t["median_fix_hours"]
    fix_txt = "-" if fix is None else ("%dh" % round(fix) if fix < 48 else "%dd" % round(fix / 24.0))
    stats = [("OPEN", num(t["open"]), PINK), ("CLOSED", num(t["closed"]), TEXT), ("FIXED 30D", num(t["fixed_30"]), GREEN),
             ("REPORTED 30D", num(t["reported_30"]), TEXT), ("MEDIAN FIX", fix_txt, GOLD)]
    for i, (label, value, colour) in enumerate(stats):
        x = 24 + i * 92
        out.append('<text x="%d" y="100" class="t" font-size="24" font-weight="700" style="fill:%s">%s</text>' % (x, colour, value))
        out.append('<text x="%d" y="116" class="m f" font-size="9.5" letter-spacing="1">%s</text>' % (x, label))

    # ---- weekly chart: reported (pink) vs fixed (purple)
    gx, gy, gw, gh = 500, 76, 316, 110
    peak = max([1] + t["weekly_reported"] + t["weekly_fixed"])
    bw = gw / float(TRACKER_WEEKS)
    for i in range(TRACKER_WEEKS):
        for j, (vals, colour) in enumerate(((t["weekly_reported"], PINK), (t["weekly_fixed"], PURPLE))):
            v = vals[i]
            bh = gh * v / float(peak)
            out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="2" fill="%s"/>'
                       % (gx + i * bw + 3 + j * (bw / 2 - 2), gy + gh - bh, bw / 2 - 4, max(1.5, bh), colour))
    out.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s"/>' % (gx, gy + gh + 0.5, gx + gw, gy + gh + 0.5, BORDER))
    out.append('<circle cx="%d" cy="%d" r="4" fill="%s"/><text x="%d" y="%d" class="t d" font-size="10.5">reported</text>'
               % (gx + 4, gy + gh + 20, PINK, gx + 12, gy + gh + 24))
    out.append('<circle cx="%d" cy="%d" r="4" fill="%s"/><text x="%d" y="%d" class="t d" font-size="10.5">fixed</text>'
               % (gx + 84, gy + gh + 20, PURPLE, gx + 92, gy + gh + 24))
    out.append('<text x="%d" y="%d" class="m f" font-size="9.5" text-anchor="end">last %d weeks</text>' % (gx + gw, gy + gh + 24, TRACKER_WEEKS))

    # ---- labels
    out.append('<text x="24" y="150" class="m f" font-size="9.5" letter-spacing="1">BY TAG (ALL TIME)</text>')
    cx, cy = 24.0, 160
    for name, count in t["labels"]:
        label = "%s  %s" % (name, num(count))
        cw = 16 + 6.1 * len(label)
        if cx + cw > 470:
            cx, cy = 24.0, cy + 26
        out.append('<rect x="%.1f" y="%d" width="%.1f" height="20" rx="6" fill="%s" stroke="%s"/>'
                   '<text x="%.1f" y="%d" class="t" font-size="10.5">%s</text>'
                   % (cx, cy, cw, PANEL_2, BORDER, cx + 8, cy + 14, esc(label)))
        cx += cw + 6
    out.append('<text x="%d" y="%d" class="m f" font-size="9" text-anchor="end">last fix %s</text>' % (w - 24, h - 12, ago(t["last_fix"], now)))
    return frame(w, h, "\n".join(out))


def terminal_card(data, now, w=840):
    lines = [("$", "bighat status --live")]
    for p in data["projects"]:
        lines.append(("", "%-15s %5s commits / 12 mo   %4s this week   pushed %s"
                      % (p["name"], num(p["commits_year"]), num(p["commits_7"]), ago(p["last_push"], now))))
    t = data.get("tracker")
    if t:
        lines.append(("", "%-15s %5s open   %4s fixed this month   last fix %s"
                      % ("Issue tracker", num(t["open"]), num(t["fixed_30"]), ago(t["last_fix"], now))))
    active = max([p["active_days"] for p in data["projects"]] or [0])
    best = max([p["streak"] for p in data["projects"]] or [0])
    lines.append(("$", "uptime --dev"))
    lines.append(("", "coding streak %d days   |   %d active days this year   |   server: online" % (best, active)))
    lines.append(("$", ""))

    h = 64 + 22 * len(lines) + 16
    out = ['<rect x="0.5" y="0.5" width="%d" height="30" rx="12" fill="%s"/>' % (w - 1, PANEL),
           '<rect x="0.5" y="18" width="%d" height="13" fill="%s"/>' % (w - 1, PANEL),
           '<circle cx="22" cy="16" r="5.5" fill="%s"/><circle cx="40" cy="16" r="5.5" fill="%s"/><circle cx="58" cy="16" r="5.5" fill="%s"/>'
           % (PINK, PURPLE, GOLD),
           '<text x="%d" y="20" class="m f" font-size="11" text-anchor="middle">luci@bighat-studios: ~</text>' % (w // 2)]
    y = 62
    for i, (prompt, text) in enumerate(lines):
        delay = 0.15 + i * 0.35
        if prompt:
            out.append('<g class="fade" style="animation-delay:%.2fs"><text x="22" y="%d" class="m" font-size="13" style="fill:%s">luci@bighat</text>'
                       '<text x="110" y="%d" class="m" font-size="13" style="fill:%s">~ $</text>'
                       '<text x="146" y="%d" class="m" font-size="13">%s</text></g>'
                       % (delay, y, PINK, y, PURPLE, y, esc(text)))
            if not text:
                out.append('<rect x="148" y="%d" width="8" height="15" fill="%s" class="fade" style="animation-delay:%.2fs">'
                           '<animate attributeName="opacity" values="1;0;1" dur="1.1s" repeatCount="indefinite"/></rect>'
                           % (y - 12, TEXT, delay))
        else:
            out.append('<text x="40" y="%d" class="m fade" font-size="12.5" xml:space="preserve" style="fill:%s;animation-delay:%.2fs">%s</text>'
                       % (y, DIM, delay, esc(text)))
        y += 22
    out.append('<text x="%d" y="%d" class="m f" font-size="9" text-anchor="end">updated %s UTC</text>'
               % (w - 18, h - 10, now.strftime("%d %b %Y %H:%M")))
    return frame(w, h, "\n".join(out))


# =============================================================================
#  Main
# =============================================================================
def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def slug(name):
    return "".join(ch.lower() if ch.isalnum() else "-" for ch in name).strip("-")


def main():
    demo = "--demo" in sys.argv
    now = datetime.now(timezone.utc).replace(microsecond=0)
    with open(CONFIG, encoding="utf-8") as f:
        cfg = json.load(f)

    cache = {}
    if os.path.exists(CACHE):
        try:
            with open(CACHE, encoding="utf-8") as f:
                cache = json.load(f)
        except ValueError:
            cache = {}

    if demo:
        data = demo_data(cfg, now)
    else:
        token = os.environ.get("PROFILE_TOKEN", "").strip()
        if not token:
            print("PROFILE_TOKEN is not set; nothing updated.")
            return 1
        api = Api(token)
        data = {"projects": [], "tracker": None}
        old_projects = {p["repo"]: p for p in cache.get("projects", [])}
        for proj in cfg["projects"]:
            try:
                data["projects"].append(project_stats(api, proj, now))
                print("ok: %s" % proj["name"])
            except Exception as e:  # keep the last good numbers, say nothing private
                print("kept cached numbers for %s (%s)" % (proj["name"], type(e).__name__))
                if proj["repo"] in old_projects:
                    data["projects"].append(old_projects[proj["repo"]])
        try:
            data["tracker"] = tracker_stats(api, cfg["tracker"]["repo"], now)
            print("ok: tracker")
        except Exception as e:
            print("kept cached tracker numbers (%s)" % type(e).__name__)
            data["tracker"] = cache.get("tracker")

    write(os.path.join(OUT_DIR, "terminal.svg"), terminal_card(data, now))
    for p in data["projects"]:
        write(os.path.join(OUT_DIR, "project-%s.svg" % slug(p["name"])), project_card(p, now))
    if data.get("tracker"):
        write(os.path.join(OUT_DIR, "tracker.svg"), tracker_card(data["tracker"], now, cfg["tracker"].get("url", "")))
    if not demo:
        write(CACHE, json.dumps(data, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
