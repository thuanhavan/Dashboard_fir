import datetime as dt
import json
import os
import tempfile
import unittest
from unittest import mock

from firdash import arbutus, collectors as c

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "arbutus")
TOKENS = "https://cloud.example.test:5000/v3/auth/tokens"
CRED = {"id": "cred-id", "secret": "s3cr3t-value", "auth_url": "https://cloud.example.test:5000"}


def fixture(name):
    with open(os.path.join(FIX, name)) as f:
        return json.load(f)


class FakeFetch:
    """Serves the fixture replies by URL path and records every call (url, token, data)."""
    def __init__(self, fail=()):
        self.calls, self.fail = [], set(fail)

    def __call__(self, url, token=None, data=None):
        self.calls.append((url, token, data))
        path = url.split("//", 1)[1].split("/", 1)[1]
        if path in self.fail:
            raise RuntimeError(f"HTTP 404 from {url}")
        if path == "v3/auth/tokens":
            return {"X-Subject-Token": "tok-1"}, fixture("token.json")
        if token != "tok-1":
            raise RuntimeError(f"HTTP 401 from {url}")
        if path == "v2.1/limits":
            return {}, fixture("nova_limits.json")
        if path == "v2.1/servers/detail":
            return {}, fixture("nova_servers.json")
        if path.startswith("v2.1/flavors/"):
            return {}, fixture(f"nova_flavor_{path.rsplit('/', 1)[1]}.json")
        if path == "v3/p0000000000000000000000000000001/limits":
            return {}, fixture("cinder_limits.json")
        if path == "v3/p0000000000000000000000000000001/volumes/detail":
            return {}, fixture("cinder_volumes.json")
        if path == "v2.0/quotas/p0000000000000000000000000000001/details.json":
            return {}, fixture("neutron_quota.json")
        if path == "v2.0/security-groups":
            return {}, fixture("neutron_security_groups.json")
        if path == "v3/users/u-owner/application_credentials/cred-id":
            return {}, fixture("keystone_appcred.json")
        if path == "v2.0/floatingips":
            return {}, fixture("neutron_floatingips.json")
        if path == "v2/images/img-ubuntu":
            return {}, fixture("glance_image_img-ubuntu.json")
        raise RuntimeError(f"HTTP 404 from {url}")


class UrlTests(unittest.TestCase):
    def test_tokens_url_forms(self):
        self.assertEqual(arbutus.tokens_url(None), arbutus.AUTH_URL)
        self.assertEqual(arbutus.tokens_url("https://identity.arbutus.alliancecan.ca/"), "https://identity.arbutus.alliancecan.ca/v3/auth/tokens")
        self.assertEqual(arbutus.tokens_url("https://h:5000/v3"), "https://h:5000/v3/auth/tokens")
        self.assertEqual(arbutus.tokens_url("https://h:5000/v3/auth/tokens"), "https://h:5000/v3/auth/tokens")


class CredentialTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "arbutus-appcred.json")

    def write(self, obj, mode=0o600):
        with open(self.path, "w") as f:
            json.dump(obj, f)
        os.chmod(self.path, mode)

    def test_missing_file_is_none(self):
        self.assertIsNone(arbutus.credential(self.path))

    def test_ok(self):
        self.write({"id": "a", "secret": "b"})
        self.assertEqual(arbutus.credential(self.path), {"id": "a", "secret": "b"})

    def test_readable_by_others_is_refused(self):
        self.write({"id": "a", "secret": "topsecret"}, 0o644)
        if (os.stat(self.path).st_mode & 0o077) == 0:
            self.skipTest("this filesystem ignores chmod")
        with self.assertRaises(RuntimeError) as cm:
            arbutus.credential(self.path)
        self.assertIn("chmod 600", str(cm.exception))
        self.assertNotIn("topsecret", str(cm.exception))

    def test_missing_keys_refused(self):
        self.write({"id": "a"})
        with self.assertRaises(RuntimeError):
            arbutus.credential(self.path)


class CollectTests(unittest.TestCase):
    def collect(self, **kw):
        fetch = FakeFetch(**kw)
        data = arbutus.collect(arbutus.Client(CRED, fetch), now="2026-12-11 03:05")
        return data, fetch

    def test_auth_request_and_catalog(self):
        data, fetch = self.collect()
        url, token, body = fetch.calls[0]
        self.assertEqual(url, TOKENS)
        self.assertIsNone(token)
        self.assertEqual(body["auth"]["identity"]["methods"], ["application_credential"])
        self.assertEqual(body["auth"]["identity"]["application_credential"], {"id": "cred-id", "secret": "s3cr3t-value"})
        self.assertTrue(all(t == "tok-1" for _, t, _ in fetch.calls[1:]))             # every later call carries the token
        self.assertTrue(all(d is None for _, _, d in fetch.calls[1:]))                 # and is a GET
        self.assertEqual(data["project"], {"id": "p0000000000000000000000000000001", "name": "def-example"})
        self.assertEqual(data["time"], "2026-12-11 03:05")

    def test_quotas(self):
        data, _ = self.collect()
        self.assertEqual(data["quotas"], {"vcpus": {"used": 40, "limit": 64}, "ram_mb": {"used": 102400, "limit": 245760},
                                          "instances": {"used": 3, "limit": 20}, "gigabytes": {"used": 1140, "limit": 10000},
                                          "volumes": {"used": 4, "limit": 50}, "floating_ips": {"used": 2, "limit": 2}})
        self.assertEqual(data["floating_ips"], [{"address": "203.0.113.10", "attached": True}, {"address": "203.0.113.11", "attached": False}])

    def test_servers(self):
        data, fetch = self.collect()
        by = {s["name"]: s for s in data["servers"]}
        self.assertEqual([s["name"] for s in data["servers"]], ["gaig-db", "gaig-old", "gaig-web"])   # biggest first, then name
        web = by["gaig-web"]
        self.assertEqual((web["status"], web["flavor"], web["vcpus"], web["ram_mb"]), ("ACTIVE", "p8-12gb", 8, 12288))
        self.assertEqual((web["root_gb"], web["disk_gb"]), (20, 100))                    # image-booted: flavor root + volumes
        self.assertEqual(web["image"], "Ubuntu-24.04-Noble-x64-2025-03")
        self.assertEqual((web["private"], web["floating"]), (["192.168.1.5"], ["203.0.113.10"]))
        self.assertEqual(web["volumes"], [{"name": "gaig-web-data", "size_gb": 100}])
        db = by["gaig-db"]
        self.assertEqual((db["status"], db["vcpus"], db["ram_mb"], db["root_gb"], db["disk_gb"]), ("SHUTOFF", 16, 92160, 0, 1040))
        self.assertEqual(db["image"], "Rocky-9-x64-2025-01")                                # boot from volume: from the volume's metadata
        self.assertEqual(db["floating"], [])
        old = by["gaig-old"]
        self.assertEqual((old["status"], old["image"], old["disk_gb"], old["private"]), ("ERROR", "(deleted image)", 0, []))
        flavor_calls = [u for u, _, _ in fetch.calls if "/flavors/" in u]
        self.assertEqual(len(flavor_calls), 2)                                             # fl-p8 fetched once for two servers
        self.assertEqual(sum("/v2/images/" in u for u, _, _ in fetch.calls), 2)            # img-ubuntu and img-gone (404)

    def test_volumes_credential_and_open_ports(self):
        data, fetch = self.collect()
        self.assertEqual([(v["name"], v["size_gb"], v["servers"]) for v in data["volumes"]],
                         [("gaig-db-data", 1000, ["gaig-db"]), ("gaig-web-data", 100, ["gaig-web"]), ("spare", 60, []), ("gaig-db-root", 40, ["gaig-db"])])
        self.assertTrue(data["volumes"][3]["bootable"])
        self.assertEqual(data["volumes"][2]["status"], "available")
        self.assertEqual(data["credential"], {"name": "arbutus_dashboard", "expires_at": "2027-06-30T00:00:00.000000"})
        by = {s["name"]: s["open"] for s in data["servers"]}
        self.assertEqual(by["gaig-web"], ["icmp", "tcp 22", "tcp 80", "tcp 443", "tcp 8000-8100"])   # 5432 is limited to 10/8, not listed
        self.assertEqual(by["gaig-db"], ["icmp", "tcp 22"])
        self.assertEqual(by["gaig-old"], [])
        # both extras are optional: without them the collection still works
        data, _ = self.collect(fail={"v2.0/security-groups", "v3/users/u-owner/application_credentials/cred-id"})
        self.assertIsNone(data["credential"])
        self.assertEqual({s["open"] for s in data["servers"]}, {None})
        self.assertEqual(len(data["servers"]), 3)

    def test_open_ports_rules(self):
        R = lambda **k: dict({"direction": "ingress", "protocol": None, "port_range_min": None, "port_range_max": None,
                              "remote_ip_prefix": None, "remote_group_id": None}, **k)
        self.assertEqual(arbutus.open_ports([R()]), ["all ports"])                              # no protocol, no remote: everything
        self.assertEqual(arbutus.open_ports([R(protocol="tcp", remote_ip_prefix="0.0.0.0/0")]), ["tcp all ports"])
        self.assertEqual(arbutus.open_ports([R(direction="egress"), R(remote_group_id="x"), R(protocol="tcp", port_range_min=22, port_range_max=22, remote_ip_prefix="192.0.2.0/24")]), [])

    def test_history_one_point_per_day(self):
        d1 = {"ts": 1797000000, "quotas": {"vcpus": {"used": 20, "limit": 25}}}
        day = dt.datetime.fromtimestamp(1797000000, dt.timezone.utc).strftime("%Y-%m-%d")
        h1 = arbutus.with_history(d1, None)
        self.assertEqual(h1["history"], [{"d": day, "q": {"vcpus": [20, 25]}}])
        d2 = {"ts": 1797000300, "quotas": {"vcpus": {"used": 21, "limit": 25}}}
        self.assertEqual(arbutus.with_history(d2, h1)["history"], [{"d": day, "q": {"vcpus": [21, 25]}}])   # same day: replaced
        d3 = {"ts": 1797000000 + 86400, "quotas": {"vcpus": {"used": 22, "limit": 25}}}
        h3 = arbutus.with_history(d3, arbutus.with_history(d2, h1))
        self.assertEqual([p["q"]["vcpus"][0] for p in h3["history"]], [21, 22])
        old = {"history": [{"d": f"2000-01-{i:02d}", "q": {}} for i in range(1, 29)] * 20 + ["junk"]}
        self.assertEqual(len(arbutus.with_history(d1, old)["history"]), 29)                     # junk dropped, days de-duplicated... kept sorted
        self.assertNotIn("history", d1)                                                        # the input is not modified

    def test_unlimited_quota_kept_as_minus_one(self):
        fetch = FakeFetch()
        orig = fetch.__call__
        def patched(url, token=None, data=None):
            h, b = orig(url, token, data)
            if url.endswith("v2.1/limits"):
                b = json.loads(json.dumps(b)); b["limits"]["absolute"]["maxTotalCores"] = -1
            return h, b
        data = arbutus.collect(arbutus.Client(CRED, patched))
        self.assertEqual(data["quotas"]["vcpus"], {"used": 40, "limit": -1})

    def test_auth_failure_never_shows_the_secret(self):
        def bad(url, token=None, data=None):
            raise RuntimeError(f"HTTP 401 from {url}")
        with self.assertRaises(RuntimeError) as cm:
            arbutus.Client(CRED, bad)
        self.assertNotIn("s3cr3t", str(cm.exception))
        self.assertIn("401", str(cm.exception))

    def test_token_header_missing(self):
        with self.assertRaises(RuntimeError):
            arbutus.Client(CRED, lambda url, token=None, data=None: ({}, fixture("token.json")))

    def test_missing_endpoint(self):
        def no_net(url, token=None, data=None):
            t = fixture("token.json")
            t["token"]["catalog"] = [e for e in t["token"]["catalog"] if e["type"] != "network"]
            return {"X-Subject-Token": "tok-1"}, t
        cl = arbutus.Client(CRED, no_net)
        with self.assertRaises(RuntimeError) as cm:
            cl.get("network", "/v2.0/floatingips")
        self.assertIn("network", str(cm.exception))


class FetchTests(unittest.TestCase):
    def test_http_error_hides_the_body(self):
        import urllib.error
        err = urllib.error.HTTPError("https://h/v3/auth/tokens?x=1", 401, "Unauthorized", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(RuntimeError) as cm:
                arbutus._fetch("https://h/v3/auth/tokens?x=1", data={"secret": "zzz"})
        self.assertEqual(str(cm.exception), "HTTP 401 from https://h/v3/auth/tokens")

    def test_request_shape(self):
        seen = {}
        class R:
            headers = {"X-Subject-Token": "t"}
            def read(self): return b'{"a": 1}'
            def __enter__(self): return self
            def __exit__(self, *a): return False
        def urlopen(req, timeout=None):
            seen["req"] = req; seen["timeout"] = timeout
            return R()
        with mock.patch("urllib.request.urlopen", urlopen):
            h, b = arbutus._fetch("https://h/x", token="tok", data={"k": "v"})
        self.assertEqual(b, {"a": 1})
        self.assertEqual(seen["req"].get_header("X-auth-token"), "tok")
        self.assertEqual(json.loads(seen["req"].data), {"k": "v"})
        self.assertEqual(seen["timeout"], arbutus.TIMEOUT)


class SavedFileTests(unittest.TestCase):
    def setUp(self):
        self.a = tempfile.TemporaryDirectory(); self.b = tempfile.TemporaryDirectory()
        self.addCleanup(self.a.cleanup); self.addCleanup(self.b.cleanup)
        p = mock.patch.object(c, "STATS_DIRS", [self.a.name, self.b.name]); p.start(); self.addCleanup(p.stop)

    def put(self, d, payload):
        with open(os.path.join(d, "arbutus.json"), "w") as f:
            json.dump(payload, f)

    def test_load_none_fresh_stale_and_newest(self):
        self.assertIsNone(arbutus.load())
        now = dt.datetime(2026, 12, 11, 9, 0)
        self.put(self.a.name, {"time": "2026-12-11 03:05", "servers": []})
        d = arbutus.load(now)
        self.assertEqual((d["asof"], d["stale"]), ("2026-12-11", False))
        self.put(self.b.name, {"time": "2026-12-05 03:05", "servers": [1]})
        self.assertEqual(arbutus.load(now)["asof"], "2026-12-11")               # newest copy wins, wherever it is
        self.put(self.a.name, {"time": "2026-12-08 03:05", "servers": []})
        self.assertTrue(arbutus.load(now)["stale"])
        self.put(self.a.name, {"time": "2026-12-09 09:01", "servers": []})      # 1 min inside the 2-day window
        self.assertFalse(arbutus.load(now)["stale"])
        with open(os.path.join(self.a.name, "arbutus.json"), "w") as f:
            f.write("{not json")
        self.assertEqual(arbutus.load(now)["asof"], "2026-12-05")               # a broken copy is skipped, not fatal

    def test_refresh_without_credential_writes_nothing(self):
        msg = arbutus.refresh(os.path.join(self.a.name, "nope.json"))
        self.assertIn("skipped", msg)
        self.assertIn("previous arbutus.json kept", msg)
        self.assertEqual(os.listdir(self.a.name), [])

    def test_refresh_saves_to_the_first_writable_dir(self):
        cred = os.path.join(self.a.name, "cred.json")
        with open(cred, "w") as f:
            json.dump(CRED, f)
        os.chmod(cred, 0o600)
        if os.stat(cred).st_mode & 0o077:
            self.skipTest("this filesystem ignores chmod")
        msg = arbutus.refresh(cred, FakeFetch())
        self.assertIn("3 VMs", msg)
        self.assertIn("40/64 vCPUs", msg)
        with open(os.path.join(self.a.name, "arbutus.json")) as f:
            saved = json.load(f)
        self.assertEqual(len(saved["servers"]), 3)
        self.assertNotIn("s3cr3t", json.dumps(saved))

    def test_refresh_api_failure_raises_and_keeps_the_old_file(self):
        cred = os.path.join(self.a.name, "cred.json")
        with open(cred, "w") as f:
            json.dump(CRED, f)
        os.chmod(cred, 0o600)
        if os.stat(cred).st_mode & 0o077:
            self.skipTest("this filesystem ignores chmod")
        self.put(self.a.name, {"time": "2026-12-01 03:05", "servers": []})
        with self.assertRaises(RuntimeError):
            arbutus.refresh(cred, FakeFetch(fail={"v2.1/servers/detail"}))
        with open(os.path.join(self.a.name, "arbutus.json")) as f:
            self.assertEqual(json.load(f)["time"], "2026-12-01 03:05")

    def test_auto_refresh_is_a_no_op_without_the_credential_and_never_raises(self):
        calls = []
        self.assertFalse(arbutus.auto_refresh(os.path.join(self.a.name, "nope.json"), lambda *a, **k: calls.append(a)))
        self.assertEqual(calls, [])                                             # no credential: no API call at all
        cred = os.path.join(self.a.name, "cred.json")
        with open(cred, "w") as f:
            json.dump(CRED, f)
        os.chmod(cred, 0o600)
        if os.stat(cred).st_mode & 0o077:
            self.skipTest("this filesystem ignores chmod")
        self.assertTrue(arbutus.auto_refresh(cred, FakeFetch()))
        self.assertTrue(os.path.exists(os.path.join(self.a.name, "arbutus.json")))
        saved = os.path.join(self.a.name, "arbutus.json")
        with open(saved) as f:
            before = f.read()
        with mock.patch("sys.stderr") as err:
            self.assertFalse(arbutus.auto_refresh(cred, FakeFetch(fail={"v2.1/limits"})))
        self.assertNotIn("s3cr3t", "".join(str(c_) for c_ in err.write.call_args_list))
        with open(saved) as f:
            self.assertEqual(f.read(), before)

    def good_cred(self):
        cred = os.path.join(self.a.name, "cred.json")
        with open(cred, "w") as f:
            json.dump(CRED, f)
        os.chmod(cred, 0o600)
        if os.stat(cred).st_mode & 0o077:
            self.skipTest("this filesystem ignores chmod")
        return cred

    def test_publish_writes_a_world_readable_file_and_keeps_it_on_failure(self):
        out = os.path.join(self.b.name, "data.json")
        with self.assertRaises(RuntimeError):
            arbutus.publish(out, os.path.join(self.a.name, "nope.json"))
        self.assertFalse(os.path.exists(out))
        arbutus.publish(out, self.good_cred(), FakeFetch())
        with open(out) as f:
            text = f.read()
        self.assertEqual(len(json.loads(text)["servers"]), 3)
        self.assertEqual(len(json.loads(text)["history"]), 1)
        with open(out, "w") as f:                                               # yesterday's point survives the next run
            json.dump({"history": [{"d": "2000-01-01", "q": {"vcpus": [1, 2]}}]}, f)
        arbutus.publish(out, self.good_cred(), FakeFetch())
        with open(out) as f:
            text = f.read()
        self.assertEqual([h["d"] for h in json.loads(text)["history"]][0], "2000-01-01")
        self.assertEqual(len(json.loads(text)["history"]), 2)
        self.assertNotIn("s3cr3t", text)
        with self.assertRaises(RuntimeError):
            arbutus.publish(out, self.good_cred(), FakeFetch(fail={"v2.1/limits"}))
        with open(out) as f:
            self.assertEqual(f.read(), text)
        self.assertEqual(os.listdir(self.b.name), ["data.json"])              # no temp file left behind
        arbutus.publish(out, self.good_cred(), FakeFetch(), usage={"s-web": {"uuid": "s-web", "ts": 1}})
        with open(out) as f:
            self.assertEqual(json.load(f)["usage"], {"s-web": {"uuid": "s-web", "ts": 1}})

    def test_load_prefers_a_newer_published_copy_and_saves_it(self):
        now = dt.datetime(2026, 12, 11, 9, 0)
        far = {"time": "2026-12-11 08:55", "quotas": {}, "servers": []}
        calls = []
        def fetch(url, token=None, data=None):
            calls.append(url)
            return {}, far
        self.assertIsNone(arbutus.load(now, fetch))                             # no address configured: no request
        self.assertEqual(calls, [])
        with open(os.path.join(self.a.name, "arbutus-url"), "w") as f:
            f.write("https://example.test/arbutus-abc/data.json\n")
        self.put(self.b.name, {"time": "2026-12-10 03:05", "servers": [1]})
        d = arbutus.load(now, fetch)
        self.assertEqual((d["time"], d["stale"]), ("2026-12-11 08:55", False))
        self.assertEqual(calls, ["https://example.test/arbutus-abc/data.json"])
        with open(os.path.join(self.a.name, "arbutus.json")) as f:
            self.assertEqual(json.load(f)["time"], "2026-12-11 08:55")          # saved for the next reader
        far = {"time": "2026-12-09 00:00", "quotas": {}, "servers": []}        # an older published copy never wins
        self.assertEqual(arbutus.load(now, fetch)["time"], "2026-12-11 08:55")

    def test_ts_decides_newest_and_is_shown_in_local_time(self):
        with open(os.path.join(self.a.name, "arbutus-url"), "w") as f:
            f.write("https://example.test/x.json")
        ts = 1797000000
        local = dt.datetime.fromtimestamp(ts)
        self.put(self.a.name, {"time": "2099-01-01 00:00", "ts": ts - 600, "servers": []})      # a wrong clock string does not win
        far = {"time": "1999-01-01 00:00", "ts": ts, "quotas": {}, "servers": []}               # publisher on another timezone
        d = arbutus.load(local + dt.timedelta(minutes=5), lambda url, token=None, data=None: ({}, far))
        self.assertEqual(d["time"], local.strftime("%Y-%m-%d %H:%M"))
        self.assertFalse(d["stale"])
        self.assertIn("ts", arbutus.collect(arbutus.Client(CRED, FakeFetch())))

    def test_load_falls_back_when_the_published_copy_is_unreachable_or_wrong(self):
        now = dt.datetime(2026, 12, 11, 9, 0)
        with open(os.path.join(self.a.name, "arbutus-url"), "w") as f:
            f.write("https://example.test/x.json")
        self.put(self.a.name, {"time": "2026-12-11 03:05", "servers": []})
        def down(url, token=None, data=None):
            raise RuntimeError("cannot reach")
        self.assertEqual(arbutus.load(now, down)["time"], "2026-12-11 03:05")
        for junk in ([1, 2], {"time": "2026-12-11 08:00"}, {"time": 5, "quotas": {}, "servers": []}, "<html>"):
            self.assertEqual(arbutus.load(now, lambda url, token=None, data=None: ({}, junk))["time"], "2026-12-11 03:05")
        with open(os.path.join(self.a.name, "arbutus-url"), "w") as f:
            f.write("http://plain.example.test/x.json")                         # not https: ignored
        self.assertIsNone(arbutus.remote_url())


if __name__ == "__main__":
    unittest.main()
