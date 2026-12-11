"""Cards and chart bodies shared by the Lab and Me pages. Every function returns an HTML string."""
import datetime as dt
import os
from concurrent.futures import ThreadPoolExecutor

from . import collectors as c
from .arbutus import STALE_DAYS
from .collectors import SIZE_LIMIT
from .charts import CRIT, GOOD, OTHER, SERIES, WARN, bars, columns, count, dual_columns, esc, legend, line, nice_step, pair, size, status_fill

BAD_STATES = ("FAILED", "TIMEOUT", "OUT_OF_MEMORY", "NODE_FAIL")   # ended early; a cancel is a choice, not a problem
EMPTY_ST = {"groups": [], "quotas": [], "breakdown": {}, "asof": None, "scans": {}}
REASONS = {"Priority": "waiting for higher-priority jobs", "Resources": "next in line, waiting for free nodes",
           "Dependency": "waits for another job", "DependencyNeverSatisfied": "dependency failed: will never start",
           "AssocGrpCPULimit": "account core limit reached", "QOSMaxJobsPerUserLimit": "per-user job limit",
           "ReqNodeNotAvail": "requested nodes unavailable (maintenance?)", "BeginTime": "scheduled for later"}
HINTS = {"TIMEOUT": "ran out of time: raise --time", "OUT_OF_MEMORY": "ran out of memory: raise --mem",
         "FAILED": "exit code ≠ 0: check the job's output file", "NODE_FAIL": "node failed: resubmit",
         "CANCELLED": "cancelled by you or an admin"}
JUPYTER_JOB = "spawner-jupyterhub"
JUPYTER_HINT = "JupyterHub session reached its time limit (normal)"


# ---- robustness ----------------------------------------------------------------------------------------------

def gather(tasks):
    """Run {key: callable} in parallel. A failure is stored as the exception instead of raised."""
    out = {}
    with ThreadPoolExecutor(max(len(tasks), 1)) as ex:
        futs = {k: ex.submit(fn) for k, fn in tasks.items()}
        for k, f in futs.items():
            try:
                out[k] = f.result()
            except Exception as e:  # noqa: BLE001 - one collector must not take the page down
                out[k] = e
    return out


def val(d, key):
    """Value from gather(); re-raises a stored exception (so safe() can show it)."""
    v = d[key]
    if isinstance(v, Exception):
        raise v
    return v


def ok(d, key):
    """Value from gather(), or None if that collector failed."""
    v = d[key]
    return None if isinstance(v, Exception) else v


def safe(title, thunk):
    """Build one card; if it raises, show a 'no data' card with the reason instead of blanking the page."""
    try:
        return thunk()
    except Exception as e:  # noqa: BLE001
        return card(title, f'<p class="muted">no data · {esc(type(e).__name__)}: {esc(str(e)[:120])}</p>')


# ---- building blocks -----------------------------------------------------------------------------------------

def card(title, body, span=1, full=False):
    col = "1/-1" if full else f"span {span}"
    return f'<section class="card{" wide" if full else ""}" style="grid-column:{col}"><h3>{esc(title)}</h3>{body}</section>'


LIVE_DOT = '<span class="live" title="jobs running now"></span>'


def fold(summary, body, open_=False):
    """Full-width collapsible section."""
    return (f'<section class="card" style="grid-column:1/-1"><details{" open" if open_ else ""}>'
            f'<summary>{esc(summary)}</summary>{body}</details></section>')


def table(headers, rows):
    h = "".join(f"<th>{esc(x)}</th>" for x in headers)
    body = "".join("<tr>" + "".join(f"<td>{esc(x)}</td>" for x in r) + "</tr>" for r in rows)
    return f"<table><tr>{h}</tr>{body or '<tr><td colspan=99><i>none</i></td></tr>'}</table>"


def kpi(icon, title, sub, value, cls="", bar=None):
    # every tile carries a meter row (hidden when there is no percentage) so tiles in a row share one height
    meter = '<div class="meter none"></div>'
    if bar is not None:
        meter = (f'<div class="meter"><div style="width:{min(bar, 100):.0f}%;background:{status_fill(bar)}"></div>'
                 f'<i style="left:95%"></i></div>')
    return (f'<div class="kpi"><div class="kpi-h" title="{esc(title)}">{icon} {esc(title)}</div>'
            f'<div class="kpi-b {cls}"><span class="s" title="{esc(sub)}">{esc(sub)}</span><b>{value}</b>{meter}</div></div>')


def level(p):
    """KPI class for a fill percentage: red at 95 %, amber at 85 %."""
    return "crit" if p >= 95 else "warn" if p >= 85 else ""


def pct(q, k="used", qk="quota"):
    return 100 * q[k] / max(q[qk], 1)


def quota_tile(q, title=None, note=None):
    """KPI for one quota row: whichever of space / files is fuller."""
    sp, fp = pct(q), pct(q, "files", "fquota")
    which, p = ("space", sp) if sp >= fp else ("files", fp)
    sub = pair(q["used"], q["quota"], size) if which == "space" else f"{pair(q['files'], q['fquota'], count)} files"
    return kpi("⚠" if p >= 95 else "▤", title or q["label"], f"{which} · {sub}" + (f" · {note}" if note else ""),
               f"{p:.0f}%", level(p), p)


def hours_text(h):
    return f"{h * 60:.0f} min" if h < 1 else f"{h:.1f} h" if h < 48 else f"{h / 24:.1f} d"


def month_label(m):
    return dt.date(int(m[:4]), int(m[5:7]), 1).strftime("%b %Y")


def user_colors(breakdown):
    """Member colours by total storage, the current user first; at most len(SERIES) members, so no colour repeats.
    Members without an entry are drawn as "other"."""
    totals = {}
    for users in breakdown.values():
        for u, v in users.items():
            totals[u] = totals.get(u, 0) + v["disk"] + v["tape"]
    order = [c.USER] + sorted((u for u in totals if u != c.USER), key=lambda u: -totals[u])
    return {u: SERIES[i] for i, u in enumerate(order[:len(SERIES)])}


def extend_colors(colors, names):
    """Same mapping plus an unused colour for new names (members seen in jobs or usage but not in storage),
    while fewer than len(SERIES) members have one."""
    out = dict(colors)
    for u in names:
        if len(out) >= len(SERIES):
            break
        if u not in out:
            out[u] = next(col for col in SERIES if col not in out.values())
    return out


# ---- storage charts ------------------------------------------------------------------------------------------

def quota_chart(quotas, key, qkey, fmt):
    rows = []
    for q in quotas:
        p = pct(q, key, qkey)
        icon = "⚠ " if p >= 85 else ""
        rows.append((q["label"], [(p, status_fill(p), f"{q['label']}: {fmt(q[key])} of {fmt(q[qkey])} ({p:.1f}%)", False, None)],
                     f'<tspan class="strong">{icon}{p:.0f}%</tspan>  {fmt(q[key])} / {fmt(q[qkey])}'))
    return bars(rows, 100, [0, 25, 50, 75, 100], lambda t: f"{t}%", ref=95)


def more(html):
    """Detail shown only in the enlarged (zoomed) view of a card."""
    return f'<div class="more">{html}</div>'


def storage_by_user_chart(breakdown, groups, colors, quotas, fss=("project", "nearline")):
    """One stacked bar per group and filesystem (/project rows first, then /nearline): who owns how much, as a
    share of that filesystem's quota, so every row has the same 0-100 % scale. Tape-only data is hatched."""
    keys = sorted((k for k in breakdown if k[0] in fss and k[1] in groups), key=lambda k: (fss.index(k[0]), c.group_rank(k[1])))
    rows = []
    for k in keys:
        tot = sum(v["disk"] + v["tape"] for v in breakdown[k].values())
        q = next((q for q in quotas if q["label"] == f"{k[1]} /{k[0]}"), None)
        cap = q["quota"] if q and q["quota"] else tot or 1
        pc = lambda b: 100 * b / cap
        tape = k[0] == "nearline"
        segs, other = [], 0.0
        for u, v in sorted(breakdown[k].items(), key=lambda kv: (kv[0] != c.USER, -(kv[1]["disk"] + kv[1]["tape"]))):
            t = v["disk"] + v["tape"]
            if u not in colors or t < 0.01 * tot:
                other += t
                continue
            sub = f"{u} {t / 2**40:.1f}"
            if tape and v["disk"] > 0:
                segs.append((pc(v["disk"]), colors[u], f"{u}: {size(v['disk'])} on disk", False, sub if v["disk"] >= v["tape"] else None))
            if tape and v["tape"] > 0:
                segs.append((pc(v["tape"]), colors[u], f"{u}: {size(v['tape'])} tape-only", True, sub if v["tape"] > v["disk"] else None))
            if not tape:
                segs.append((pc(t), colors[u], f"{u}: {size(t)}", False, sub))
        if other:
            segs.append((pc(other), OTHER, f"other users: {size(other)}", False, None))
        rows.append((f"{k[1]} /{k[0]}", segs, f'<tspan class="strong">{size(tot)}</tspan> of {size(cap)}'))
    if not rows:
        return '<p class="muted">No per-user storage data.</p>'
    return bars(rows, 100, [0, 25, 50, 75, 100], lambda t: f"{t}%", sublabels=True, row_h=30, value_w=150, label_w=150)


def usage_chart(breakdown, fs, groups, colors, tape):
    """One filesystem only, scaled to the biggest row (kept for tests)."""
    return storage_by_user_chart(breakdown, groups, colors, [], (fs,))


def my_share_chart(breakdown, quotas):
    """My /project and /nearline usage per group as % of the group quota, with size and file count."""
    rows = []
    for (fs, g), users in sorted(breakdown.items(), key=lambda kv: (c.group_rank(kv[0][1]), kv[0][0] != "project")):
        q = next((q for q in quotas if q["label"] == f"{g} /{fs}"), None)
        if not q:
            continue
        mine = users.get(c.USER, {"disk": 0.0, "tape": 0.0, "files": 0})
        used = mine["disk"] + mine["tape"]
        p = 100 * used / max(q["quota"], 1)
        rows.append((f"{g} /{fs}", [(p, SERIES[0], f"{c.USER}: {size(used)} of {size(q['quota'])} ({p:.2f}%)", False, None)],
                     f'<tspan class="strong">{size(used)}</tspan> · {p:.2f}% · {mine["files"]:,} files'))
    if not rows:
        return '<p class="muted">No group storage found.</p>'
    xmax = max([r[1][0][0] for r in rows] + [1.0])
    step = nice_step(xmax)
    xmax = step * -(-xmax // step)
    return bars(rows, xmax, [t * step for t in range(int(xmax / step) + 1)], lambda t: f"{t:g}%", value_w=220)


STATE_COLORS = {"On disk": SERIES[1], "Archiving in progress": SERIES[3], "On disk and tape": GOOD,
                "Modified, will be archived again": CRIT, "On tape": SERIES[0]}
STATE_HELP = {"On disk": "copied in, no tape copy yet", "Archiving in progress": "tape copy being written",
              "On disk and tape": "safe; still counts against the disk quota", "Modified, will be archived again": "changed after archiving",
              "On tape": "disk copy released; free of the disk quota"}


REFRESH_CMD = "/project/def-kanj241/A04_GAIG_pipelines/fir-dashboard/bin/firdash-refresh-stats"
REFRESH_NOTE = (f'<p class="muted">To refresh the nearline charts: log in to Fir with SSH (a login node) and run '
                f'<code>{REFRESH_CMD}</code> (1 to 5 min). The dashboard itself runs on compute nodes, which cannot see /nearline.</p>')


def scan_notes(scans, groups, nightly=None):
    """Folders the nearline scan could not enter, with the nightly-vs-scan totals, plus the refresh command."""
    nightly = nightly or {}
    notes = []
    for g in groups:
        scan = scans.get(g)
        if scan and scan.get("unreadable"):
            seen = ""
            if nightly.get(g):
                seen = f" · nightly stats list {size(nightly[g])}, this scan sees {size(scan['bytes'])} ({100 * scan['bytes'] / nightly[g]:.0f}%)"
            notes.append(f"{g}: {', '.join(scan['unreadable'])}{seen}")
    html = ""
    if notes:
        html = (f'<p class="muted">/nearline folders the scan could not enter, so their files are missing here '
                f'(their owners can fix that with chmod g+rX): {esc("; ".join(notes))}.</p>')
    return html + REFRESH_NOTE


def usage_month_dual(usage, colors):
    """One chart: per month a CPU column (left axis, core-hours) next to a GPU column (right axis, GPU-hours),
    both stacked by member."""
    months = sorted(usage)
    if not months:
        return '<p class="muted">No usage recorded in this period.</p>'
    series = {}
    for kind in ("cpu", "gpu"):
        totals = {}
        for m in months:
            for u, v in usage[m].items():
                totals[u] = totals.get(u, 0.0) + v[kind]
        order = [u for u in sorted(totals, key=lambda u: -totals[u]) if round(totals[u]) > 0]
        top, rest = [u for u in order if u in colors], [u for u in order if u not in colors]
        sr = [(u, colors[u], [round(usage[m].get(u, {}).get(kind, 0.0)) for m in months]) for u in top]
        if rest:
            sr.append(("other", OTHER, [round(sum(usage[m].get(u, {}).get(kind, 0.0) for u in rest)) for m in months]))
        series[kind] = sr
    members = list(dict.fromkeys([n for sr in series.values() for n, _, _ in sr]))
    leg = legend([(n, colors.get(n, OTHER)) for n in members])
    return (dual_columns([month_label(m) for m in months], series["cpu"], series["gpu"], "CPU", "GPU")
            + leg + '<p class="muted">CPU column: core-hours, left axis. GPU column: GPU-hours, right axis.</p>')


def nearline_state_chart(scans, groups, nightly=None):
    """One stacked bar per group: how much of /nearline is in each HSM state (TiB), with a share table and the
    folders the scan could not enter. scans = {group: scan dict | None} from collectors.nearline_scan();
    nightly = {group: bytes the nightly robinhood stats list}, shown so the reader sees what the scan misses."""
    nightly = nightly or {}
    rows, tables, notes = [], [], []
    for g in groups:
        scan = scans.get(g)
        if not scan:
            continue
        tot = scan["bytes"] or 1
        segs = [(st["bytes"] / 2**40, STATE_COLORS[name], f"{name}: {size(st['bytes'])} · {st['files']:,} files · {100 * st['bytes'] / tot:.0f}%", False, None)
                for name, st in scan["states"].items() if st["bytes"]]
        rows.append((g, segs, f'<tspan class="strong">{size(scan["bytes"])}</tspan> · {scan["files"]:,} files'))
        tables += [[g, name, f"{st['files']:,}", size(st["bytes"]), f"{100 * st['bytes'] / tot:.1f}%", STATE_HELP[name]]
                   for name, st in scan["states"].items() if st["files"]]
        if scan.get("unreadable"):
            seen = ""
            if nightly.get(g):
                seen = f" · nightly stats list {size(nightly[g])}, this scan sees {size(scan['bytes'])} ({100 * scan['bytes'] / nightly[g]:.0f}%)"
            notes.append(f"{g}: {', '.join(scan['unreadable'])}{seen}")
    if not rows:
        return '<p class="muted">No nearline scan yet.</p>' + REFRESH_NOTE
    xmax = max(sum(seg[0] for seg in segs) for _, segs, _ in rows) or 1.0
    step = nice_step(xmax)
    xmax = step * -(-xmax // step)
    html = bars(rows, xmax, [t * step for t in range(int(xmax / step) + 1)], lambda t: f"{t:g}", value_w=200)
    html += legend([(name, col) for name, col in STATE_COLORS.items()])
    html += table(["Group", "State", "Files", "Size", "Share", "Meaning"], tables)
    if notes:
        html += (f'<p class="muted">Folders the scan could not enter, so their files are missing here and in the by-user chart '
                 f'(their owners can fix that with chmod g+rX): {esc("; ".join(notes))}.</p>')
    return html + REFRESH_NOTE


def nearline_note(scans, quotas, groups):
    """One line per group tying the by-user chart to the Space quota: solid = on disk (what the quota counts),
    hatched = on tape (free of the quota); the gap to the live quota is what the scan could not enter."""
    parts = []
    for g in groups:
        sc = scans.get(g)
        q = next((q for q in quotas if q["label"] == f"{g} /nearline"), None)
        if not sc:
            continue
        tape = sc["states"].get("On tape", {}).get("bytes", 0)
        disk = sc["bytes"] - tape
        line = f"{g}: on disk {size(disk)} (solid) + on tape {size(tape)} (hatched) = {size(sc['bytes'])}"
        if q:
            line += f"; the Space quota counts the disk part only and reads {size(q['used'])}"
            if q["used"] > disk * 1.02:
                line += f", the {size(q['used'] - disk)} difference sits in folders the scan cannot enter"
        parts.append(line)
    return f'<p class="muted">{esc(". ".join(parts))}.</p>' if parts else ""


def pending_tape_table(scans, groups):
    """Folders (two levels) holding files not yet safely on tape, biggest first: (row_count, total_bytes, html)."""
    rows = [[f"{g}/{f}", u, st, f"{n:,}", size(b)] for g in groups for f, u, st, n, b in (scans.get(g) or {}).get("pending", [])]
    total = sum(b for g in groups for *_, b in (scans.get(g) or {}).get("pending", []))
    return len(rows), total, table(["Folder", "Owner", "State", "Files", "Size"], rows)


# ---- compute charts ------------------------------------------------------------------------------------------

def nodes_chart(nodes):
    rows = []
    for kind in ("Regular CPU", "Large-mem CPU", "GPU nodes (H100)"):
        if kind not in nodes:
            continue
        a, i, o, t, n = nodes[kind]
        rows.append((kind, [(100 * a / t, SERIES[0], f"{a:,} cores busy", False, None),
                            (100 * i / t, GOOD, f"{i:,} cores idle", False, None),
                            (100 * o / t, OTHER, f"{o:,} cores down/drained", False, None)],
                     f'<tspan class="strong">{100 * i / t:.0f}% idle</tspan>  {count(i)} / {count(t)} cores'))
    return bars(rows, 100, [0, 50, 100], lambda t: f"{t}%")


def fairshare_chart(fs):
    rows = []
    for acct, norm, eff, fair, level in sorted(fs, key=lambda r: (c.group_rank(r[0].rsplit("_", 1)[0]), r[0])):
        f = float(fair or 0)
        rows.append((acct, [(f, SERIES[0], f"FairShare {f:.3f} · LevelFS {level} · usage {float(eff or 0):.3f} of share {float(norm or 0):.3f}", False, None)],
                     f'<tspan class="strong">{f:.2f}</tspan>'))
    return bars(rows, 1, [0, 0.5, 1], lambda t: f"{t:g}", value_w=80)


def usage_month_chart(usage, kind, colors):
    """Stacked columns: hours per calendar month by member. usage = collectors.usage_by_month(); kind 'cpu' | 'gpu'."""
    months = sorted(usage)
    totals = {}
    for m in months:
        for u, v in usage[m].items():
            totals[u] = totals.get(u, 0.0) + v[kind]
    order = [u for u in sorted(totals, key=lambda u: -totals[u]) if round(totals[u]) > 0]
    if not order:
        return '<p class="muted">No usage recorded in this period.</p>'
    top, rest = [u for u in order if u in colors], [u for u in order if u not in colors]
    series = [(u, colors[u], [round(usage[m].get(u, {}).get(kind, 0.0)) for m in months])
              for u in top]
    if rest:
        series.append(("other", OTHER, [round(sum(usage[m].get(u, {}).get(kind, 0.0) for u in rest)) for m in months]))
    return columns([month_label(m) for m in months], series, max_bw=90, totals=True) + legend([(n, col) for n, col, _ in series])


def queue_wait_chart(waits, days):
    """Median and 90th-percentile queue wait, in hours, per day (windows under 14 days) or per whole week.
    waits = collectors.queue_wait(). Percentiles are upper nearest-rank (with 1-2 jobs in a bucket the median equals the max)."""
    if not waits:
        return '<p class="muted">No started jobs in this window.</p>'
    today = dt.date.today()
    span = 1 if days < 14 else 7
    n = max(1, days // span)
    buckets = [[] for _ in range(n)]
    for d, w in waits:
        age = (today - dt.date.fromisoformat(d)).days
        if 0 <= age < span * n:
            buckets[n - 1 - age // span].append(w / 3600)
    q = lambda xs, f: sorted(xs)[min(len(xs) - 1, int(f * len(xs)))] if xs else 0.0
    med = [round(q(b, 0.5), 1) for b in buckets]
    p90 = [round(q(b, 0.9), 1) for b in buckets]
    labels = [(f"wk to " if span == 7 else "") + (today - dt.timedelta(days=span * k)).strftime("%b %d") for k in range(n - 1, -1, -1)]
    unit = "week" if span == 7 else "day"
    return (line(labels, [("median", SERIES[0], med), ("90th pct", CRIT, p90)])
            + legend([("median wait (h)", SERIES[0]), ("90th percentile (h)", CRIT)])
            + f'<p class="muted">Started jobs only, bucketed by start {unit}; a {unit} with no started jobs shows 0.</p>')


def in_window(waits, days):
    """Entries of collectors.queue_wait() whose start date is within the last `days` days."""
    today = dt.date.today()
    return [(d, w) for d, w in waits if 0 <= (today - dt.date.fromisoformat(d)).days < days]


# ---- job charts and tables ----------------------------------------------------------------------------------

def without_sessions(hist):
    """recent() rows minus JupyterHub sessions: they always end in TIMEOUT and are not compute work."""
    return [r for r in hist if len(r) < 2 or r[1] != JUPYTER_JOB]


def jobs_per_day(hist, days):
    """Stacked columns per day: completed vs ended early (timeout, memory, failed). No names.
    hist rows = collectors.recent(): [JobID, JobName, State, Elapsed, Timelimit, ReqMem, ExitCode, Account, End, User]."""
    today = dt.date.today()
    dates = [today - dt.timedelta(days=d) for d in range(days - 1, -1, -1)]
    idx = {d.isoformat(): i for i, d in enumerate(dates)}
    good, early = [0] * days, [0] * days
    for r in hist:
        i = idx.get(r[8][:10]) if len(r) > 8 else None
        if i is None:
            continue
        if r[2].startswith("COMPLETED"):
            good[i] += 1
        elif r[2].partition(" ")[0] in BAD_STATES:
            early[i] += 1
    labels = [d.strftime("%b %d") for d in dates]
    series = [("completed", SERIES[0], good), ("ended early (time, memory, failure)", WARN, early)]
    return columns(labels, series, max_bw=40) + legend([(n, col) for n, col, _ in series])


def member_chart(hist):
    """Completed jobs per member in the window, one colour, most first."""
    by_user = {}
    for r in hist:
        if r[2].partition(" ")[0] == "COMPLETED":
            u = r[9] if len(r) > 9 and r[9] else c.USER
            by_user[u] = by_user.get(u, 0) + 1
    if not by_user:
        return '<p class="muted">No completed jobs in this window.</p>'
    xu = int(nice_step(max(by_user.values())) * 4)
    rows = [(u, [(n, SERIES[0], f"{u}: {n:,} completed", False, None)], f'<tspan class="strong">{n:,}</tspan> completed')
            for u, n in sorted(by_user.items(), key=lambda kv: -kv[1])]
    step = nice_step(xu)
    return bars(rows, xu, [t for t in range(0, xu + 1, max(int(step), 1))], lambda t: f"{t:,}", value_w=130)


def queue_now_chart(q):
    """Cores running per member right now, with running and pending job counts. q = collectors.queue_now()."""
    users = sorted(q["users"].items(), key=lambda kv: (-kv[1]["cpus"], -kv[1]["running"], -kv[1]["pending"], kv[0]))
    if not users:
        return '<p class="muted">No running or pending jobs right now.</p>'
    xmax = max([v["cpus"] for _, v in users] + [1])
    step = nice_step(xmax)
    xmax = int(step * -(-xmax // step))
    rows = []
    for u, v in users:
        gpu = f" · {v['gpus']} GPU" if v["gpus"] else ""
        rows.append((u, [(v["cpus"], SERIES[0], f"{u}: {v['cpus']:,} cores{gpu} in {v['running']} running jobs", False, None)],
                     f'<tspan class="strong">{v["cpus"]:,}</tspan> cores · {v["running"]} running · {v["pending"]} pending'))
    return bars(rows, xmax, [t for t in range(0, xmax + 1, max(int(step), 1))], lambda t: f"{t:,}", value_w=230)


def problems(hist):
    """recent() rows whose state is a problem; rows too short for problems_table are skipped."""
    return [r for r in hist if len(r) > 9 and r[2].partition(" ")[0] in BAD_STATES]


def problems_table(bad, with_user=False):
    """bad = recent() rows in BAD_STATES. Newest first, at most 300."""
    head = ["JobID", "Name", "State", "Exit", "Elapsed / limit", "What to do"] + (["User"] if with_user else [])
    rows = []
    for r in bad[::-1][:300]:
        st_ = r[2].partition(" ")[0]
        rows.append([r[0], r[1], st_.replace("_", " ").lower(), r[6], f"{r[3]} / {r[4]}", JUPYTER_HINT if r[1] == JUPYTER_JOB else HINTS.get(st_, "")] + ([r[9]] if with_user else []))
    return table(head, rows)


def pending_table(pend):
    """pend = collectors.pending_start(): [JobID, Name, Account, CPUs, Reason, Start]."""
    rows = []
    for r in pend[:200]:
        jid, name, acct, cpus, reason, start = (r + [""] * 6)[:6]
        rows.append([jid, name, acct, cpus, f"{reason} · {REASONS.get(reason, '')}".rstrip(" ·"),
                     start.replace("T", " ") if start not in ("N/A", "") else "unknown"])
    return table(["JobID", "Name", "Account", "CPUs", "Reason", "Expected start"], rows)


def efficiency_card(eff, days, by_key="name", title=None):
    """eff = collectors.efficiency(); rows grouped by job name (Me) or by member (Lab, by_key="user").
    Returns (card html, cpu_eff %, mem_eff %, idle core-hours)."""
    title = title or f"My job efficiency · last {days} d"
    if not eff:
        return card(title, '<p class="muted">No finished jobs of 2 min or more in this window.</p>'), None, None, 0
    by = {}
    for j in eff:
        d = by.setdefault(j.get(by_key) or j["name"], {"n": 0, "core_s": 0.0, "cpu_s": 0.0, "req": 0.0, "peak": 0.0, "mem_eff": []})
        d["n"] += 1
        d["core_s"] += j["elapsed"] * j["cpus"]
        d["cpu_s"] += j["cpu"]
        d["req"] = max(d["req"], j["req"])
        d["peak"] = max(d["peak"], j["rss"])
        if j["req"] > 0:
            d["mem_eff"].append(j["rss"] / j["req"])
    top = sorted(by.items(), key=lambda kv: -kv[1]["core_s"])[:10]
    xmax = max([d["req"] for _, d in top] + [1])
    rows = []
    for name, d in top:
        ce = 100 * d["cpu_s"] / max(d["core_s"], 1)
        me = 100 * sorted(d["mem_eff"])[len(d["mem_eff"]) // 2] if d["mem_eff"] else 0
        rows.append((name[:20], [(d["peak"], SERIES[0], f"{name}: peak memory {size(d['peak'])} (max over {d['n']} jobs)", False, None),
                                 (max(d["req"] - d["peak"], 0), OTHER, f"{name}: requested {size(d['req'])}, never used {size(max(d['req'] - d['peak'], 0))}", True, None)],
                     f'mem <tspan class="strong">{me:.0f}%</tspan> · CPU <tspan class="strong">{ce:.0f}%</tspan> · {d["n"]} jobs'))
    step = nice_step(xmax / 2**30)
    ticks = [t * 2**30 for t in range(0, int(xmax / 2**30) + 1, max(int(step), 1))]
    chart = bars(rows, xmax, ticks, lambda t: f"{t / 2**30:.0f}", label_w=150, value_w=210)
    core_s = sum(j["elapsed"] * j["cpus"] for j in eff)
    cpu_eff = 100 * sum(j["cpu"] for j in eff) / max(core_s, 1)
    mem = sorted(j["rss"] / j["req"] for j in eff if j["req"] > 0)
    mem_eff = 100 * mem[len(mem) // 2] if mem else None
    idle_h = (core_s - sum(j["cpu"] for j in eff)) / 3600
    body = (chart + legend([("peak memory used", SERIES[0])]).replace("</div>", '<span><i class="hatch"></i>requested, never used</span></div>')
            + f'<p class="muted">GiB. Per {"member" if by_key == "user" else "job name"}, top 10 by core-hours; mem = median peak / requested; CPU = CPU time / (elapsed × cores).</p>')
    return card(f"{title} · {len(eff)} jobs", body), cpu_eff, mem_eff, idle_h


def stats_lag_note(breakdown, quotas, fs):
    """One line per group comparing the nightly robinhood per-user totals with the live lfs quota, so a reader can
    see how stale the by-user split is (moves and deletions reach robinhood only at its next scan)."""
    parts = []
    for (fs_, g), users in sorted(breakdown.items(), key=lambda kv: c.group_rank(kv[0][1])):
        if fs_ != fs:
            continue
        q = next((q for q in quotas if q["label"] == f"{g} /{fs}"), None)
        if not q:
            continue
        rb_bytes = sum(v["disk"] + v["tape"] for v in users.values())
        rb_files = sum(v.get("files", 0) for v in users.values())
        parts.append(f"{g}: by-user stats {size(rb_bytes)} / {count(rb_files)} files vs live quota {size(q['used'])} / {count(q['files'])} files")
    if not parts:
        return ""
    return ('<p class="muted">Per-user split comes from the cluster\'s nightly robinhood stats, which lag moves and deletions. '
            + " · ".join(esc(x) for x in parts) + ".</p>")


def section(title):
    """Full-width heading that groups the cards below it."""
    return f'<h2 class="sec">{esc(title)}</h2>'


OWN_LIMIT = 2**40   # lab rule: at most 1 TiB in your own top-level /project folder (shared data goes to the data repo)


def own_folder_chart(data, groups, has_folder=None):
    """One bar per group where /project/<group>/<user>/ exists: what the user keeps there (from the my-files scan,
    0 when the scan found nothing) against the 1 TiB rule; the axis stops at twice the rule, so a bigger folder
    fills the track and the number tells."""
    has_folder = has_folder or (lambda g: os.path.isdir(f"/project/{g}/{c.USER}"))
    rows = []
    for g in groups:
        key = f"{g}/{c.USER}"
        mine = [r for r in data["rows"] if r[0] == key or r[0].startswith(key + "/")]
        if not mine and not has_folder(g):
            continue
        files = sum(r[1] for r in mine)
        if any(r[2] is None for r in mine):
            rows.append((key, [], f'{count(files)} files · <tspan class="muted">size not measured</tspan>'))
            continue
        b = sum(r[2] for r in mine)
        p = 100 * b / OWN_LIMIT
        tip = f"{key}: {size(b)} of {size(OWN_LIMIT)} ({p:.0f}%), {files:,} files"
        rows.append((key, [(b / 2**40, status_fill(p), tip, False, None)], f'<tspan class="strong">{"⚠ " if p >= 100 else ""}{size(b)}</tspan> of 1.0 TiB · {count(files)} files'))
    if not rows:
        return ""
    xmax = 2 * OWN_LIMIT / 2**40
    html = bars(rows, xmax, [xmax * i / 4 for i in range(5)], lambda t: f"{t:g} TiB", ref=1.0, row_h=26, bar_h=16, value_w=200)
    return ('<div class="flab">my own folder · lab rule 1 TiB each</div>' + html
            + '<p class="muted">Shared data belongs in the group data repo and is not counted here.</p>')


def my_files_card(data, scanning, static, groups=()):
    """Files owned by the user anywhere under /project, per folder, from the last on-demand scan; with the user's
    own top-level folder measured against the 1 TiB rule."""
    if scanning:
        body = '<p class="muted">Scanning /project for your files. This takes a few minutes; reload the page later.</p>'
    elif not data:
        body = ('<p class="muted">Not scanned yet. The scan walks the whole group tree in the background (a few minutes) '
                'and the result is kept until the next scan.</p>')
    else:
        rows = [[k, f"{n:,}", size(b) if b is not None else "—"] for k, n, b in data["rows"]]
        note = (f'Files owned by you anywhere under /project, grouped by folder (two levels). Scanned {data["time"]} · '
                f'{data["total"]:,} files')
        if data["rows"] and data["rows"][0][2] is None:
            note += f" · sizes not measured (more than {SIZE_LIMIT:,} files)"
        body = own_folder_chart(data, groups) \
            + (table(["Folder", "My files", "Size"], rows) if rows else '<p class="muted">No files of yours under /project.</p>') \
            + f'<p class="muted">{esc(note)}.</p>'
    if not static and not scanning:
        body += ('<form method="post" action="scan" class="scan"><button type="submit">Scan now</button> '
                 '<span class="muted">3–15 min in the background; this card updates when it is done.</span></form>')
    return card("My files in /project", body)



# ---- Arbutus cloud (read from var/stats/arbutus.json; see firdash/arbutus.py) ------------------------------------

ARBUTUS_ROWS = [("vCPUs", "vcpus", lambda v: f"{v:,.0f}"),
                ("RAM", "ram_mb", lambda v: f"{v / 1024:,.0f} GiB"),
                ("Volume space", "gigabytes", lambda v: f"{v:,.0f} GB"),
                ("Instances", "instances", lambda v: f"{v:,.0f}"),
                ("Floating IPs", "floating_ips", lambda v: f"{v:,.0f}")]
ARBUTUS_NOTE = ('<p class="muted">Collected every 5 min by a cron job on the gaig VM and fetched from there; if that copy cannot be '
                'reached the last saved one is shown. Nobody needs to run anything.</p>')


def age_text(created, now=None):
    """'3 h', '12 d', '1.4 y' since an ISO time such as 2025-03-04T10:11:12Z; '' when unknown."""
    try:
        t = dt.datetime.fromisoformat(created.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return ""
    now = now or dt.datetime.now(dt.timezone.utc)
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    days = max((now - t).total_seconds(), 0) / 86400
    return f"{days * 24:.0f} h" if days < 1 else f"{days:.0f} d" if days < 365 else f"{days / 365:.1f} y"


def vm_colors(servers):
    """{server id: colour}, cycling the series in the saved order (biggest VM first)."""
    return {s["id"]: SERIES[i % len(SERIES)] for i, s in enumerate(servers)}


def arbutus_quota_chart(data):
    """Five bars, used as a share of the quota, same look as the Space quota chart; an unlimited quota (-1) has
    no bar, only the used figure."""
    rows = []
    for label, key, fmt in ARBUTUS_ROWS:
        q = data.get("quotas", {}).get(key)
        if not q:
            continue
        used, limit = q.get("used", 0) or 0, q.get("limit", -1)
        if limit is None or limit < 0:
            rows.append((label, [], f'<tspan class="strong">{fmt(used)}</tspan>  no limit'))
            continue
        p = 100 * used / max(limit, 1)
        rows.append((label, [(p, status_fill(p), f"{label}: {fmt(used)} of {fmt(limit)} ({p:.0f}%)", False, None)],
                     f'<tspan class="strong">{"⚠ " if p >= 85 else ""}{p:.0f}%</tspan>  {pair(used, limit, fmt)}'))
    if not rows:
        return '<p class="muted">No quota figures in the saved file.</p>'
    return bars(rows, 100, [0, 25, 50, 75, 100], lambda t: f"{t}%", ref=95)


def arbutus_alloc_chart(data, colors=None):
    """Two stacked bars, vCPUs and RAM, one segment per VM (name under segments wide enough), scaled to the quota
    so the empty track is what is free. VMs that are not ACTIVE are hatched: they still hold the quota."""
    servers = data.get("servers", [])
    if not servers:
        return '<p class="muted">No VMs in the project.</p>'
    colors = colors or vm_colors(servers)
    rows = []
    for label, key, qkey, fmt in (("vCPUs", "vcpus", "vcpus", lambda v: f"{v:,.0f}"),
                                  ("RAM", "ram_mb", "ram_mb", lambda v: f"{v / 1024:,.0f} GiB")):
        total = sum(s.get(key, 0) or 0 for s in servers)
        q = data.get("quotas", {}).get(qkey, {})
        limit = q.get("limit", -1)
        cap = limit if limit and limit > 0 else max(total, 1)
        segs = []
        for s in servers:
            v = s.get(key, 0) or 0
            if not v:
                continue
            off = s.get("status") != "ACTIVE"
            tip = f"{s['name']}: {fmt(v)} · {s.get('flavor', '')} · {s.get('status', '')}"
            segs.append((100 * v / cap, colors[s["id"]], tip, off, s["name"]))
        right = f'<tspan class="strong">{fmt(total)}</tspan> of {fmt(cap)}' if limit and limit > 0 else f'<tspan class="strong">{fmt(total)}</tspan>  no limit'
        rows.append((label, segs, right))
    html = bars(rows, 100, [0, 25, 50, 75, 100], lambda t: f"{t}%", sublabels=True, row_h=30, value_w=170)
    html += legend([(s["name"], colors[s["id"]]) for s in servers]).replace(
        "</div>", '<span><i class="hatch"></i>not running (still holds the quota)</span></div>')
    return html


def arbutus_vm_table(data, now=None):
    """Name (image as tooltip), status, flavor, vCPU, RAM, disk, floating IP, age. Rows that are not ACTIVE are
    amber; ERROR rows red."""
    servers = data.get("servers", [])
    if not servers:
        return '<p class="muted">No VMs in the project.</p>'
    head = "".join(f"<th>{h}</th>" for h in ("Name", "Status", "Flavor", "vCPU", "RAM", "Disk", "Floating IP", "Age"))
    rows = []
    for s in servers:
        st = s.get("status", "?")
        cls = "" if st == "ACTIVE" else "crit" if st == "ERROR" else "warn"
        vols = ", ".join(f"{v['name']} {v['size_gb']} GB" for v in s.get("volumes", []))
        root = s.get("root_gb", 0) or 0
        disk_tip = (f"root disk {root} GB" if root else "") + ((" + " if root and vols else "") + vols)
        ip = ", ".join(s.get("floating", [])) or "—"
        cells = [(esc(s["name"]), f'image: {esc(s.get("image", ""))}'),
                 (esc(st.replace("_", " ").lower()), ""), (esc(s.get("flavor", "")), ""),
                 (f"{s.get('vcpus', 0):,}", ""), (f"{(s.get('ram_mb', 0) or 0) / 1024:,.0f} GiB", ""),
                 (f"{root + (s.get('disk_gb', 0) or 0):,} GB", esc(disk_tip)),
                 (esc(ip), esc(", ".join(s.get("private", [])) and "private: " + ", ".join(s.get("private", [])))),
                 (esc(age_text(s.get("created", ""), now)), esc(s.get("created", "")))]
        rows.append(f'<tr class="{cls}">' + "".join(f'<td title="{t}">{v}</td>' if t else f"<td>{v}</td>" for v, t in cells) + "</tr>")
    return f"<table><tr>{head}</tr>{''.join(rows)}</table>"


def arbutus_volume_table(data, now=None):
    """Every volume, biggest first: size, the VM it is attached to, status, age. Volumes attached to nothing are
    amber: they hold quota and nobody uses them."""
    vols = data.get("volumes")
    if vols is None:
        return '<p class="muted">The saved copy has no volume list yet.</p>'
    if not vols:
        return '<p class="muted">No volumes in the project.</p>'
    head = "".join(f"<th>{h}</th>" for h in ("Volume", "Size", "Attached to", "Status", "Age"))
    rows = []
    for v in vols:
        loose = not v.get("servers")
        # A volume nobody named is one OpenStack made by itself: the system disk created when a VM is launched
        # with "create new volume". Attached, it is that VM's system disk; unattached, its VM is gone.
        if v.get("name"):
            label = esc(v["name"]) + (" (system disk)" if v.get("bootable") else "")
        elif v.get("bootable"):
            label = "system disk" + (f" · {esc(v['image'])}" if v.get("image") else "") + (" · its VM is gone" if loose else "")
        else:
            label = f"no name · {esc(v.get('id', '')[:8])}"
        cells = [label, f"{v.get('size_gb', 0):,} GB",
                 esc(", ".join(v.get("servers", []))) or "not attached", esc(v.get("status", "")), esc(age_text(v.get("created", ""), now))]
        rows.append(f'<tr class="{"warn" if loose else ""}">' + "".join(f"<td>{x}</td>" for x in cells) + "</tr>")
    loose = [v for v in vols if not v.get("servers")]
    note = (f'<p class="muted">{len(loose)} volume{"s" if len(loose) != 1 else ""} attached to no VM, {sum(v.get("size_gb", 0) for v in loose):,} GB '
            'of the quota: delete or attach.</p>' if loose else '<p class="muted">Every volume is attached to a VM.</p>')
    return f"<table><tr>{head}</tr>{''.join(rows)}</table>" + note


def arbutus_ports_table(data):
    """Per VM, the ports its security groups open to the whole internet. Only a VM with a floating IP can actually be
    reached from outside; 'all ports' and anything on a public VM beyond ssh/web/ping is amber."""
    servers = [s for s in data.get("servers", []) if s.get("open") is not None]
    if not servers:
        return '<p class="muted">The saved copy has no security-group rules.</p>'
    usual = {"tcp 22", "tcp 80", "tcp 443", "icmp"}
    head = "".join(f"<th>{h}</th>" for h in ("VM", "Public address", "Open to the internet"))
    rows = []
    for s in sorted(servers, key=lambda s: (not s.get("floating"), s["name"])):
        public, ports = bool(s.get("floating")), s.get("open", [])
        odd = public and any(p not in usual for p in ports)
        rows.append(f'<tr class="{"warn" if odd else ""}"><td>{esc(s["name"])}</td><td>{esc(", ".join(s.get("floating", []))) or "none"}</td>'
                    f'<td>{esc(", ".join(ports)) or "nothing"}</td></tr>')
    return (f"<table><tr>{head}</tr>{''.join(rows)}</table>"
            '<p class="muted">Rules that admit 0.0.0.0/0 or ::/0. A VM with no public address cannot be reached from outside whatever its rules say. '
            'Amber: a public VM with more than ssh (22), web (80, 443) and ping open. '
            'Rules limited to an address range or to another security group are not listed.</p>')


def arbutus_trend_chart(data):
    """Each quota as % used, one point per day, from the history the collector keeps; with a plain-words forecast for
    volume space once there is a week of points."""
    hist = data.get("history") or []
    if len(hist) < 2:
        first = f" Recording started {esc(hist[0]['d'])}." if hist else ""
        return f'<p class="muted">Nothing to draw yet: the chart keeps one point per day and needs two days for a line.{first}</p>'
    hist = hist[-90:]
    names = [("vCPUs", "vcpus"), ("RAM", "ram_mb"), ("Volume space", "gigabytes"), ("Instances", "instances"), ("Floating IPs", "floating_ips")]

    def pct_of(h, key):
        used, limit = (h["q"].get(key) or [0, -1])[:2]
        return round(100 * used / limit) if limit and limit > 0 else 0
    series = [(n, SERIES[i], [pct_of(h, k) for h in hist]) for i, (n, k) in enumerate(names)]
    html = line([h["d"][5:] for h in hist], series) + legend([(n, col) for n, col, _ in series])
    html += f'<p class="muted">% of quota used, one point per day (UTC), last {len(hist)} days.'
    g = [(dt.date.fromisoformat(h["d"]), (h["q"].get("gigabytes") or [0, -1])) for h in hist]
    if len(g) >= 7 and g[-1][1][1] > 0:
        days = (g[-1][0] - g[0][0]).days or 1
        rate = (g[-1][1][0] - g[0][1][0]) / days
        left = g[-1][1][1] - g[-1][1][0]
        if rate > 0:
            html += f" Volume space grew {rate:,.0f} GB a day over {days} days: full in about {left / rate:,.0f} days at that rate."
        else:
            html += f" Volume space did not grow over {days} days."
    return html + "</p>"


def arbutus_usage_chart(data, now=None):
    """What is in use inside each VM that reports it, one small chart per VM under its name: CPU (average since the
    previous sample), memory, each disk, each GPU, as % of what the VM has. VMs without a reporter are named below."""
    usage = data.get("usage") or {}
    now = now or dt.datetime.now(dt.timezone.utc)
    html, missing = "", []
    for s in data.get("servers", []):
        u = usage.get(s["id"])
        if not u or now.timestamp() - (u.get("ts") or 0) > 3600:
            missing.append(s["name"])
            continue
        rows = []

        def row(label, p, text, tip):
            rows.append((label, [(p, status_fill(p), f"{s['name']} {tip}", False, None)], f'<tspan class="strong">{p:.0f}%</tspan>  {text}'))
        if u.get("cpu_pct") is not None:
            row("CPU", u["cpu_pct"], f"of {u.get('cores', 0)} cores · load {u.get('load1', 0):.1f}", f"CPU: {u['cpu_pct']:.1f}% average since the previous sample")
        else:
            rows.append(("CPU", [], f"load {u.get('load1', 0):.1f} · first sample"))
        if u.get("mem_total_mb"):
            p = 100 * u["mem_used_mb"] / u["mem_total_mb"]
            row("Memory", p, f"{u['mem_used_mb'] / 1024:.1f} / {u['mem_total_mb'] / 1024:.1f} GiB", f"memory: {u['mem_used_mb']:,} of {u['mem_total_mb']:,} MiB")
        for d in u.get("disks", []):
            if d.get("total_gb"):
                p = 100 * d["used_gb"] / d["total_gb"]
                row(f"Disk {d['mount']}"[:22], p, f"{d['used_gb']:,.0f} / {d['total_gb']:,.0f} GiB", f"{d['mount']}: {d['used_gb']:,.1f} of {d['total_gb']:,.1f} GiB")
        for i, g in enumerate(u.get("gpus", [])):
            row(f"GPU {i}", g.get("util", 0), f"mem {g.get('mem_used_mb', 0) / 1024:.1f} / {g.get('mem_total_mb', 0) / 1024:.1f} GiB", f"GPU {i}: {g.get('util', 0):.0f}% busy")
        html += f'<div class="flab">{esc(s["name"])}</div>' + bars(rows, 100, [0, 25, 50, 75, 100], lambda t: f"{t}%", ref=95, row_h=28, bar_h=16)
    note = ('<p class="muted">Measured inside the VM every 5 min; CPU is the average since the previous sample. '
            + (f'No reporter on: {esc(", ".join(missing))}.' if missing else "Every VM reports.") + "</p>")
    return (html or '<p class="muted">No VM reports its own usage yet.</p>') + note


def credential_note(data, now=None):
    """(text, css class) about the application credential's expiry; ('', '') when unknown."""
    cred = data.get("credential") if data else None
    if not cred:
        return "", ""
    if not cred.get("expires_at"):
        return "credential never expires", ""
    try:
        t = dt.datetime.fromisoformat(cred["expires_at"].replace("Z", "+00:00"))
    except ValueError:
        return "", ""
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    days = (t - (now or dt.datetime.now(dt.timezone.utc))).total_seconds() / 86400
    if days < 0:
        return f"credential expired {t:%Y-%m-%d}: create a new one", "bad"
    return f"credential expires in {days:.0f} d ({t:%Y-%m-%d})", "warn" if days < 14 else ""


def arbutus_cards(data, now=None):
    """The three Lab cards for the Arbutus project from arbutus.load(); one 'no data yet' card when data is None."""
    if not data:
        return [card("Arbutus cloud", '<p class="muted">No data yet: no dashboard or refresh run with the Arbutus credential has saved a copy.</p>' + ARBUTUS_NOTE)]
    asof = data.get("time") or data.get("asof", "")
    n = len(data.get("servers", []))
    loose = sum(1 for f in data.get("floating_ips", []) if not f.get("attached"))
    notes = f'<p class="muted">Project {esc(data.get("project", {}).get("name") or data.get("project", {}).get("id", ""))} · collected {esc(data.get("time", ""))}'
    notes += f" · {loose} floating IP{'s' if loose != 1 else ''} not attached to any VM" if loose else ""
    cred = credential_note(data, now)[0]
    notes += f" · {esc(cred)}" if cred else ""
    notes += ".</p>"
    if data.get("stale"):
        notes += f'<p class="muted">⚠ Stale: the saved file is more than {STALE_DAYS} days old.</p>'
    notes += ARBUTUS_NOTE
    tag = " · ⚠ stale" if data.get("stale") else ""   # the time is under the quota chart; everything here is 5 min old at most
    return [safe("Arbutus quotas", lambda: card(f"Arbutus quotas{tag}", arbutus_quota_chart(data) + notes)),
            safe("Arbutus vCPUs and RAM by VM", lambda: card(f"Arbutus vCPUs and RAM by VM{tag}", arbutus_alloc_chart(data))),
            safe("Arbutus VMs", lambda: card(f"Arbutus VMs · {n}{tag}", arbutus_vm_table(data, now)
                                             + '<p class="muted">Disk = attached volumes plus the root disk of image-booted VMs; hover a name for its image. '
                                             'Owners are not visible through the API. In-guest load is not collected.</p>')),
            safe("Arbutus usage inside the VMs", lambda: card(f"Arbutus usage inside the VMs{tag}", arbutus_usage_chart(data, now))),
            safe("Arbutus volumes", lambda: card(f"Arbutus volumes · {len(data.get('volumes') or [])}{tag}", arbutus_volume_table(data, now))),
            safe("Arbutus quota trend", lambda: card("Arbutus quota trend · % used per day", arbutus_trend_chart(data))),
            safe("Arbutus open ports", lambda: card(f"Arbutus ports open to the internet{tag}", arbutus_ports_table(data)))]
