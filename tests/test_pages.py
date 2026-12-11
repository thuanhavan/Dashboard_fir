import datetime as dt
import re
import threading
import time
import unittest
from unittest import mock

from firdash import arbutus, cache, collectors as c, lab, me, panels, render

ST = {"groups": ["def-a", "def-b"],
      "quotas": [{"label": "def-a /project", "used": 86e12, "quota": 100e12, "files": 1.29e6, "fquota": 2e6},
                 {"label": "def-b /project", "used": 58e12, "quota": 100e12, "files": 445e3, "fquota": 500e3},
                 {"label": "def-a /nearline", "used": 19e12, "quota": 279e12, "files": 846, "fquota": 5000},
                 {"label": "me /home", "used": 5e9, "quota": 50e9, "files": 56e3, "fquota": 500e3},
                 {"label": "me /scratch", "used": 940e9, "quota": 19e12, "files": 9236, "fquota": 1e6}],
      "breakdown": {("project", "def-a"): {"me": {"disk": 20e9, "tape": 0.0, "files": 659}, "otheruser": {"disk": 27e12, "tape": 0.0, "files": 100}},
                    ("project", "def-b"): {"otheruser": {"disk": 16e12, "tape": 0.0, "files": 10}},
                    ("nearline", "def-a"): {"me": {"disk": 0.0, "tape": 22e12, "files": 24}, "otheruser": {"disk": 0.0, "tape": 65e12, "files": 99}}},
      "asof": "2026-11-25", "scans": {}}
MAINT = {"name": "fir-maint", "start": "2026-12-10T08:00:00", "end": "2026-12-11T20:00:00", "nodes": 900, "flags": "MAINT", "state": "INACTIVE"}
T = dt.date.today()
FS = [["def-a_cpu", "0.5", "0.6", "0.15", "0.3"], ["def-a_gpu", "0.5", "0.1", "0.41", "4.0"]]
ND = {"Regular CPU": [150000, 14000, 7000, 171000, 1000]}
HIST = [["1", "j", "COMPLETED", "00:10:00", "01:00:00", "4G", "0:0", "def-a_cpu", f"{T.isoformat()}T01:00:00", "otheruser"],
        ["2", "j", "TIMEOUT", "01:00:00", "01:00:00", "4G", "0:0", "def-a_cpu", f"{T.isoformat()}T02:00:00", "me"]]
USAGE = {"2026-10": {"otheruser": {"cpu": 40000.0, "gpu": 0.0}}, "2026-11": {"otheruser": {"cpu": 50000.0, "gpu": 24.0}, "me": {"cpu": 3600.0, "gpu": 0.0}}}
WAITS = [(T.isoformat(), 1800.0), ((T - dt.timedelta(days=1)).isoformat(), 7200.0)]
ARB = {"time": "2026-12-11 03:05", "asof": "2026-12-11", "stale": False, "project": {"id": "p1", "name": "def-example"},
       "quotas": {"vcpus": {"used": 8, "limit": 64}, "ram_mb": {"used": 12288, "limit": 245760}, "instances": {"used": 1, "limit": 20},
                  "gigabytes": {"used": 100, "limit": 10000}, "volumes": {"used": 1, "limit": 50}, "floating_ips": {"used": 1, "limit": 2}},
       "floating_ips": [{"address": "203.0.113.10", "attached": True}],
       "servers": [{"id": "s-web", "name": "gaig-web", "status": "ACTIVE", "flavor": "p8-12gb", "vcpus": 8, "ram_mb": 12288, "root_gb": 20,
                    "disk_gb": 100, "image": "Ubuntu-24.04", "private": ["192.168.1.5"], "floating": ["203.0.113.10"],
                    "created": "2025-03-04T10:11:12Z", "volumes": [{"name": "gaig-web-data", "size_gb": 100}]}]}


def boom(exc):
    def f(*a, **k):
        raise exc
    return f


def fake_lab(**over):
    """Patch every collector the Lab page uses; keyword overrides replace one of them (e.g. usage=lambda *a: 1/0)."""
    cache._ttl.clear()
    pats = {"storage": lambda: ST, "fairshare": lambda: FS, "nodes": lambda: ND, "recent": lambda d, a=None: HIST,
            "usage_by_month": lambda a: USAGE, "queue_wait": lambda a, d: WAITS,
            "efficiency": lambda d, a=None: EFF, "next_maintenance": lambda: MAINT, "nightly_stats_date": lambda: "2026-11-25",
            "queue_now": lambda a: {"jobs": 12, "gpu_jobs": 2, "cpus": 96, "gpus": 3, "pending": 4,
                                    "users": {"otheruser": {"running": 12, "cpus": 96, "gpus": 3, "pending": 4}}}}
    pats.update(over)
    ms = [mock.patch.object(cache, "storage", pats.pop("storage")), mock.patch.object(c, "USER", "me"),
          mock.patch.object(arbutus, "load", pats.pop("arbutus", lambda: ARB))]
    ms += [mock.patch.object(c, k, v) for k, v in pats.items()]
    return ms


class LabPageTests(unittest.TestCase):
    def run_lab(self, **over):
        self.addCleanup(cache._ttl.clear)
        ps = fake_lab(**over)
        for p in ps:
            p.start()
        try:
            return lab.build_lab(30)
        finally:
            for p in ps:
                p.stop()

    def test_lab_has_six_kpis_and_all_cards(self):
        kpis, grid, alerts, colors = self.run_lab()
        self.assertEqual(kpis.count('class="kpi"'), 6)
        for title in ("Space quota", "File-count quota",
                      "Storage by user · share of each quota",
                      "Files not yet on tape · 0 folders · 0 KiB",
                      "Compute hours per month by member · CPU and GPU", "Queue wait per week · hours · last 30 d",
                      "Fairshare · cluster cores now", "Running and pending now by member · cores", "Jobs finished per day · all members · last 30 d",
                      "Resource efficiency by member · last 30 d"):
            self.assertIn(title, grid, title)
        self.assertNotIn("Completed jobs by member", grid)
        self.assertNotIn("/nearline by state", grid)
        self.assertNotIn("Nightly stats · Alliance", grid)           # the Lab page has no separate nightly section any more
        self.assertLess(grid.index("def-a /project</text>"), grid.index("def-a /nearline</text>"))   # /project rows first
        self.assertNotIn(' wide"', grid)                                                              # no full-width cards
        self.assertIn('<div class="more"><p class="muted">Each bar is that filesystem', grid)        # detail only when enlarged
        self.assertIn("bin/firdash-refresh-stats</code>", grid.split('<div class="more">')[1])
        self.assertIn("of 90.9 TiB</text>", grid)                                                     # rows scaled to their quota
        self.assertLess(grid.index("Resource efficiency by member"), grid.index("Jobs finished per day"))
        self.assertIn('>CPU</text>', grid)                                                            # paired CPU / GPU columns
        self.assertIn('>GPU</text>', grid)
        self.assertNotIn("Problem jobs", grid)                       # the Lab page names nobody for failed jobs
        self.assertIn("otheruser: 96 cores · 3 GPU in 12 running jobs", grid)
        self.assertIn("def-a + def-b · 131.0 / 181.9 TiB", kpis)  # /project tiles add up every group
        files_tile = kpis.split("/project files</div>")[1].split("</div></div>")[0]
        self.assertIn("def-a + def-b · 1.74 / 2.50M", files_tile)
        self.assertIn("69%", files_tile)
        self.assertIn('text-anchor="middle">53,600</text>', grid)   # November total printed on top of its column
        self.assertIn("now · 12 running jobs", kpis)
        self.assertIn("now · 2 GPU jobs", kpis)
        self.assertIn('<b>96<span class="live"', kpis)                # pulse dot while jobs run
        scan = {"time": "2026-11-27 03:00", "group": "def-a", "files": 1, "bytes": 2**40, "unreadable": [],
                "states": {"On disk": {"files": 1, "bytes": 2**40}}, "users": {}, "pending": [["x", "me", "On disk", 1, 2**40]]}
        kpis, grid, alerts, colors = self.run_lab(storage=lambda: {**ST, "scans": {"def-a": scan}})
        self.assertIn("/nearline rows: disk + tape, our scan of 2026-11-27 03:00", grid)
        self.assertIn("Files not yet on tape · 1 folders · 1.0 TiB", grid)
        self.assertIn("2.0 h", kpis)                                  # median of [1800 s, 7200 s] picks index 1 -> 7200 s
        self.assertEqual(alerts, [])
        self.assertIn("otheruser", colors)
        for sec in ("Storage", "Compute", "Jobs", "Arbutus cloud"):
            self.assertIn(f'<h2 class="sec">{sec}</h2>', grid)

    def test_lab_arbutus_section(self):
        kpis, grid, alerts, colors = self.run_lab()
        self.assertEqual(kpis.count('class="kpi"'), 6)                                      # no new tile
        self.assertLess(grid.index("Jobs finished per day"), grid.index('<h2 class="sec">Arbutus cloud</h2>'))   # last section
        for title in ("Arbutus quotas · as of 2026-12-11 03:05", "Arbutus vCPUs and RAM by VM · as of 2026-12-11 03:05", "Arbutus VMs · 1 · as of 2026-12-11 03:05"):
            self.assertIn(f"<h3>{title}</h3>", grid, title)
        self.assertIn("gaig-web", grid)
        for title in ("Arbutus volumes", "Arbutus quota trend", "Arbutus ports open to the internet"):
            self.assertIn(f"<h3>{title}", grid, title)
        self.assertEqual(alerts, [])                                                        # cloud quotas never raise a Fir alert
        self.assertNotIn("gaig-web", colors)                                                # VM colours stay out of the member palette
        # missing file: one card that says so; stale file: the warning; broken reader: a 'no data' card, no exception
        kpis, grid, alerts, colors = self.run_lab(arbutus=lambda: None)
        self.assertIn("No data yet", grid)
        self.assertNotIn("Arbutus VMs", grid)
        kpis, grid, alerts, colors = self.run_lab(arbutus=lambda: dict(ARB, stale=True))
        self.assertIn("Arbutus quotas · as of 2026-12-11 03:05 ⚠ stale", grid)
        kpis, grid, alerts, colors = self.run_lab(arbutus=boom(OSError("disk gone")))
        self.assertIn("no data · OSError: disk gone", grid)
        self.assertIn("Space quota", grid)

    def test_lab_survives_a_failing_collector(self):
        kpis, grid, alerts, colors = self.run_lab(usage_by_month=boom(RuntimeError("sreport down")))
        self.assertIn("no data · RuntimeError: sreport down", grid)
        self.assertIn("Space quota", grid)
        self.assertEqual(kpis.count('class="kpi"'), 6)
        self.assertEqual(kpis.count("<b>—</b>"), 0)               # tiles no longer depend on the monthly report
        kpis, grid, alerts, colors = self.run_lab(queue_now=boom(RuntimeError("squeue down")))
        self.assertEqual(kpis.count("<b>—</b>"), 2)               # CPU and GPU tiles
        self.assertIn("no data", kpis)

    def test_lab_survives_fairshare_failure(self):
        calls = []
        rec = lambda *a: calls.append(a) or []
        kpis, grid, alerts, colors = self.run_lab(fairshare=boom(RuntimeError("sshare down")), recent=rec,
                                                  usage_by_month=rec, queue_wait=rec, queue_now=rec, efficiency=rec)
        self.assertEqual(calls, [])
        self.assertGreaterEqual(grid.count("no data · RuntimeError: no Slurm accounts"), 3)
        self.assertEqual(kpis.count("<b>—</b>"), 3)               # CPU, GPU, queue wait

    def test_lab_survives_storage_failure(self):
        kpis, grid, alerts, colors = self.run_lab(storage=boom(OSError("lfs hung")))
        self.assertIn("no data · OSError: lfs hung", grid)
        self.assertIn("Compute hours per month by member", grid)
        self.assertEqual(alerts, [])
        self.assertIn("no data", kpis.split("/project space</div>")[1].split("</div></div>")[0])

    def test_alert_at_95_percent(self):
        st = dict(ST, quotas=[dict(ST["quotas"][0], used=96e12)] + ST["quotas"][1:])
        kpis, grid, alerts, colors = self.run_lab(storage=lambda: st)
        self.assertEqual(alerts, ["def-a /project space 96%"])

    def test_waits_are_cached_for_the_storage_ttl(self):
        calls = []
        kpis, grid, alerts, colors = self.run_lab(queue_wait=lambda a, d: calls.append(1) or WAITS)
        self.assertEqual(len(calls), 1)
        self.assertIn(("wait", 30, ("def-a_cpu", "def-a_gpu")), cache._ttl)
        self.assertTrue(("usage", ("def-a_cpu", "def-a_gpu")) in cache._ttl)


JB = [["10", "run1", "RUNNING", "00:05:00", "01:00:00", "1", "4", "4G", "def-a_cpu", "fc1"],
      ["11", "pend1", "PENDING", "00:00:00", "01:00:00", "1", "4", "4G", "def-a_cpu", "(Priority)"]]
PEND = [["11", "pend1", "def-a_cpu", "4", "Priority", f"{(T + dt.timedelta(days=1)).isoformat()}T09:00:00"]]
MYHIST = [["2", "j", "TIMEOUT", "01:00:00", "01:00:00", "4G", "0:0", "def-a_cpu", f"{T.isoformat()}T02:00:00", "me"]]
EFF = [{"id": "2", "name": "j", "state": "TIMEOUT", "elapsed": 3600.0, "cpu": 1800.0, "cpus": 1, "req": 4 * 2**30, "rss": 2**30, "account": "def-a_cpu"}]


def fake_me(**over):
    cache._ttl.clear()
    pats = {"storage": lambda: ST, "jobs": lambda: JB, "recent": lambda d, a=None: MYHIST,
            "pending_start": lambda: PEND, "efficiency": lambda d: EFF, "nodes": lambda: ND,
            "next_maintenance": lambda: MAINT, "nightly_stats_date": lambda: "2026-11-25",
            "my_files_cached": lambda: {"time": "2026-11-25 15:00", "total": 90,
                                        "rows": [["def-a/A01/C01", 87, 5 * 2**30], ["def-a", 3, 1024]]}}
    pats.update(over)
    ms = [mock.patch.object(cache, "storage", pats.pop("storage")), mock.patch.object(c, "USER", "me")]
    ms += [mock.patch.object(c, k, v) for k, v in pats.items()]
    return ms


class MePageTests(unittest.TestCase):
    def run_me(self, **over):
        self.addCleanup(cache._ttl.clear)
        ps = fake_me(**over)
        for p in ps:
            p.start()
        try:
            return me.build_me(7)
        finally:
            for p in ps:
                p.stop()

    def test_me_kpis_and_cards(self):
        kpis, grid, alerts, colors = self.run_me()
        self.assertEqual(kpis.count('class="kpi"'), 5)
        self.assertIn("files unused for 60 days are purged", kpis)
        self.assertIn("1 · 1", kpis)                                   # running · pending
        self.assertIn("My files in /project", grid)
        self.assertIn("def-a/A01/C01", grid)
        self.assertIn("5 GiB", grid)
        self.assertIn("Scan now", grid)
        self.assertIn('<h2 class="sec">Storage</h2>', grid)
        self.assertIn('<h2 class="sec">Jobs</h2>', grid)
        for title in ("My /home and /scratch", "My share of group storage", "My jobs finished per day · last 7 d",
                      "My job efficiency · last 7 d · 1 jobs", "Pending jobs (1)", "Problem jobs, last 7 d (1)"):
            self.assertIn(title, grid, title)
        self.assertIn("raise --time", grid)
        self.assertIn("<details open>", grid)
        self.assertNotIn("otheruser", kpis + grid)                     # no other member's name
        self.assertIn("90 files I own · my scan of 2026-11-25 15:00", kpis)   # own scan beats the nightly stats
        self.assertIn("<b>5 GiB</b>", kpis)
        kpis2, grid2, *_ = self.run_me(my_files_cached=lambda: None)
        self.assertIn("def-a + def-b · 0.01% of the quotas · nightly stats", kpis2)
        self.assertNotIn("Nightly stats · Alliance", grid)
        self.assertLess(grid.index("My share of group storage"), grid.index("My files in /project"))
        self.assertEqual(alerts, [])

    def test_me_survives_failures(self):
        kpis, grid, alerts, colors = self.run_me(efficiency=boom(RuntimeError("sacct slow")))
        self.assertIn("no data · RuntimeError: sacct slow", grid)
        self.assertEqual(kpis.count('class="kpi"'), 5)
        kpis, grid, alerts, colors = self.run_me(recent=boom(RuntimeError("sacct down")))
        self.assertIn("no data · RuntimeError: sacct down", grid)     # problems fold shows the reason, not "(0)"
        self.assertRegex(kpis, r"My problem jobs.*?<b>—</b>")
        short = MYHIST + [["3", "x", "", "", "", "", "", "", "", ""], ["4", "x"]]
        kpis, grid, alerts, colors = self.run_me(recent=lambda d, a=None: short)
        self.assertRegex(kpis, r"My problem jobs.*?<b>1</b>")
        kpis, grid, alerts, colors = self.run_me(jobs=boom(RuntimeError("squeue down")))
        self.assertRegex(kpis, r"My jobs.*?<b>—</b>")
        kpis, grid, alerts, colors = self.run_me(pending_start=boom(RuntimeError("sprio down")))
        self.assertIn("no data · RuntimeError: sprio down", grid)
        self.assertIn("Pending jobs", grid)

    def test_me_storage_failure(self):
        kpis, grid, alerts, colors = self.run_me(storage=boom(OSError("lfs hung")))
        self.assertIn("no data · OSError: lfs hung", grid)
        self.assertEqual(kpis.count('class="kpi"'), 5)
        self.assertEqual(alerts, [])

    def test_jupyter_sessions_do_not_count_as_problem_jobs(self):
        jup = ["5", "spawner-jupyterhub", "TIMEOUT", "01:00:00", "01:00:00", "2G", "0:0", "def-a_cpu", f"{T.isoformat()}T03:00:00", "me"]
        kpis, grid, alerts, colors = self.run_me(recent=lambda d, a=None: MYHIST + [jup])
        self.assertRegex(kpis, r"My problem jobs.*?<b>1</b>")               # only the real TIMEOUT
        kpis, grid, alerts, colors = self.run_me(recent=lambda d, a=None: [jup])
        self.assertRegex(kpis, r'My problem jobs.*?class="kpi-b "><span[^>]*>[^<]*</span><b>0</b>')   # 0 and not red
        self.assertIn("Problem jobs, last 7 d (1)", grid)                   # still listed in the table
        self.assertIn("JupyterHub session reached its time limit", grid)

    def test_me_alert_on_own_quota(self):
        st = dict(ST, quotas=ST["quotas"][:3] + [dict(ST["quotas"][3], used=48e9)] + ST["quotas"][4:])
        kpis, grid, alerts, colors = self.run_me(storage=lambda: st)
        self.assertEqual(alerts, ["me /home space 96%"])


class ShellTests(unittest.TestCase):
    def _with(self, patches, fn):
        self.addCleanup(cache._ttl.clear)
        for p in patches:
            p.start()
        try:
            return fn()
        finally:
            for p in patches:
                p.stop()

    def test_build_defaults_and_tabs(self):
        html = self._with(fake_lab(), lambda: render.build({}))
        html7 = self._with(fake_lab(), lambda: render.build({"page": "lab", "days": "7"}))
        bad = self._with(fake_lab(), lambda: render.build({"page": "nonsense", "days": "999"}))
        self.assertIn("<title>Research Computing Dashboard · Lab</title>", html)
        self.assertIn('href="?page=lab&amp;days=7"', html)
        self.assertIn('href="?page=me&amp;days=7"', html)
        self.assertIn("last 7 d", html)
        self.assertIn("last 7 d", html7)
        self.assertIn("last 7 d", bad)                    # unknown page/days fall back to Lab / 7
        self.assertNotIn("Boards", html)
        self.assertIn("id='zoom'", html)                   # click-to-enlarge overlay script is present
        self.assertEqual(html.count("<script>"), 1)
        self.assertIn('<option value="7" selected>', html)
        self.assertIn('href="restart"', html)
        self.assertRegex(html, r"code [0-9a-f?]{1,7}<br>")                  # running code version in the footer
        self.assertIn("<h4>Fir status</h4>", html)
        self.assertIn('<dd class="warn">fir-maint · 2026-12-10 08:00 to 2026-12-11 20:00 · 900 nodes</dd>', html)
        self.assertIn("% of cores busy", html)
        self.assertIn("<dd class=\"\">2026-11-25</dd>", html)                 # nightly stats date
        self.assertIn('href="https://jupyterhub.fir.alliancecan.ca/hub/home"', html)
        self.assertIn("if(document.getElementById('zoom')){due=true;return;}", html)   # no reload while a chart is enlarged
        self.assertIn('<span class="s" title="now · 12 running jobs">now · 12 running jobs</span>', html)  # full text as tooltip
        self.assertIn("Queue wait per day · hours · last 7 d", html7)

    def test_static_me_page(self):
        html = self._with(fake_me(), lambda: render.build({"page": "me", "static": "1"}))
        self.assertIn("<title>Research Computing Dashboard · Me</title>", html)
        self.assertIn("static snapshot", html)
        self.assertNotIn("<select", html)
        self.assertIn("last 7 d", html)
        self.assertNotIn("Scan now", html)                         # no button in a static snapshot
        self.assertNotIn('href="restart"', html)

    def test_scan_states_and_start_scan(self):
        from firdash import server
        self.addCleanup(cache._ttl.clear)
        self.addCleanup(server._cache.clear)
        html = self._with(fake_me(my_files_cached=lambda: None), lambda: render.build({"page": "me"}))
        self.assertIn("Not scanned yet", html)
        c.SCAN.set()
        try:
            html = self._with(fake_me(), lambda: render.build({"page": "me"}))
        finally:
            c.SCAN.clear()
        self.assertIn("Scanning /project", html)
        self.assertNotIn("Scan now", html)
        server._cache[("me", 7)] = (time.time(), "old")
        ran = threading.Event()
        with mock.patch.object(c, "scan_my_files", lambda groups: ran.set()), mock.patch.object(c, "groups", lambda: ["g"]):
            self.assertTrue(server.start_scan())
            self.assertTrue(ran.wait(5))
        self.assertNotIn(("me", 7), server._cache)

    def test_hatch_patterns_are_unique(self):
        html = self._with(fake_lab(), lambda: render.build({}))
        ids = re.findall(r'<pattern id="(h[0-9a-f]+)"', html)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(ids)


    def test_reexec_restarts_the_same_module_with_the_same_arguments(self):
        from firdash import server
        with mock.patch.object(server.os, "execv") as ex, mock.patch.object(server.sys, "argv", ["x/__main__.py", "--socket", "/tmp/s"]):
            server.reexec()
        ex.assert_called_once_with(server.sys.executable, [server.sys.executable, "-m", "firdash", "--socket", "/tmp/s"])

    def test_refresh_all_rebuilds_every_cached_page(self):
        from firdash import server
        self.addCleanup(server._cache.clear)
        server._cache.clear()
        built = []
        with mock.patch.object(server, "build", side_effect=lambda params: built.append(params["page"]) or "<html>"):
            server.page("page=lab")
            server.page("page=me")
            server.refresh_all()
            for _ in range(50):
                if len(built) == 4:
                    break
                time.sleep(0.02)
        self.assertEqual(sorted(built), ["lab", "lab", "me", "me"])

    def test_server_page_cache_is_keyed_on_normalised_params(self):
        from firdash import server
        self.addCleanup(server._cache.clear)
        server._cache.clear()
        with mock.patch.object(server, "build", side_effect=lambda params: repr(sorted(params.items()))) as b:
            self.assertIn("Building the Lab page", server.page(""))          # cold: a "building" page, never a wait
            for _ in range(50):
                if ("lab", 7) in server._cache:
                    break
                time.sleep(0.02)
            first = server.page("")
            self.assertEqual(server.page("page=lab&days=7&junk=1"), first)
            self.assertEqual(server.page("page=nonsense&days=999"), first)
            server.page("page=me")
            for _ in range(50):
                if ("me", 7) in server._cache:
                    break
                time.sleep(0.02)
        self.assertEqual(b.call_count, 2)
        self.assertEqual(set(server._cache), {("lab", 7), ("me", 7)})

    def test_server_serves_stale_page_and_refreshes_in_background(self):
        import threading
        from firdash import server
        self.addCleanup(server._cache.clear)
        server._cache.clear()
        built = []
        done = threading.Event()

        def fake_build(params):
            built.append(params["page"])
            done.set()
            return f"<html>{params['page']} {len(built)}</html>"

        with mock.patch.object(server, "build", side_effect=fake_build):
            self.assertIn("Building the Lab page", server.page("page=lab"))   # cold: building page, build in background
            self.assertTrue(done.wait(5))
            for _ in range(50):
                if ("lab", 7) in server._cache:
                    break
                time.sleep(0.02)
            first = server.page("page=lab")
            self.assertEqual(first, "<html>lab 1</html>")
            server._cache[("lab", 7)] = (0, first)               # make it stale
            done.clear()
            self.assertEqual(server.page("page=lab"), first)      # stale copy served at once
            self.assertTrue(done.wait(5))                         # ...and rebuilt in the background
            for _ in range(50):
                if server._cache[("lab", 7)][1] == "<html>lab 2</html>":
                    break
                time.sleep(0.02)
        self.assertEqual(server._cache[("lab", 7)][1], "<html>lab 2</html>")
        self.assertEqual(built, ["lab", "lab"])

    def test_tick_refreshes_arbutus_before_the_pages(self):
        from firdash import server
        order = []
        with mock.patch.object(server.arbutus, "auto_refresh", lambda: order.append("arbutus")), \
                mock.patch.object(server, "refresh_all", lambda: order.append("pages")):
            server.tick()
        self.assertEqual(order, ["arbutus", "pages"])

    def test_warm_builds_both_default_pages(self):
        from firdash import server
        self.addCleanup(server._cache.clear)
        server._cache.clear()
        with mock.patch.object(server, "build", side_effect=lambda params: params["page"]):
            server.warm()
            for _ in range(100):
                if set(server._cache) == {("lab", 7), ("me", 7)}:
                    break
                time.sleep(0.02)
        self.assertEqual(set(server._cache), {("lab", 7), ("me", 7)})


if __name__ == "__main__":
    unittest.main()
