import json
import os
import datetime as dt
import unittest
from pathlib import Path
from unittest import mock

from firdash import collectors as c

FIX = Path(__file__).parent / "fixtures"


class SreportTests(unittest.TestCase):
    def test_parse_cpu_sums_accounts_and_skips_totals(self):
        got = c.parse_sreport((FIX / "sreport_cpu.txt").read_text(), None)
        self.assertEqual(got, {"fangliu": 12439.0, "hvt632": 138236.0, "yaw": 52626.0})

    def test_parse_gpu_uses_tres_column(self):
        got = c.parse_sreport((FIX / "sreport_gpu.txt").read_text(), "gres/gpu")
        self.assertEqual(got, {"yaw": 241.0, "hvt632": 24.0, "nazifa": 419.0})

    def test_month_starts(self):
        got = c._month_starts(3, dt.date(2026, 11, 25))
        self.assertEqual(got, [dt.date(2026, 9, 1), dt.date(2026, 10, 1), dt.date(2026, 11, 1), dt.date(2026, 12, 1)])

    def test_usage_by_month_runs_cpu_and_gpu_per_month(self):
        calls = []

        def fake_run(cmd, timeout=90):
            calls.append(cmd)
            return (FIX / ("sreport_gpu.txt" if "gres/gpu" in cmd else "sreport_cpu.txt")).read_text()

        with mock.patch.object(c, "run_checked", fake_run):
            got = c.usage_by_month(["def-kanj241_cpu", "def-kanj241_gpu", "def-acilab_cpu", "def-acilab_gpu"],
                                   months=2, today=dt.date(2026, 11, 25))
        self.assertEqual(sorted(got), ["2026-10", "2026-11"])
        self.assertEqual(got["2026-11"]["hvt632"], {"cpu": 138236.0, "gpu": 24.0})
        self.assertEqual(got["2026-11"]["nazifa"], {"cpu": 0.0, "gpu": 419.0})
        self.assertEqual(len(calls), 4)
        cpu = sorted(x for x in calls if "gres/gpu" not in x)
        gpu = sorted(x for x in calls if "gres/gpu" in x)
        self.assertEqual(len(gpu), 2)
        self.assertIn("accounts=def-acilab_cpu,def-kanj241_cpu start=2026-10-01 end=2026-11-01", cpu[0])
        self.assertTrue(cpu[1].endswith("format=Account,Login,Used") and "end=now" in cpu[1],
                        "current month must end at 'now' (sreport rejects future end times)")
        self.assertIn("accounts=def-acilab_gpu,def-kanj241_gpu start=2026-10-01 end=2026-11-01", gpu[0])

    def test_failure_propagates(self):
        def boom(cmd, timeout=90):
            raise RuntimeError("sreport failed")

        with mock.patch.object(c, "run_checked", boom):
            with self.assertRaises(RuntimeError):
                c.usage_by_month(["def-a_cpu"], months=1, today=dt.date(2026, 11, 25))

    def test_no_accounts_makes_no_calls(self):
        with mock.patch.object(c, "run_checked") as rc:
            got = c.usage_by_month([], months=2, today=dt.date(2026, 11, 25))
        rc.assert_not_called()
        self.assertEqual(got, {"2026-10": {}, "2026-11": {}})

    def test_month_starts_crosses_year(self):
        self.assertEqual(c._month_starts(3, dt.date(2026, 1, 15)),
                         [dt.date(2025, 11, 1), dt.date(2025, 12, 1), dt.date(2026, 1, 1), dt.date(2026, 2, 1)])

    def test_run_checked(self):
        self.assertEqual(c.run_checked("echo hi"), "hi\n")
        with self.assertRaises(RuntimeError):
            c.run_checked("exit 3")


class FairshareTests(unittest.TestCase):
    def test_failure_propagates(self):
        with mock.patch.object(c, "run_checked", side_effect=RuntimeError("sshare failed")):
            self.assertRaises(RuntimeError, c.fairshare)


class QueueWaitTests(unittest.TestCase):
    def test_parse_skips_unstarted_and_garbage(self):
        got = c.parse_queue_wait((FIX / "sacct_wait.txt").read_text())
        self.assertEqual(got, [("2026-11-20", 1800.0), ("2026-11-21", 86400.0), ("2026-11-23", 0.0),
                               ("2026-11-24", 0.0), ("2026-11-24", 1800.0)])

    def test_queue_wait_command(self):
        calls = []
        with mock.patch.object(c, "run_checked", lambda cmd, timeout=90: calls.append((cmd, timeout)) or ""):
            self.assertEqual(c.queue_wait(["b_cpu", "a_cpu", "b_cpu"], 30), [])
            self.assertEqual(c.queue_wait([], 30), [])
        self.assertEqual(calls, [("SLURM_TIME_FORMAT=standard sacct -a -A a_cpu,b_cpu -S now-30days -X -n -P -o Submit,Start,State", 180)])

    def test_queue_wait_failure_propagates(self):
        def boom(cmd, timeout=90):
            raise RuntimeError("sacct failed")
        with mock.patch.object(c, "run_checked", boom):
            with self.assertRaises(RuntimeError):
                c.queue_wait(["a_cpu"], 7)


class BreakdownTests(unittest.TestCase):
    def test_user_breakdown_counts_files(self):
        stats = {"quota": None, "asof": None, "stats": [
            {"uid": "alice", "count": 5, "size": 10, "volume": 12, "location": "On disk"},
            {"uid": "alice", "count": 2, "size": 100, "volume": 0, "location": "On tape"},
            {"uid": "root", "count": 9, "size": 9, "volume": 9, "location": "On disk"}]}
        with mock.patch.object(c, "fs_stats", lambda fs, g: stats):
            self.assertEqual(c.user_breakdown("project", "g"), {"alice": {"disk": 12.0, "tape": 0.0, "files": 5}})
            self.assertEqual(c.user_breakdown("nearline", "g"), {"alice": {"disk": 0.0, "tape": 100.0, "files": 2}})

    def test_fs_stats_survives_truncated_live_json(self):
        with mock.patch("builtins.open", mock.mock_open(read_data='{"hsm_size": [')):
            self.assertEqual(c._fs_stats("project", "g"), {"quota": None, "stats": [], "asof": None, "source": "robinhood"})

    def test_fs_stats_uses_newest_copy_and_writes_shared_first(self):
        import tempfile
        from firdash.charts import size
        with tempfile.TemporaryDirectory() as shared, tempfile.TemporaryDirectory() as home:
            for d, t in ((shared, "2026-11-20 08:00"), (home, "2026-11-25 08:00")):
                with open(os.path.join(d, "nearline-g.json"), "w") as f:
                    json.dump({"time": t, "quota": None, "stats": [{"uid": "a", "count": 1}]}, f)
            with mock.patch.object(c, "STATS_DIRS", [shared, home]):
                self.assertEqual(c._fs_stats("nearline", "g")["asof"], "2026-11-25")
                c._save_stats("nearline-g.json", {"time": "2026-11-26 08:00", "stats": []})
                self.assertEqual(c._fs_stats("nearline", "g")["asof"], "2026-11-26")
            with mock.patch.object(c, "STATS_DIRS", ["/proc/no-such-dir", home]):
                self.assertTrue(c._save_stats("x.json", {}).startswith(home))
        self.assertEqual((size(1_541_477), size(3 * 2**30), size(500)), ("1.5 MiB", "3 GiB", "0 KiB"))
        from firdash.charts import pair, count
        self.assertEqual(pair(131 * 2**40, 181.9 * 2**40, size), "131.0 / 181.9 TiB")
        self.assertEqual(pair(875 * 2**30, 17.3 * 2**40, size), "875 GiB / 17.3 TiB")
        self.assertEqual(pair(1.74e6, 2.5e6, count), "1.74 / 2.50M")
        self.assertEqual(pair(846, 5000, count), "846 / 5,000")

    def test_removed_collectors_are_gone(self):
        for name in ("group_jobs", "filesystems", "arrays", "reservations", "pending_lab"):
            self.assertFalse(hasattr(c, name), name)


class NearlineScanTests(unittest.TestCase):
    HSM = ("/n/g/a/b/f1: (0x0000000d) released exists archived, archive_id:2\n"
           "/n/g/a/b/f2: (0x00000009) exists archived, archive_id:2\n"
           "/n/g/c/f3: (0x00000000)\n"
           "/n/g/c/f4: (0x0000000b) exists dirty archived, archive_id:2\n"
           "/n/g/c/f5: (0x00000001) exists\n")

    def test_parse_hsm_maps_flags_to_states(self):
        self.assertEqual(c.parse_hsm(self.HSM), {"/n/g/a/b/f1": "On tape", "/n/g/a/b/f2": "On disk and tape", "/n/g/c/f3": "On disk",
                                                 "/n/g/c/f4": "Modified, will be archived again", "/n/g/c/f5": "Archiving in progress"})

    def test_summarise_scan_totals_users_and_pending_folders(self):
        recs = [("a/b/f1", "me", 10, "On tape"), ("a/b/f2", "me", 20, "On disk and tape"), ("c/f3", "you", 30, "On disk"),
                ("c/d/e/f4", "you", 40, "Modified, will be archived again"), ("f5", "me", 50, "On disk")]
        sc = c.summarise_scan("g", recs, {"yaw"}, now="2026-11-27 15:00")
        self.assertEqual((sc["files"], sc["bytes"], sc["unreadable"]), (5, 150, ["yaw"]))
        self.assertEqual(sc["states"]["On disk"], {"files": 2, "bytes": 80})
        self.assertEqual(sc["users"]["me"]["On tape"], [1, 10])
        self.assertEqual(sc["pending"], [[".", "me", "On disk", 1, 50], ["c/d", "you", "Modified, will be archived again", 1, 40], ["c", "you", "On disk", 1, 30]])
        entries = c.scan_entries(sc)
        self.assertIn({"uid": "me", "count": 1, "size": 10, "volume": 0, "location": "On tape"}, entries)
        self.assertIn({"uid": "you", "count": 1, "size": 30, "volume": 30, "location": "On disk"}, entries)
        with mock.patch.object(c, "fs_stats", lambda fs, g: {"stats": entries, "source": "scan"}):
            self.assertEqual(c.user_breakdown("nearline", "g"), {"me": {"disk": 70.0, "tape": 10.0, "files": 3}, "you": {"disk": 70.0, "tape": 0.0, "files": 2}})

    def test_nearline_scan_reads_newest_saved_copy_only(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            for d, t in ((d1, "2026-11-20 03:00"), (d2, "2026-11-27 03:00")):
                with open(os.path.join(d, "nearline-scan-g.json"), "w") as f:
                    json.dump({"time": t, "files": 1}, f)
            with mock.patch.object(c, "STATS_DIRS", [d1, d2]), mock.patch.object(c, "scan_nearline", side_effect=AssertionError("must not scan")):
                self.assertEqual(c.nearline_scan("g")["time"], "2026-11-27 03:00")
            with mock.patch.object(c, "STATS_DIRS", [d1, d2]), mock.patch.object(c, "scan_nearline", return_value={"time": "2026-11-30 03:00", "files": 2}):
                c.refresh_nearline_scan("g")
                self.assertEqual(c.nearline_scan("g")["time"], "2026-11-30 03:00")

    def test_personal_folders_are_top_level_dirs_named_after_users(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            for n in ("alice", "A01_repo", "bob"):
                os.mkdir(os.path.join(d, n))
            open(os.path.join(d, "carol"), "w").close()                       # a file, not a folder
            os.symlink(d, os.path.join(d, "dave"))                            # the def-<group> self link
            users = {"alice", "bob", "carol", "dave"}
            with mock.patch.object(c.os.path, "realpath", lambda p: d), \
                 mock.patch.object(c.pwd, "getpwnam", lambda n: n if n in users else (_ for _ in ()).throw(KeyError(n))):
                self.assertEqual([n for n, _ in c.personal_folders("g")], ["alice", "bob"])

    def test_scan_personal_marks_unreadable_folders_and_sorts_by_size(self):
        folders = [("alice", "/p/alice"), ("bob", "/p/bob"), ("carol", "/p/carol")]
        sizes = {"/p/alice": (2 * 2**40, 10, 0, True), "/p/bob": (5 * 2**30, 3, 1, False)}
        with mock.patch.object(c, "personal_folders", lambda g: folders), \
             mock.patch.object(c.os.path, "isdir", lambda p: True), mock.patch.object(c.os.path, "realpath", lambda p: p), \
             mock.patch.object(c.os, "lstat", lambda p: mock.Mock(st_uid=1)), mock.patch.object(c, "_owner", lambda u: "own"), \
             mock.patch.object(c.os, "access", lambda p, m: p != "/p/carol"), mock.patch.object(c, "_du", lambda p: sizes[p]):
            sc = c.scan_personal("g")
        self.assertEqual(sc["limit"], 2**40)
        self.assertEqual([(r["user"], r["access"], r["bytes"], r["files"], r["denied"], r["finished"]) for r in sc["folders"]],
                         [("alice", True, 2 * 2**40, 10, 0, True), ("bob", True, 5 * 2**30, 3, 1, False), ("carol", False, 0, 0, 0, True)])

    def test_du_runs_one_du_per_entry_and_reports_an_unfinished_budget(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            for n in ("x", "y"):
                os.mkdir(os.path.join(d, n))
                with open(os.path.join(d, n, "f"), "wb") as f:
                    f.write(b"0" * 4096)
            nbytes, files, denied, finished = c._du(d, budget=600, workers=2)
            self.assertEqual((files, denied, finished), (2, 0, True))
            self.assertGreaterEqual(nbytes, 8192)
            calls = []
            real = c.subprocess.run

            def slow(cmd, **kw):
                calls.append(cmd[0])
                if cmd[0] == "du":
                    raise c.subprocess.TimeoutExpired(cmd, kw.get("timeout"))
                return real(cmd, **kw)
            with mock.patch.object(c.subprocess, "run", slow):
                nbytes, files, denied, finished = c._du(d, budget=1, workers=2)
            self.assertEqual((nbytes, files, finished), (0, 2, False))

    def test_personal_scan_reads_newest_saved_copy(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            for d, t in ((d1, "2026-12-01 09:00"), (d2, "2026-11-30 09:00")):
                with open(os.path.join(d, "personal-scan-g.json"), "w") as f:
                    json.dump({"time": t, "folders": []}, f)
            with mock.patch.object(c, "STATS_DIRS", [d1, d2]):
                self.assertEqual(c.personal_scan("g")["time"], "2026-12-01 09:00")
                self.assertIsNone(c.personal_scan("other"))

    def test_fs_stats_prefers_scan_for_nearline(self):
        sc = c.summarise_scan("g", [("f", "me", 7, "On disk")], set(), now="2026-11-27 15:00")
        with mock.patch.object(c, "nearline_scan", lambda g: sc), mock.patch("builtins.open", side_effect=OSError):
            d = c._fs_stats("nearline", "g")
        self.assertEqual((d["source"], d["asof"], d["stats"][0]["uid"]), ("scan", "2026-11-27", "me"))
        with mock.patch.object(c, "nearline_scan", lambda g: None), mock.patch("builtins.open", side_effect=OSError):
            self.assertEqual(c._fs_stats("nearline", "g")["source"], "robinhood")


class MaintenanceTests(unittest.TestCase):
    OUT = ("ReservationName=CoolingMaintenance StartTime=2026-05-12T04:00:00 EndTime=2027-05-12T04:00:00 Duration=365-00:00:00 "
           "Nodes=fc[10101,30102] NodeCnt=4 CoreCnt=624 Flags=MAINT,IGNORE_JOBS State=ACTIVE\n"
           "ReservationName=fir-maint StartTime=2026-12-10T08:00:00 EndTime=2026-12-11T20:00:00 Duration=1-12:00:00 "
           "Nodes=fc[10101-30999] NodeCnt=900 CoreCnt=170000 Flags=MAINT,IGNORE_JOBS State=INACTIVE\n"
           "ReservationName=old-maint StartTime=2026-10-01T08:00:00 EndTime=2026-10-02T08:00:00 NodeCnt=900 Flags=MAINT State=INACTIVE\n")

    def test_next_maintenance_skips_small_and_past_reservations(self):
        with mock.patch.object(c, "run_checked", return_value=self.OUT):
            m = c.next_maintenance(now="2026-11-30T12:00:00")
        self.assertEqual((m["name"], m["nodes"], m["start"]), ("fir-maint", 900, "2026-12-10T08:00:00"))
        with mock.patch.object(c, "run_checked", return_value="No reservations in the system\n"):
            self.assertIsNone(c.next_maintenance(now="2026-11-30T12:00:00"))


class QueueNowTests(unittest.TestCase):
    def test_queue_now_sums_totals_and_per_user(self):
        out = ("alice      RUNNING    4      cpu=4,mem=64G,node=1,billing=16000\n"
               "bob        RUNNING    12     cpu=12,mem=100G,node=1,billing=5,gres/gpu=2\n"
               "alice      PENDING    8      \n\n")
        with mock.patch.object(c, "run_checked", return_value=out) as rc:
            q = c.queue_now(["a_cpu", "a_gpu"])
        self.assertEqual({k: v for k, v in q.items() if k != "users"}, {"jobs": 2, "gpu_jobs": 1, "cpus": 16, "gpus": 2, "pending": 1})
        self.assertEqual(q["users"], {"alice": {"running": 1, "cpus": 4, "gpus": 0, "pending": 1}, "bob": {"running": 1, "cpus": 12, "gpus": 2, "pending": 0}})
        self.assertIn("-A a_cpu,a_gpu -t RUNNING,PENDING", rc.call_args[0][0])

    def test_efficiency_for_accounts_keeps_the_user(self):
        out = "1|j|COMPLETED|00:10:00|00:08:00|2|4G|0|a_cpu|alice\n1.0|j|COMPLETED|00:10:00|00:08:00|2|4G|1G|a_cpu|alice\n"
        with mock.patch.object(c, "run_checked", return_value=out) as rc:
            eff = c.efficiency(7, ["a_cpu"])
        self.assertIn("-a -A a_cpu", rc.call_args[0][0])
        self.assertEqual((eff[0]["user"], eff[0]["cpus"]), ("alice", 2))


class FailLoudlyTests(unittest.TestCase):
    def test_job_collectors_propagate_run_checked_errors(self):
        calls = {"jobs": (), "recent": (7,), "pending_start": (), "efficiency": (7,), "nodes": ()}
        for name, args in calls.items():
            with self.subTest(name), \
                 mock.patch.object(c, "run_checked", side_effect=RuntimeError("boom")), \
                 mock.patch.object(c, "run", side_effect=AssertionError("unchecked run() used")):
                with self.assertRaises(RuntimeError):
                    getattr(c, name)(*args)


if __name__ == "__main__":
    unittest.main()


class ScanTests(unittest.TestCase):
    def test_scan_my_files_groups_by_two_levels_and_writes_cache(self):
        import tempfile
        tmp = tempfile.mkdtemp()
        listing = {"'/p/g' --maxdepth 1": "/p/g/top.txt\n",
                   "'/p/g/A'": "/p/g/A/B/one.bin\n/p/g/A/B/deep/two.bin\n/p/g/A/three.bin\n", "'/p/g/Z'": ""}

        def fake_run(cmd, timeout=90):
            for k, v in listing.items():
                if k in cmd:
                    return v
            return ""
        listing["'/p/g/loop'"] = "/p/g/loop/A/B/one.bin\n"     # a symlink back to the tree must not be followed
        sizes = {"/p/g/A/B/one.bin": 10, "/p/g/A/B/deep/two.bin": 20, "/p/g/A/three.bin": 5, "/p/g/top.txt": 1}
        st = lambda path: mock.Mock(st_size=sizes[path])
        with mock.patch.object(c, "run", fake_run), mock.patch.object(c, "USER", "me"), \
                mock.patch.object(c, "MYFILES", tmp + "/myfiles.json"), \
                mock.patch.object(c.os.path, "realpath", lambda x: "/p/g"), mock.patch.object(c.os.path, "isdir", lambda x: True), \
                mock.patch.object(c.os, "listdir", lambda x: ["Z", "A", "loop"]), mock.patch.object(c.os, "lstat", st), \
                mock.patch.object(c.os.path, "islink", lambda x: x.endswith("/loop")):
            got = c.scan_my_files(["g"])
        self.assertEqual(got["total"], 4)
        self.assertEqual(got["rows"], [["g/A/B", 2, 30], ["g/A", 1, 5], ["g", 1, 1]])
        self.assertFalse(c.SCAN.is_set())
        with mock.patch.object(c, "MYFILES", tmp + "/myfiles.json"):
            self.assertEqual(c.my_files_cached()["rows"], got["rows"])
        with mock.patch.object(c, "MYFILES", tmp + "/missing.json"):
            self.assertIsNone(c.my_files_cached())

    def test_scan_counts_only_above_size_limit(self):
        import tempfile
        tmp = tempfile.mkdtemp()
        many = "".join(f"/p/g/A/f{i}\n" for i in range(5))
        with mock.patch.object(c, "run", lambda cmd, timeout=90: many if "'/p/g/A'" in cmd else ""), \
                mock.patch.object(c, "SIZE_LIMIT", 3), mock.patch.object(c, "MYFILES", tmp + "/m.json"), \
                mock.patch.object(c.os.path, "realpath", lambda x: "/p/g"), mock.patch.object(c.os.path, "isdir", lambda x: True), \
                mock.patch.object(c.os, "listdir", lambda x: ["A"]), mock.patch.object(c.os, "lstat", lambda p: mock.Mock(st_size=1)), \
                mock.patch.object(c.os.path, "islink", lambda x: False):
            got = c.scan_my_files(["g"])
        self.assertEqual(got["rows"], [["g/A", 5, None]])
