"""What a VM knows about itself and OpenStack cannot tell: CPU, memory, disk and GPU actually in use.

Runs inside the VM (standard library only, Linux): sample() reads /proc and statvfs. The Arbutus publisher on the
gaig VM adds its own sample to the published JSON under data["usage"][<server uuid>], and merges any other VM's
sample dropped as a JSON file into its usage folder (see bin/firdash-arbutus-publish).
"""
import json
import os
import subprocess
import time
import urllib.request

FS_TYPES = {"ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "f2fs"}
MAX_AGE = 900   # a sample older than this is not shown as current


def _cpu_times(text):
    """(busy, total) jiffies from the first line of /proc/stat."""
    f = [int(x) for x in text.splitlines()[0].split()[1:]]
    idle = f[3] + (f[4] if len(f) > 4 else 0)
    return sum(f) - idle, sum(f)


def cpu_percent(stat_text, state_path, now=None):
    """Average CPU use (all cores, 0-100) since the previous call, from the counters kept in state_path; None on
    the first call. Averaging over the whole interval is why this beats an instantaneous reading."""
    busy, total = _cpu_times(stat_text)
    prev = None
    try:
        with open(state_path) as f:
            prev = json.load(f)
    except (OSError, ValueError):
        pass
    try:
        with open(state_path, "w") as f:
            json.dump({"busy": busy, "total": total, "t": now or time.time()}, f)
    except OSError:
        pass
    if not prev or total <= prev.get("total", 0):
        return None
    return round(100 * (busy - prev["busy"]) / (total - prev["total"]), 1)


def meminfo(text):
    """(used_mb, total_mb): total minus MemAvailable, the figure `free` calls used + unreclaimable."""
    kv = {l.split(":")[0]: int(l.split()[1]) for l in text.splitlines() if ":" in l and len(l.split()) > 1}
    total, avail = kv.get("MemTotal", 0), kv.get("MemAvailable", kv.get("MemFree", 0))
    return round((total - avail) / 1024), round(total / 1024)


def disks(mounts_text, statvfs=os.statvfs):
    """[{"mount", "used_gb", "total_gb"}] for real filesystems of 1 GB or more, /boot left out, one row per device."""
    out, seen = [], set()
    for line in mounts_text.splitlines():
        p = line.split()
        if len(p) < 3 or p[2] not in FS_TYPES or p[0] in seen or p[1].startswith("/boot"):
            continue
        try:
            st = statvfs(p[1])
        except OSError:
            continue
        total = st.f_blocks * st.f_frsize
        if total < 2**30:
            continue
        seen.add(p[0])
        out.append({"mount": p[1], "used_gb": round((st.f_blocks - st.f_bfree) * st.f_frsize / 2**30, 1), "total_gb": round(total / 2**30, 1)})
    return sorted(out, key=lambda d: d["mount"])


def gpus(run=None):
    """[{"util", "mem_used_mb", "mem_total_mb"}] from nvidia-smi; [] when there is no GPU or no driver."""
    run = run or (lambda: subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"],
                                         capture_output=True, text=True, timeout=10).stdout)
    try:
        rows = [[float(x) for x in l.split(",")] for l in run().splitlines() if l.strip()]
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    return [{"util": r[0], "mem_used_mb": r[1], "mem_total_mb": r[2]} for r in rows if len(r) == 3]


def server_uuid():
    """This VM's OpenStack id from the metadata service, or None."""
    try:
        with urllib.request.urlopen("http://169.254.169.254/openstack/latest/meta_data.json", timeout=5) as r:
            return json.load(r).get("uuid")
    except Exception:  # noqa: BLE001
        return None


def sample(state_path, uuid=None):
    """One reading of this machine: {"uuid", "ts", "cores", "cpu_pct"|None, "load1", "mem_used_mb", "mem_total_mb",
    "disks": [...], "gpus": [...]}."""
    with open("/proc/stat") as f:
        cpu = cpu_percent(f.read(), state_path)
    with open("/proc/meminfo") as f:
        used, total = meminfo(f.read())
    with open("/proc/mounts") as f:
        dk = disks(f.read())
    return {"uuid": uuid or server_uuid(), "ts": int(time.time()), "cores": os.cpu_count() or 0, "cpu_pct": cpu,
            "load1": round(os.getloadavg()[0], 2), "mem_used_mb": used, "mem_total_mb": total, "disks": dk, "gpus": gpus()}


def merge(local, folder, now=None):
    """{uuid: sample} from this VM's own sample plus every *.json another VM delivered into `folder`; samples
    without a uuid or older than MAX_AGE are dropped."""
    now = now or time.time()
    found = [local] if local else []
    try:
        names = sorted(os.listdir(folder)) if folder else []
    except OSError:
        names = []
    for n in names:
        if n.endswith(".json"):
            try:
                with open(os.path.join(folder, n)) as f:
                    found.append(json.load(f))
            except (OSError, ValueError):
                continue
    return {s["uuid"]: s for s in found if isinstance(s, dict) and s.get("uuid") and now - (s.get("ts") or 0) <= MAX_AGE}
