"""Arbutus (Alliance OpenStack cloud) project: quotas, VMs and volumes.

Collected through the OpenStack REST API (urllib only) with an application credential that lives only in
~/.firdash/arbutus-appcred.json, saved as var/stats/arbutus.json next to the nearline copies, and read from there
by the Lab page. The always-on writer is bin/firdash-arbutus-publish, run by cron every 5 minutes on the gaig VM;
it publishes the JSON at a private https address that every dashboard fetches (load -> fetch_remote; the address
is in var/stats/arbutus-url, outside git). A dashboard whose user holds the credential also collects directly on
the page clock (auto_refresh), and bin/firdash-refresh-stats does so by hand.
"""
import datetime as dt
import json
import os
import stat
import sys
import time
import urllib.error
import urllib.request

from . import collectors as c

CRED = os.path.join(os.path.expanduser("~"), ".firdash", "arbutus-appcred.json")
AUTH_URL = "https://arbutus.cloud.computecanada.ca:5000/v3/auth/tokens"
STATS_NAME = "arbutus.json"
URL_NAME = "arbutus-url"
STALE_DAYS = 2
TIMEOUT = 20
SERVICES = {"compute": "compute", "volume": "volumev3", "network": "network", "image": "image"}


def tokens_url(auth_url=None):
    """The Keystone tokens URL from an optional auth_url ('https://host:5000', '…/v3' or '…/v3/auth/tokens')."""
    if not auth_url:
        return AUTH_URL
    u = auth_url.rstrip("/")
    if u.endswith("/auth/tokens"):
        return u
    if not u.endswith("/v3"):
        u += "/v3"
    return u + "/auth/tokens"


def credential(path=CRED):
    """{"id", "secret"[, "auth_url"]} from the credential file; None when the file does not exist.
    A file readable by group or others is refused, as is one without both keys."""
    if not os.path.exists(path):
        return None
    mode = stat.S_IMODE(os.stat(path).st_mode)
    if mode & 0o077:
        raise RuntimeError(f"{path} is readable by others (mode {mode:o}); run: chmod 600 {path}")
    with open(path) as f:
        cred = json.load(f)
    if not isinstance(cred, dict) or not cred.get("id") or not cred.get("secret"):
        raise RuntimeError(f"{path} needs the keys \"id\" and \"secret\"")
    return cred


def _fetch(url, token=None, data=None):
    """GET url (POST when data is given, as JSON). Returns (headers, parsed body). Errors become RuntimeError with
    the status and the path only: never the response body, which for the auth call could echo the request."""
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if token:
        headers["X-Auth-Token"] = token
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None, headers=headers)
    where = url.split("?")[0]
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            body = r.read()
            return r.headers, (json.loads(body) if body else {})
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code} from {where}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"cannot reach {where}: {e.reason}") from None
    except (OSError, ValueError) as e:
        raise RuntimeError(f"{type(e).__name__} from {where}: {str(e)[:80]}") from None


class Client:
    """One token, scoped to the credential's project, and the public endpoints from the catalog."""

    def __init__(self, cred, fetch=_fetch):
        self.fetch = fetch
        body = {"auth": {"identity": {"methods": ["application_credential"],
                                      "application_credential": {"id": cred["id"], "secret": cred["secret"]}}}}
        headers, reply = fetch(tokens_url(cred.get("auth_url")), data=body)
        self.token = headers.get("X-Subject-Token") if hasattr(headers, "get") else None
        if not self.token:
            raise RuntimeError("Keystone answered without a token")
        tok = reply.get("token", {})
        self.project = tok.get("project", {})
        self.endpoints = {}
        for entry in tok.get("catalog", []):
            pub = [e["url"] for e in entry.get("endpoints", []) if e.get("interface") == "public"]
            if pub:
                self.endpoints[entry["type"]] = pub[0].rstrip("/")

    def get(self, service, path):
        kind = SERVICES[service]
        if kind not in self.endpoints:
            raise RuntimeError(f"no public {kind} endpoint in the catalog")
        return self.fetch(self.endpoints[kind] + path, token=self.token)[1]


def _pair(absolute, used, limit):
    return {"used": absolute.get(used, 0), "limit": absolute.get(limit, -1)}


def collect(client, now=None):
    """The whole picture of the project, as saved to arbutus.json."""
    nova = client.get("compute", "/limits")["limits"]["absolute"]
    cinder = client.get("volume", "/limits")["limits"]["absolute"]
    pid = client.project.get("id", "")
    fipq = client.get("network", f"/v2.0/quotas/{pid}/details.json")["quota"].get("floatingip", {})
    fips = client.get("network", "/v2.0/floatingips")["floatingips"]
    servers = client.get("compute", "/servers/detail")["servers"]
    volumes = client.get("volume", "/volumes/detail")["volumes"]

    by_server = {}
    for v in volumes:
        for a in v.get("attachments", []):
            by_server.setdefault(a.get("server_id"), []).append(v)
    flavors, images = {}, {}

    def flavor(fid):
        if fid not in flavors:
            try:
                flavors[fid] = client.get("compute", f"/flavors/{fid}")["flavor"]
            except RuntimeError:
                flavors[fid] = {"name": fid, "vcpus": 0, "ram": 0, "disk": 0}
        return flavors[fid]

    def image(iid):
        if iid not in images:
            try:
                images[iid] = client.get("image", f"/v2/images/{iid}")["name"]
            except RuntimeError:
                images[iid] = "(deleted image)"
        return images[iid]

    out = []
    for s in servers:
        fl = flavor((s.get("flavor") or {}).get("id", ""))
        vols = by_server.get(s["id"], [])
        img = s.get("image") or {}
        if isinstance(img, dict) and img.get("id"):
            name, root = image(img["id"]), fl.get("disk", 0) or 0
        else:   # boot from volume: the bootable volume remembers the image it was made from
            boot = next((v for v in vols if str(v.get("bootable")).lower() == "true"), None)
            name = ((boot or {}).get("volume_image_metadata") or {}).get("image_name", "(volume)")
            root = 0
        private, floating = [], []
        for addrs in (s.get("addresses") or {}).values():
            for a in addrs:
                (floating if a.get("OS-EXT-IPS:type") == "floating" else private).append(a.get("addr", ""))
        out.append({"id": s["id"], "name": s.get("name", s["id"]), "status": s.get("status", "?"),
                    "flavor": fl.get("name", ""), "vcpus": fl.get("vcpus", 0) or 0, "ram_mb": fl.get("ram", 0) or 0,
                    "root_gb": root, "disk_gb": sum(v.get("size", 0) or 0 for v in vols), "image": name,
                    "private": private, "floating": floating, "created": s.get("created", ""),
                    "volumes": [{"name": v.get("name") or v["id"], "size_gb": v.get("size", 0) or 0} for v in vols]})
    out.sort(key=lambda s: (-s["vcpus"], -s["ram_mb"], s["name"]))
    # "ts" (UTC seconds) is what readers compare and show in their own timezone: the publisher's clock is UTC, Fir's is not
    return {"time": now or time.strftime("%Y-%m-%d %H:%M"), "ts": int(time.time()),
            "project": {"id": pid, "name": client.project.get("name", "")},
            "quotas": {"vcpus": _pair(nova, "totalCoresUsed", "maxTotalCores"),
                       "ram_mb": _pair(nova, "totalRAMUsed", "maxTotalRAMSize"),
                       "instances": _pair(nova, "totalInstancesUsed", "maxTotalInstances"),
                       "gigabytes": _pair(cinder, "totalGigabytesUsed", "maxTotalVolumeGigabytes"),
                       "volumes": _pair(cinder, "totalVolumesUsed", "maxTotalVolumes"),
                       "floating_ips": {"used": fipq.get("used", len(fips)), "limit": fipq.get("limit", -1)}},
            "floating_ips": [{"address": f.get("floating_ip_address", ""), "attached": bool(f.get("port_id"))} for f in fips],
            "servers": out}


def refresh(path=CRED, fetch=_fetch):
    """Collect and save arbutus.json (bin/firdash-refresh-stats). Returns the one line to print. Without a
    credential file nothing is written and the line says so; an API failure raises (the caller keeps the old file)."""
    cred = credential(path)
    if cred is None:
        return f"arbutus: no credential at {path}; skipped, previous {STATS_NAME} kept"
    data = collect(Client(cred, fetch))
    saved = c._save_stats(STATS_NAME, data)
    if not saved:
        raise RuntimeError(f"could not write {STATS_NAME} to any of {', '.join(c.STATS_DIRS)}")
    q = data["quotas"]["vcpus"]
    return (f"arbutus: {data['project']['name'] or data['project']['id']} · {len(data['servers'])} VMs · "
            f"{q['used']}/{q['limit']} vCPUs · saved {saved}")


def auto_refresh(path=CRED, fetch=_fetch):
    """The dashboard's own 5-minute clock (server.keep_fresh): collect and save when this user holds the credential,
    do nothing otherwise. Never raises: a failure is one line on stderr and the previous file stays. True when saved."""
    try:
        cred = credential(path)
        if cred is None:
            return False
        data = collect(Client(cred, fetch))
        return bool(c._save_stats(STATS_NAME, data))
    except Exception as e:  # noqa: BLE001 - the page clock must keep running
        print(f"arbutus: refresh failed, previous {STATS_NAME} kept: {str(e)[:160]}", file=sys.stderr)
        return False


def publish(out, path=CRED, fetch=_fetch):
    """Collect and write the JSON to `out` atomically, world-readable (bin/firdash-arbutus-publish: cron on a
    machine that is always on, writing into a web root). Raises when there is no credential or the API fails;
    the previous file stays."""
    cred = credential(path)
    if cred is None:
        raise RuntimeError(f"no credential at {path}")
    data = collect(Client(cred, fetch))
    tmp = f"{out}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.chmod(tmp, 0o644)
    os.replace(tmp, out)
    return data


def remote_url():
    """The private https address of the published copy, from the first `arbutus-url` file in STATS_DIRS (kept out
    of git: var/ is ignored, and the shared var/stats is readable by the group only). None when there is none."""
    for d in c.STATS_DIRS:
        try:
            with open(os.path.join(d, URL_NAME)) as f:
                url = f.read().strip()
        except OSError:
            continue
        if url.startswith("https://"):
            return url
    return None


def fetch_remote(fetch=_fetch):
    """The published copy, or None (no address configured, unreachable, or not the expected shape). Never raises."""
    url = remote_url()
    if not url:
        return None
    try:
        data = fetch(url)[1]
    except Exception:  # noqa: BLE001 - the saved copy is the fallback
        return None
    ok = isinstance(data, dict) and isinstance(data.get("time"), str) and isinstance(data.get("quotas"), dict) \
        and isinstance(data.get("servers"), list)
    return data if ok else None


def _when(data):
    """Collection time as UTC seconds: "ts" when the copy has it, else its "time" string read as local time."""
    if isinstance(data.get("ts"), (int, float)):
        return float(data["ts"])
    try:
        return dt.datetime.strptime(data.get("time", ""), "%Y-%m-%d %H:%M").timestamp()
    except (TypeError, ValueError):
        return 0.0


def load(now=None, fetch=_fetch):
    """The newest arbutus.json with "asof" (date) and "stale" (older than STALE_DAYS) added, or None. The published
    copy is asked first (when an address is configured) and, if newer than the saved one, saved for the next reader
    and for the hours when the publisher is unreachable."""
    data = c.newest_stats(STATS_NAME)
    far = fetch_remote(fetch)
    if far and (not data or _when(far) > _when(data)):
        c._save_stats(STATS_NAME, far)
        data = far
    if not data or "time" not in data:
        return None
    if isinstance(data.get("ts"), (int, float)):
        data["time"] = dt.datetime.fromtimestamp(data["ts"]).strftime("%Y-%m-%d %H:%M")   # the reader's local time
    try:
        t = dt.datetime.strptime(data["time"], "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    now = now or dt.datetime.now()
    data["asof"] = data["time"][:10]
    data["stale"] = (now - t) > dt.timedelta(days=STALE_DAYS)
    return data
