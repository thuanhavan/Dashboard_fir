"""Sidebar block: is Fir healthy, is the data fresh, where to go next. Never raises."""
from . import cache
from . import collectors as c
from .cache import CACHE_TTL, STORAGE_TTL, cached
from .charts import esc

def links():
    """Sidebar links, most used first. The JupyterLab one is per user (a Terminal there is the quickest way to run
    the nearline refresh or check a job)."""
    return [("Stop / start my server", "https://jupyterhub.fir.alliancecan.ca/hub/home"),
            ("JupyterLab (terminal, files)", f"https://jupyterhub.fir.alliancecan.ca/user/{c.USER}/lab"),
            ("Alliance system status", "https://status.alliancecan.ca"),
            ("Fir documentation", "https://docs.alliancecan.ca/wiki/Fir"),
            ("Nearline (tape) guide", "https://docs.alliancecan.ca/wiki/Using_nearline_storage"),
            ("Globus file transfer", "https://app.globus.org"),
            ("Dashboard setup", "https://fir.gaig.ca"),
            ("Dashboard code and issues", "https://github.com/thuanhavan/Dashboard_fir"),
            ("Support ticket (email)", "mailto:support@tech.alliancecan.ca")]


def when(t):
    return t[:16].replace("T", " ")


def status_rows():
    """[(label, text, css class)]: cluster load, next maintenance, quotas, nearline scan, nightly stats."""
    rows = []
    try:
        nd = cached("nodes", CACHE_TTL, c.nodes)
        busy, total = sum(v[0] for v in nd.values()), sum(v[3] for v in nd.values())
        rows.append(("Cluster", f"{100 * busy / max(total, 1):.0f}% of cores busy", ""))
    except Exception:  # noqa: BLE001 - the block reports the failure instead of breaking the page
        rows.append(("Cluster", "Slurm not answering", "bad"))
    try:
        m = cached("maint", STORAGE_TTL, c.next_maintenance)
        rows.append(("Maintenance", f"{m['name']} · {when(m['start'])} to {when(m['end'])} · {m['nodes']} nodes", "warn") if m
                    else ("Maintenance", "none scheduled", ""))
    except Exception:  # noqa: BLE001
        rows.append(("Maintenance", "unknown", "bad"))
    try:
        st = cache.storage()
        gq = [q for q in st["quotas"] if not q["label"].startswith(c.USER + " ")]
        rows.append(("Quotas", "live", "") if gq else ("Quotas", "no data", "bad"))
        scans = [sc["time"] for sc in (st.get("scans") or {}).values() if sc]
        rows.append(("Nearline scan", min(scans), "") if scans else ("Nearline scan", "none yet", "warn"))
    except Exception:  # noqa: BLE001
        rows.append(("Quotas", "lfs not answering", "bad"))
    try:
        d = cached("nightly-date", STORAGE_TTL, c.nightly_stats_date)
        rows.append(("Nightly stats", d, "") if d else ("Nightly stats", "not found", "warn"))
    except Exception:  # noqa: BLE001
        rows.append(("Nightly stats", "unknown", "bad"))
    try:
        from . import arbutus
        from .panels import credential_note
        text, cls = credential_note(cached("arbutus", 60, lambda: arbutus.load()))
        if text:
            rows.append(("Arbutus", text, cls))
    except Exception:  # noqa: BLE001
        pass
    return rows


def build_status():
    rows = status_rows()
    return ('<div class="side"><h4>Fir status</h4><dl>'
            + "".join(f'<dt>{esc(k)}</dt><dd class="{cls}">{esc(v)}</dd>' for k, v, cls in rows)
            + '</dl><h4>Links</h4><ul>'
            + "".join(f'<li><a href="{u}" target="_blank" rel="noopener">{esc(t)}</a></li>' for t, u in links())
            + '</ul></div>')
