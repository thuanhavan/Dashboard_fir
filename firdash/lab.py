"""Lab page: the whole picture of every group the user belongs to. Storage pressure and compute use, equally."""
from . import arbutus
from . import collectors as c
from . import cache
from .cache import CACHE_TTL, STORAGE_TTL, cached
from .charts import GOOD, OTHER, SERIES, count, esc, legend, pair, size
from .panels import (LIVE_DOT, arbutus_cards, efficiency_card, more, nearline_note, scan_notes, storage_by_user_chart, usage_month_dual, pending_tape_table, queue_now_chart, section, stats_lag_note,
                     without_sessions, EMPTY_ST, card, extend_colors, fairshare_chart, fold, gather, hours_text, jobs_per_day, kpi, level,
                     member_chart, month_label, nodes_chart, ok, pct, quota_chart, queue_wait_chart,
                     in_window, safe, usage_chart, usage_month_chart, user_colors, val)


def group_quotas(st):
    """Group rows only (not the user's /home and /scratch), /project before /nearline."""
    order = {"/project": 0, "/nearline": 1}
    rows = [q for q in st["quotas"] if not q["label"].startswith(c.USER + " ")]
    return sorted(rows, key=lambda q: (order.get(q["label"].split()[1], 9), c.group_rank(q["label"].split()[0])))


def combined(rows):
    """One quota row adding up every group (label lists the groups), or None without rows."""
    if not rows:
        return None
    return {"label": " + ".join(q["label"].split()[0] for q in rows),
            **{k: sum(q[k] for q in rows) for k in ("used", "quota", "files", "fquota")}}


def quota_kpi(icon, title, q, key, qkey, fmt):
    p = pct(q, key, qkey)
    return kpi("⚠" if p >= 95 else icon, title, f"{q['label']} · {pair(q[key], q[qkey], fmt)}",
               f"{p:.0f}%", level(p), p)


def median(xs):
    """Upper nearest-rank median (same rule as panels.queue_wait_chart)."""
    return sorted(xs)[min(len(xs) - 1, int(0.5 * len(xs)))] if xs else 0.0


def build_lab(days):
    """Returns (kpi_html, grid_html, alerts, colors)."""
    d = gather({"fs": lambda: cached("fairshare", CACHE_TTL, c.fairshare)})
    accounts = [r[0] for r in (ok(d, "fs") or [])]
    accts = tuple(sorted(accounts))
    tasks = {"st": lambda: cache.storage(),   # looked up at call time so tests can patch cache.storage
             "nd": lambda: cached("nodes", CACHE_TTL, c.nodes),
             "arb": lambda: cached("arbutus", 60, lambda: arbutus.load())}   # 60 s: shared with the sidebar within one build, fresh at every 5-min rebuild
    if accts:
        # Only usage and waits use the storage TTL (10 min): slow-changing, one slurmdbd query each.
        tasks.update({"now": lambda: cached(("now", accts), CACHE_TTL, c.queue_now, accounts),
                      "hist": lambda: cached(("lab-hist", days, accts), STORAGE_TTL, c.recent, days, accounts),
                      "eff": lambda: cached(("lab-eff", days, accts), STORAGE_TTL, c.efficiency, days, accounts),
                      "usage": lambda: cached(("usage", accts), STORAGE_TTL, c.usage_by_month, accounts),
                      "waits": lambda: cached(("wait", days, accts), STORAGE_TTL, c.queue_wait, accounts, days)})
    d.update(gather(tasks))
    if not accts:
        d["now"] = d["hist"] = d["eff"] = d["usage"] = d["waits"] = RuntimeError("no Slurm accounts: sshare failed or returned nothing")
    st = ok(d, "st") or EMPTY_ST
    gq = group_quotas(st)
    hist = ok(d, "hist") or []
    usage = ok(d, "usage") or {}
    waits = in_window(ok(d, "waits") or [], days)

    colors = user_colors(st["breakdown"])
    colors = extend_colors(colors, sorted({r[9] for r in hist if len(r) > 9 and r[9]}))
    colors = extend_colors(colors, sorted({u for m in usage.values() for u in m}))
    users = list(colors.items()) + [("other", OTHER)]

    # KPI row, every tile over all groups together: /project space, /project files, nearline total,
    # cores and GPUs running now, median queue wait
    q = combined([q for q in gq if q["label"].endswith(" /project")])
    k = []
    k.append(quota_kpi("▤", "/project space", q, "used", "quota", size) if q else kpi("▤", "/project space", "no data", "—"))
    k.append(quota_kpi("☰", "/project files", q, "files", "fquota", count) if q else kpi("☰", "/project files", "no data", "—"))
    near = sum(v["disk"] + v["tape"] for (fs_, _), us in st["breakdown"].items() if fs_ == "nearline" for v in us.values())
    k.append(kpi("◫", "/nearline", "disk + tape · all groups" + (f" · as of {st['asof']}" if st.get("asof") else ""), size(near) if st["breakdown"] else "—"))
    now = ok(d, "now")
    k.append(kpi("▦", "CPU cores in use", f"now · {now['jobs']:,} running jobs" if now else "no data",
                 f"{now['cpus']:,}" + (LIVE_DOT if now["cpus"] else "") if now else "—", "good" if now and now["cpus"] else ""))
    k.append(kpi("▣", "GPUs in use", f"now · {now['gpu_jobs']:,} GPU jobs" if now else "no data",
                 f"{now['gpus']:,}" if now else "—", "good" if now and now["gpus"] else ""))
    k.append(kpi("◷", "Queue wait", f"median · last {days} d · {len(waits):,} jobs", hours_text(median([w for _, w in waits]) / 3600) if waits else "—"))

    alerts = [f"{q['label']} {name} {p:.0f}%" for q in gq
              for name, p in (("space", pct(q)), ("files", pct(q, "files", "fquota"))) if p >= 95]

    def pending_fold():
        n, total, body = pending_tape_table(scans, val(d, "st")["groups"])
        return fold(f"Files not yet on tape · {n} folders · {size(total)}", body)


    scans = st.get("scans") or {}
    scanned = min((sc["time"] for sc in scans.values() if sc), default=None)
    near_src = f"our scan of {scanned}" if scanned else "nightly stats" + (f" · copy of {st['asof']}" if st.get("asof") else "")
    proj_src = "nightly stats, may lag" + (f" · copy of {st['asof']}" if st.get("asof") and not scanned else "")
    store_desc = (f'<p class="muted">Each bar is that filesystem\'s quota; colours are members. /project rows: {esc(proj_src)}. '
                  f'/nearline rows: disk + tape, {esc(near_src)}; hatched = only on tape. The Space quota chart counts only the '
                  'disk part of /nearline, as Alliance\'s diskusage_report does.</p>')
    grid = "".join([
        section("Storage"),
        safe("Space quota", lambda: card("Space quota", quota_chart(group_quotas(val(d, "st")), "used", "quota", size))),
        safe("File-count quota", lambda: card("File-count quota", quota_chart(group_quotas(val(d, "st")), "files", "fquota", count))),
        safe("Storage by user", lambda: card("Storage by user · share of each quota",
             storage_by_user_chart(val(d, "st")["breakdown"], val(d, "st")["groups"], colors, val(d, "st")["quotas"]) + legend(users, True)
             + more(store_desc
                    + stats_lag_note(val(d, "st")["breakdown"], val(d, "st")["quotas"], "project")
                    + nearline_note(scans, val(d, "st")["quotas"], val(d, "st")["groups"])
                    + scan_notes(scans, val(d, "st")["groups"], val(d, "st").get("nightly_near"))))),
        safe("Files not yet on tape", pending_fold),
        section("Compute"),
        safe("Compute hours per month by member", lambda: card("Compute hours per month by member · CPU and GPU",
             usage_month_dual(val(d, "usage"), colors))),
        safe("Queue wait", lambda: card(f"Queue wait per {'day' if days < 14 else 'week'} · hours · last {days} d",
             queue_wait_chart(val(d, "waits"), days))),
        safe("Fairshare · cluster cores now", lambda: card("Fairshare · cluster cores now",
             fairshare_chart(val(d, "fs")) + '<div style="height:14px"></div>' + nodes_chart(val(d, "nd"))
             + legend([("busy", SERIES[0]), ("idle", GOOD), ("down/drained", OTHER)]))),
        section("Jobs"),
        safe("Running and pending now by member", lambda: card("Running and pending now by member · cores", queue_now_chart(val(d, "now")))),
        safe("Resource efficiency by member", lambda: efficiency_card(val(d, "eff"), days, "user", f"Resource efficiency by member · last {days} d")[0]),
        safe("Jobs finished per day", lambda: card(f"Jobs finished per day · all members · last {days} d",
             jobs_per_day(without_sessions(val(d, "hist")), days))),
        section("Arbutus cloud"),
        safe("Arbutus cloud", lambda: "".join(arbutus_cards(val(d, "arb")))),
    ])
    return "".join(k), grid, alerts, colors
