import datetime as dt
import unittest
from unittest import mock

from firdash import panels as p
from firdash.charts import SERIES, OTHER


SCAN = {"time": "2026-11-27 03:00", "group": "def-a", "files": 4, "bytes": 4 * 2**40,
        "states": {"On disk": {"files": 1, "bytes": 2**40}, "Archiving in progress": {"files": 0, "bytes": 0},
                   "On disk and tape": {"files": 1, "bytes": 2**40}, "Modified, will be archived again": {"files": 0, "bytes": 0},
                   "On tape": {"files": 2, "bytes": 2 * 2**40}},
        "users": {}, "pending": [["kanj241/raw", "me", "On disk", 1, 2**40]], "unreadable": ["yaw"]}


class NearlineScanPanelTests(unittest.TestCase):
    def test_state_chart_shows_shares_and_unreadable_folders(self):
        html = p.nearline_state_chart({"def-a": SCAN, "def-b": None}, ["def-a", "def-b"], {"def-a": 5 * 2**40})
        self.assertIn("On tape: 2.0 TiB · 2 files · 50%", html)
        self.assertIn("<td>25.0%</td>", html)
        self.assertIn("def-a: yaw · nightly stats list 5.0 TiB, this scan sees 4.0 TiB (80%)", html)
        self.assertIn("No nearline scan yet", p.nearline_state_chart({"def-a": None}, ["def-a"]))
        self.assertIn("bin/firdash-refresh-stats</code>", html)                     # the refresh command is on the card

    def test_nearline_note_ties_scan_to_quota(self):
        q = [{"label": "def-a /nearline", "used": 2.5 * 2**40, "quota": 279 * 2**40, "files": 4, "fquota": 5000}]
        html = p.nearline_note({"def-a": SCAN}, q, ["def-a"])
        self.assertIn("def-a: on disk 2.0 TiB (solid) + on tape 2.0 TiB (hatched) = 4.0 TiB", html)
        self.assertIn("reads 2.5 TiB, the 512 GiB difference sits in folders the scan cannot enter", html)
        self.assertEqual(p.nearline_note({"def-a": None}, q, ["def-a"]), "")

    def test_pending_table_lists_folders_biggest_first(self):
        n, total, html = p.pending_tape_table({"def-a": SCAN}, ["def-a"])
        self.assertEqual((n, total), (1, 2**40))
        self.assertIn("<td>def-a/kanj241/raw</td><td>me</td><td>On disk</td><td>1</td><td>1.0 TiB</td>", html)


class ChartTests(unittest.TestCase):
    def test_usage_month_chart_stacks_members_and_other(self):
        usage = {"2026-10": {"a": {"cpu": 10, "gpu": 0}, "b": {"cpu": 5, "gpu": 1}},
                 "2026-11": {"a": {"cpu": 20, "gpu": 0}}}
        html = p.usage_month_chart(usage, "cpu", {"a": SERIES[0]})
        self.assertIn("Oct 2026", html)
        self.assertIn("Nov 2026", html)
        self.assertIn("a: 20", html)
        self.assertIn("other: 5", html)   # b has no colour, so it is folded into "other"
        self.assertIn("other: 0", html)   # ... which still has a November value
        self.assertNotIn("b:", html)
        self.assertEqual(p.usage_month_chart({}, "gpu", {}), '<p class="muted">No usage recorded in this period.</p>')

    def test_queue_wait_chart_buckets_weeks(self):
        import datetime as dt
        today = dt.date.today()
        waits = [((today - dt.timedelta(days=d)).isoformat(), 3600.0 * (1 + d)) for d in range(0, 14)]
        html = p.queue_wait_chart(waits, 14)
        self.assertIn("median", html)
        self.assertIn("90th", html)
        self.assertEqual(html.count("<polyline"), 2)
        self.assertIn("median: 4.0", html)    # newest week waits 1..7 h, upper nearest-rank median
        self.assertIn("median: 11.0", html)   # older week waits 8..14 h
        self.assertEqual(html.count("wk to"), 4)  # 2 labels, 2 tooltips

    def test_queue_wait_chart_daily_for_short_windows(self):
        import datetime as dt
        today = dt.date.today()
        waits = [((today - dt.timedelta(days=d)).isoformat(), 3600.0 * (1 + d)) for d in range(0, 7)]
        html = p.queue_wait_chart(waits, 7)
        self.assertEqual(html.count("<circle"), 14)                       # 7 daily points per series
        self.assertNotIn("wk to", html)
        self.assertIn("median: 1.0", html)                                # today's bucket
        self.assertIn("median: 7.0", html)                                # 6 days ago
        self.assertIn("bucketed by start day", html)

    def test_queue_wait_chart_empty_week_shows_zero(self):
        import datetime as dt
        today = dt.date.today()
        waits = [((today - dt.timedelta(days=d)).isoformat(), 3600.0) for d in range(0, 3)]
        html = p.queue_wait_chart(waits, 14)
        self.assertIn("median: 0.0", html)
        self.assertIn("a week with no started jobs shows 0", html)

    def test_member_chart_counts_completed_only(self):
        hist = [["1", "x", "COMPLETED", "", "", "", "", "", "2026-11-01T00:00:00", "a"],
                ["2", "x", "FAILED", "", "", "", "", "", "2026-11-01T00:00:00", "a"],
                ["3", "x", "CANCELLED by 1", "", "", "", "", "", "2026-11-01T00:00:00", "b"],
                ["4", "x", "COMPLETED", "", "", "", "", "", "2026-11-01T00:00:00", "b"]]
        html = p.member_chart(hist)
        self.assertIn("a: 1 completed", html)
        self.assertIn("b: 1 completed", html)
        self.assertNotIn("problems", html)
        self.assertNotIn("FAILED", html)

    def test_cancelled_is_not_a_problem_and_sessions_are_dropped(self):
        rows = [["3", "x", "CANCELLED by 1", "", "", "", "", "", "2026-11-01T00:00:00", "b"],
                ["4", p.JUPYTER_JOB, "TIMEOUT", "", "", "", "", "", "2026-11-01T00:00:00", "b"],
                ["5", "x", "TIMEOUT", "", "", "", "", "", "2026-11-01T00:00:00", "b"]]
        self.assertEqual([r[0] for r in p.problems(rows)], ["4", "5"])
        self.assertEqual([r[0] for r in p.without_sessions(rows)], ["3", "5"])

    def test_queue_now_chart_lists_members_by_cores(self):
        q = {"users": {"a": {"running": 2, "cpus": 8, "gpus": 1, "pending": 0}, "b": {"running": 1, "cpus": 32, "gpus": 0, "pending": 3}}}
        html = p.queue_now_chart(q)
        self.assertLess(html.index(">b<"), html.index(">a<"))
        self.assertIn("b: 32 cores in 1 running jobs", html)
        self.assertIn("a: 8 cores · 1 GPU in 2 running jobs", html)
        self.assertIn("3 pending", html)
        self.assertIn("No running or pending jobs", p.queue_now_chart({"users": {}}))

    def test_my_share_chart_reads_own_user(self):
        with mock.patch.object(p.c, "USER", "me"):
            bd = {("project", "g1"): {"me": {"disk": 2**40, "tape": 0.0, "files": 3}, "x": {"disk": 5 * 2**40, "tape": 0.0, "files": 1}},
                  ("nearline", "g1"): {"x": {"disk": 0.0, "tape": 2**40, "files": 1}}}
            quotas = [{"label": "g1 /project", "used": 6 * 2**40, "quota": 10 * 2**40, "files": 4, "fquota": 100},
                      {"label": "g1 /nearline", "used": 2**40, "quota": 20 * 2**40, "files": 1, "fquota": 100}]
            html = p.my_share_chart(bd, quotas)
        self.assertIn("me: 1.0 TiB of 10.0 TiB (10.00%)", html)
        self.assertIn("3 files", html)
        self.assertIn("g1 /nearline", html)
        self.assertNotIn("x:", html)

    def test_problems_table_hints(self):
        bad = [["7", "job", "TIMEOUT", "01:00:00", "01:00:00", "4G", "0:0", "acct", "2026-11-01T01:00:00", "u"]]
        html = p.problems_table(bad)
        self.assertIn("raise --time", html)
        self.assertNotIn("<th>User</th>", html)
        self.assertIn("<th>User</th>", p.problems_table(bad, with_user=True))

    def test_hours_text(self):
        self.assertEqual(p.hours_text(0.25), "15 min")
        self.assertEqual(p.hours_text(3.26), "3.3 h")
        self.assertEqual(p.hours_text(72), "3.0 d")


class WindowTests(unittest.TestCase):
    def test_in_window_drops_old_and_future(self):
        t = p.dt.date.today()
        w = [((t - p.dt.timedelta(days=n)).isoformat(), 1.0) for n in (-1, 0, 29, 30)]
        self.assertEqual([x[0] for x in p.in_window(w, 30)], [w[1][0], w[2][0]])


class SafetyTests(unittest.TestCase):
    def test_safe_turns_exception_into_card(self):
        html = p.safe("Space quota", lambda: 1 / 0)
        self.assertIn("Space quota", html)
        self.assertIn("no data", html)
        self.assertIn("ZeroDivisionError", html)
        self.assertEqual(p.safe("t", lambda: "<b>ok</b>"), "<b>ok</b>")

    def test_gather_keeps_exceptions(self):
        d = p.gather({"a": lambda: 1, "b": lambda: 1 / 0})
        self.assertEqual(d["a"], 1)
        self.assertIsInstance(d["b"], ZeroDivisionError)
        with self.assertRaises(ZeroDivisionError):
            p.val(d, "b")
        self.assertEqual(p.val(d, "a"), 1)
        self.assertIsNone(p.ok(d, "b"))

    def test_extend_colors_keeps_existing(self):
        got = p.extend_colors({"a": SERIES[3]}, ["a", "b"])
        self.assertEqual(got["a"], SERIES[3])
        self.assertEqual(got["b"], SERIES[0])                 # first unused colour
        full = p.extend_colors({f"u{i}": col for i, col in enumerate(SERIES)}, ["new"])
        self.assertNotIn("new", full)                          # capped at len(SERIES)

    def test_user_colors_caps_at_series_length(self):
        bd = {("project", "def-a"): {f"u{i}": {"disk": float(i + 1), "tape": 0.0, "files": 1} for i in range(11)}}
        bd[("project", "def-a")][p.c.USER] = {"disk": 0.5, "tape": 0.0, "files": 1}
        got = p.user_colors(bd)
        self.assertEqual(len(got), 8)
        self.assertEqual(list(got)[0], p.c.USER)
        self.assertEqual(len(set(got.values())), 8)
        self.assertEqual(list(got)[1], "u10")                   # then by total storage

    def test_jupyter_hint(self):
        row = ["1", "spawner-jupyterhub", "TIMEOUT", "01:00:00", "01:00:00", "4G", "0:0", "a", "2026-11-25T01:00:00", "me"]
        self.assertIn("JupyterHub session reached its time limit", p.problems_table([row]))


class CacheTests(unittest.TestCase):
    def test_cached_calls_once_within_ttl(self):
        from firdash import cache
        n = []
        f = lambda: n.append(1) or len(n)
        cache._ttl.clear()
        self.addCleanup(cache._ttl.clear)
        self.assertEqual(cache.cached("k", 60, f), 1)
        self.assertEqual(cache.cached("k", 60, f), 1)
        self.assertEqual(len(n), 1)

    def test_cached_is_single_flight(self):
        import threading
        import time
        from firdash import cache
        cache._ttl.clear()
        self.addCleanup(cache._ttl.clear)
        calls = []

        def slow():
            calls.append(1)
            time.sleep(0.2)
            return "v"
        got = []
        ts = [threading.Thread(target=lambda: got.append(cache.cached("cold", 60, slow))) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(len(calls), 1)
        self.assertEqual(got, ["v", "v"])

    def test_cached_drops_expired_entries_on_write(self):
        from firdash import cache
        cache._ttl.clear()
        self.addCleanup(cache._ttl.clear)
        cache._ttl["old"] = (0.0, "stale")
        cache.cached("new", 60, lambda: 1)
        self.assertNotIn("old", cache._ttl)

    def test_cached_does_not_store_exceptions(self):
        from firdash import cache
        cache._ttl.clear()
        self.addCleanup(cache._ttl.clear)
        calls = []

        def flaky():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("first call fails")
            return "ok"

        with self.assertRaises(RuntimeError):
            cache.cached("flaky", 60, flaky)
        self.assertEqual(cache.cached("flaky", 60, flaky), "ok")
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()


class LagNoteTests(unittest.TestCase):
    def test_stats_lag_note_compares_robinhood_with_quota(self):
        bd = {("project", "g"): {"a": {"disk": 2 * 2**40, "tape": 0.0, "files": 2_000_000}}}
        quotas = [{"label": "g /project", "used": 1.5 * 2**40, "quota": 10 * 2**40, "files": 1_300_000, "fquota": 2e6}]
        html = p.stats_lag_note(bd, quotas, "project")
        self.assertIn("g: by-user stats 2.0 TiB / 2.00M files vs live quota 1.5 TiB / 1.30M files", html)
        self.assertEqual(p.stats_lag_note(bd, quotas, "nearline"), "")


class OwnFolderTests(unittest.TestCase):
    DATA = {"time": "2026-12-02 09:00", "total": 30,
            "rows": [["def-a/me", 2, 2**30], ["def-a/me/data", 20, int(1.5 * 2**40)], ["def-a/A01_repo/x", 5, 5 * 2**30],
                     ["def-b/me", 3, 2**20]]}

    def test_bar_per_group_against_the_1_tib_rule(self):
        with mock.patch.object(p.c, "USER", "me"):
            html = p.own_folder_chart(self.DATA, ["def-a", "def-b", "def-c"], has_folder=lambda g: False)
            empty = p.own_folder_chart({"rows": []}, ["def-a", "def-b"], has_folder=lambda g: g == "def-a")
        self.assertIn("def-a/me: 0 KiB of 1.0 TiB (0%), 0 files", empty)   # an empty own folder still gets its bar
        self.assertNotIn("def-b", empty)
        self.assertIn("def-a/me: 1.5 TiB of 1.0 TiB (150%), 22 files", html)
        self.assertIn("⚠ 1.5 TiB", html)
        self.assertIn("def-b/me: 1.0 MiB of 1.0 TiB (0%), 3 files", html)
        self.assertNotIn("def-c", html)
        self.assertNotIn("A01_repo", html)
        self.assertIn('class="ref"', html)

    def test_sizes_not_measured_shows_count_only(self):
        data = {**self.DATA, "rows": [["def-a/me", 200000, None]]}
        with mock.patch.object(p.c, "USER", "me"):
            html = p.own_folder_chart(data, ["def-a"])
            self.assertIn("200K files", html)
            self.assertIn("size not measured", html)
            self.assertEqual(p.own_folder_chart({"rows": []}, ["def-a"], has_folder=lambda g: False), "")
            card = p.my_files_card(self.DATA, False, True, ["def-a"])
        self.assertIn("my own folder · lab rule 1 TiB each", card)
        self.assertIn("<td>def-a/me/data</td>", card)



ARB = {"time": "2026-12-11 03:05", "asof": "2026-12-11", "stale": False, "project": {"id": "p1", "name": "def-example"},
       "quotas": {"vcpus": {"used": 40, "limit": 64}, "ram_mb": {"used": 102400, "limit": 245760}, "instances": {"used": 3, "limit": 20},
                  "gigabytes": {"used": 1140, "limit": 10000}, "volumes": {"used": 4, "limit": 50}, "floating_ips": {"used": 2, "limit": 2}},
       "floating_ips": [{"address": "203.0.113.10", "attached": True}, {"address": "203.0.113.11", "attached": False}],
       "servers": [{"id": "s-db", "name": "gaig-db", "status": "SHUTOFF", "flavor": "c16-90gb-392", "vcpus": 16, "ram_mb": 92160, "root_gb": 0,
                    "disk_gb": 1040, "image": "Rocky-9", "private": ["192.168.1.6"], "floating": [], "created": "2026-11-20T08:00:00Z",
                    "volumes": [{"name": "gaig-db-root", "size_gb": 40}, {"name": "gaig-db-data", "size_gb": 1000}]},
                   {"id": "s-web", "name": "gaig-web", "status": "ACTIVE", "flavor": "p8-12gb", "vcpus": 8, "ram_mb": 12288, "root_gb": 20,
                    "disk_gb": 100, "image": "Ubuntu-24.04", "private": ["192.168.1.5"], "floating": ["203.0.113.10"], "created": "2025-03-04T10:11:12Z",
                    "volumes": [{"name": "gaig-web-data", "size_gb": 100}]},
                   {"id": "s-old", "name": "gaig-old", "status": "ERROR", "flavor": "p8-12gb", "vcpus": 8, "ram_mb": 12288, "root_gb": 20,
                    "disk_gb": 0, "image": "(deleted image)", "private": [], "floating": [], "created": "2026-12-10T20:00:00Z", "volumes": []}]}
NOW = dt.datetime(2026, 12, 11, 9, 0, tzinfo=dt.timezone.utc)


class ArbutusPanelTests(unittest.TestCase):
    def test_quota_chart_rows_and_95_line(self):
        html = p.arbutus_quota_chart(ARB)
        for lab_ in ("vCPUs", "RAM", "Volume space", "Instances", "Floating IPs"):
            self.assertIn(f'text-anchor="end">{lab_}</text>', html)
        self.assertIn('<tspan class="strong">62%</tspan>  40 / 64</text>', html)
        self.assertIn('<tspan class="strong">42%</tspan>  100 / 240 GiB</text>', html)
        self.assertIn('<tspan class="strong">⚠ 100%</tspan>  2 / 2</text>', html)
        self.assertIn('class="ref"', html)
        self.assertEqual(html.count(f'fill="{p.CRIT}"'), 1)      # only the floating IPs are at 95 %+

    def test_quota_chart_unlimited(self):
        d = dict(ARB, quotas=dict(ARB["quotas"], vcpus={"used": 40, "limit": -1}))
        html = p.arbutus_quota_chart(d)
        self.assertIn('<tspan class="strong">40</tspan>  no limit', html)

    def test_alloc_chart_stacks_vms_scaled_to_quota_and_hatches_stopped_ones(self):
        html = p.arbutus_alloc_chart(ARB)
        self.assertIn('<tspan class="strong">32</tspan> of 64</text>', html)                 # vCPUs row: 16 + 8 + 8 of the quota
        self.assertIn('<tspan class="strong">114 GiB</tspan> of 240 GiB</text>', html)
        self.assertIn("gaig-db: 16 · c16-90gb-392 · SHUTOFF", html)
        self.assertIn("url(#h", html)                                                       # SHUTOFF and ERROR hatched
        self.assertEqual(html.count("url(#h"), 4)                                            # two VMs x two rows
        self.assertNotIn('class="sub"', html)                                               # names only in the legend
        self.assertIn("not running (still holds the quota)", html)
        self.assertLess(html.index("gaig-db</span>"), html.index("gaig-web</span>"))        # legend in the saved order

    def test_vm_table_highlights_and_age(self):
        html = p.arbutus_vm_table(ARB, NOW)
        self.assertEqual(html.count('<tr class="warn">'), 1)
        self.assertEqual(html.count('<tr class="crit">'), 1)
        self.assertEqual(html.count('<tr class="">'), 1)
        self.assertIn('<td title="image: Ubuntu-24.04">gaig-web</td>', html)
        self.assertIn("<td>shutoff</td>", html)
        self.assertIn('<td title="8 vCPUs · 12.0 GiB RAM">p8-12gb</td>', html)
        self.assertNotIn("<th>vCPU</th>", html)
        self.assertNotIn("<th>Disk</th>", html)
        self.assertIn('<td title="private: 192.168.1.5">203.0.113.10</td>', html)
        self.assertIn("<td>—</td>", html)
        self.assertIn('<td title="2026-12-10T20:00:00Z">13 h</td>', html)
        self.assertIn('<td title="2026-11-20T08:00:00Z">21 d</td>', html)
        self.assertIn('<td title="2025-03-04T10:11:12Z">1.8 y</td>', html)

    def test_age_text(self):
        self.assertEqual(p.age_text("", NOW), "")
        self.assertEqual(p.age_text("garbage", NOW), "")
        self.assertEqual(p.age_text("2026-12-11T08:00:00Z", NOW), "1 h")
        self.assertEqual(p.age_text("2026-12-11T10:00:00Z", NOW), "0 h")                # clock skew is not negative

    def test_cards(self):
        cards = p.arbutus_cards(ARB, NOW)
        self.assertEqual(len(cards), 6)
        self.assertIn("<h3>Arbutus quotas</h3>", cards[0])
        self.assertIn("Project def-example · collected 2026-12-11 03:05 · 1 floating IP not attached to any VM.", cards[0])
        self.assertNotIn("Stale", cards[0])
        self.assertIn("Nobody needs to run anything", cards[0])
        self.assertIn("<h3>Arbutus vCPUs and RAM by VM</h3>", cards[1])
        self.assertIn("<h3>Arbutus VMs · 3</h3>", cards[2])
        self.assertIn("Owners are not visible", cards[2])

    def test_cards_stale_and_missing(self):
        cards = p.arbutus_cards(dict(ARB, stale=True), NOW)
        self.assertIn("<h3>Arbutus quotas · ⚠ stale</h3>", cards[0])
        self.assertIn("⚠ Stale: the saved file is more than 2 days old.", cards[0])
        cards = p.arbutus_cards(None)
        self.assertEqual(len(cards), 1)
        self.assertIn("No data yet", cards[0])

    def test_cards_survive_a_broken_file(self):
        cards = p.arbutus_cards({"time": "2026-12-11 03:05", "servers": [{"id": "x"}], "quotas": "junk"}, NOW)
        self.assertEqual(len(cards), 6)
        self.assertIn("no data · ", "".join(cards))


ARB2 = dict(ARB, credential={"name": "arbutus_dashboard", "expires_at": "2026-12-20T00:00:00.000000"},
            volumes=[{"name": "gaig-db-data", "size_gb": 1000, "status": "in-use", "bootable": False, "created": "2026-11-20T10:00:00.000000", "servers": ["gaig-db"]},
                     {"name": "spare", "size_gb": 60, "status": "available", "bootable": False, "created": "2026-06-01T10:00:00.000000", "servers": []},
                     {"name": "gaig-db-root", "size_gb": 40, "status": "in-use", "bootable": True, "created": "2026-11-20T10:00:00.000000", "servers": ["gaig-db"]}],
            servers=[dict(ARB["servers"][0], open=["all ports"]), dict(ARB["servers"][1], open=["icmp", "tcp 22", "tcp 443", "tcp 8000-8100"]),
                     dict(ARB["servers"][2], open=[])],
            history=[{"d": f"2026-12-{d:02d}", "q": {"vcpus": [20, 25], "ram_mb": [100, 200], "gigabytes": [9000 + 50 * (d - 1), 10000],
                                                     "instances": [4, 5], "floating_ips": [2, 2]}} for d in range(1, 12)])


class ArbutusExtraTests(unittest.TestCase):
    def test_volume_table_flags_unattached(self):
        html = p.arbutus_volume_table(ARB2, NOW)
        self.assertEqual(html.count('<tr class="warn">'), 1)
        self.assertIn('<tr class="warn"><td>spare</td><td>60 GB</td><td>not attached</td><td>available</td>', html)
        self.assertIn("<td>gaig-db-root (system disk)</td><td>40 GB</td><td>gaig-db</td>", html)
        auto = dict(ARB2, volumes=[{"name": "", "id": "c9009ba4-xyz", "image": "Ubuntu-24.04", "size_gb": 20, "status": "available", "bootable": True, "created": "", "servers": []},
                                   {"name": "", "id": "c9887f14-xyz", "image": "Ubuntu-24.04", "size_gb": 20, "status": "in-use", "bootable": True, "created": "", "servers": ["vm"]},
                                   {"name": "", "id": "abcdef12-xyz", "image": "", "size_gb": 5, "status": "in-use", "bootable": False, "created": "", "servers": ["vm"]}])
        html2 = p.arbutus_volume_table(auto, NOW)
        self.assertIn("<td>system disk · Ubuntu-24.04 · its VM is gone</td><td>20 GB</td><td>not attached</td>", html2)
        self.assertIn("<td>system disk · Ubuntu-24.04</td><td>20 GB</td><td>vm</td>", html2)
        self.assertIn("<td>no name · abcdef12</td>", html2)
        self.assertIn("1 volume attached to no VM, 60 GB of the quota", html)
        self.assertIn("no volume list yet", p.arbutus_volume_table(ARB, NOW))            # a copy from before this change

    def test_ports_table(self):
        html = p.arbutus_ports_table(ARB2)
        self.assertLess(html.index("gaig-web"), html.index("gaig-db"))                    # public VMs first
        self.assertIn('<tr class="warn"><td>gaig-web</td><td>203.0.113.10</td><td>icmp, tcp 22, tcp 443, tcp 8000-8100</td>', html)
        self.assertIn('<tr class=""><td>gaig-db</td><td>none</td><td>all ports</td>', html)
        self.assertNotIn("not reachable", html)
        self.assertIn("<td>nothing</td>", html)
        self.assertIn("no security-group rules", p.arbutus_ports_table(ARB))

    def test_trend_chart_and_forecast(self):
        html = p.arbutus_trend_chart(ARB2)
        self.assertIn("<polyline", html)
        self.assertIn("Volume space 95", html)                                            # last value at the line end
        self.assertIn("Volume space grew 50 GB a day over 10 days: full in about 10 days at that rate.", html)
        self.assertIn("needs two days for a line. Recording started 2026-12-01.", p.arbutus_trend_chart(dict(ARB2, history=ARB2["history"][:1])))
        flat = dict(ARB2, history=[dict(h, q=dict(h["q"], gigabytes=[9000, 10000])) for h in ARB2["history"]])
        self.assertIn("did not grow", p.arbutus_trend_chart(flat))

    def test_credential_note(self):
        self.assertEqual(p.credential_note(ARB2, NOW), ("credential expires in 9 d (2026-12-20)", "warn"))
        far = dict(ARB2, credential={"expires_at": "2027-06-30T00:00:00.000000"})
        self.assertEqual(p.credential_note(far, NOW), ("credential expires in 201 d (2027-06-30)", ""))
        gone = dict(ARB2, credential={"expires_at": "2026-12-01T00:00:00Z"})
        self.assertEqual(p.credential_note(gone, NOW), ("credential expired 2026-12-01: create a new one", "bad"))
        self.assertEqual(p.credential_note(dict(ARB2, credential={"expires_at": None}), NOW)[0], "credential never expires")
        self.assertEqual(p.credential_note(ARB, NOW), ("", ""))
        self.assertEqual(p.credential_note(None), ("", ""))
        self.assertIn("credential expires in 9 d (2026-12-20).", p.arbutus_cards(ARB2, NOW)[0])

    def test_cards_without_the_trend(self):
        titles = "".join(p.arbutus_cards(ARB2, NOW))
        for t in ("Arbutus volumes · 3", "Arbutus ports open to the internet"):
            self.assertIn(f"<h3>{t}", titles)
        self.assertNotIn("Arbutus quota trend", titles)
        self.assertNotIn("no data · ", titles)


class ArbutusUsageTests(unittest.TestCase):
    U = {"s-web": {"uuid": "s-web", "ts": NOW.timestamp() - 120, "cores": 8, "cpu_pct": 12.5, "load1": 0.4, "mem_used_mb": 3072, "mem_total_mb": 12288,
                   "disks": [{"mount": "/", "used_gb": 14.0, "total_gb": 96.0}, {"mount": "/mnt/data", "used_gb": 2900.0, "total_gb": 3000.0}],
                   "gpus": [{"util": 80.0, "mem_used_mb": 4096, "mem_total_mb": 8192}]},
         "s-db": {"uuid": "s-db", "ts": NOW.timestamp() - 7200, "cores": 16, "cpu_pct": 1.0, "load1": 0, "mem_used_mb": 1, "mem_total_mb": 2, "disks": [], "gpus": []}}

    def test_usage_rows_and_missing_vms(self):
        html = p.arbutus_usage_chart(dict(ARB, usage=self.U), NOW)
        self.assertIn('<tspan class="strong">12%</tspan>  of 8 cores · load 0.4</text>', html)
        self.assertIn('<tspan class="strong">25%</tspan>  3.0 / 12.0 GiB</text>', html)
        self.assertIn('<tspan class="strong">97%</tspan>  2,900 / 3,000 GiB</text>', html)
        self.assertIn(f'fill="{p.CRIT}"', html)                                         # the 97 % disk
        self.assertIn('text-anchor="end">GPU 0</text>', html)
        self.assertEqual(html.count("gaig-web</div>"), 1)                                # the VM name once, as a heading
        self.assertIn('text-anchor="end">Disk /mnt/data</text>', html)
        self.assertIn("No reporter on: gaig-db, gaig-old.", html)                       # gaig-db's sample is 2 h old
        self.assertIn("No VM reports its own usage yet", p.arbutus_usage_chart(ARB, NOW))
        first = dict(ARB, usage={"s-web": dict(self.U["s-web"], cpu_pct=None)})
        self.assertIn("first sample", p.arbutus_usage_chart(first, NOW))
        self.assertIn("<h3>Arbutus usage inside the VMs", "".join(p.arbutus_cards(dict(ARB, usage=self.U), NOW)))
