import json
import os
import tempfile
import unittest
from types import SimpleNamespace

from firdash import guest

STAT1 = "cpu  100 0 100 800 0 0 0 0 0 0\ncpu0 1 1 1 1\n"
STAT2 = "cpu  150 0 150 1650 50 0 0 0 0 0\n"      # +100 busy of +1000 total since STAT1 (iowait counts as idle)
MEM = "MemTotal:        6065760 kB\nMemFree:          200000 kB\nMemAvailable:    4826532 kB\nBuffers: 1 kB\n"
MOUNTS = ("/dev/vda1 / ext4 rw 0 0\n/dev/vdb /mnt/data ext4 rw 0 0\n/dev/vda13 /boot ext4 rw 0 0\ntmpfs /run tmpfs rw 0 0\n"
          "/dev/vda1 /snap/x ext4 ro 0 0\n/dev/vdc /tiny ext4 rw 0 0\n")


class GuestTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def test_cpu_percent_is_the_average_between_two_calls(self):
        state = os.path.join(self.dir.name, "cpu.state")
        self.assertIsNone(guest.cpu_percent(STAT1, state))                 # first call: nothing to compare with
        self.assertEqual(guest.cpu_percent(STAT2, state), 10.0)
        self.assertIsNone(guest.cpu_percent(STAT1, state))                 # counters went backwards (reboot): no figure

    def test_meminfo_uses_memavailable(self):
        self.assertEqual(guest.meminfo(MEM), (1210, 5924))

    def test_disks_skip_boot_pseudo_duplicates_and_tiny(self):
        gb = 2**30
        sizes = {"/": (96, 82), "/mnt/data": (2900, 1500), "/tiny": (0.5, 0.1)}
        def statvfs(path):
            total, free = sizes[path]
            return SimpleNamespace(f_blocks=int(total * gb / 4096), f_bfree=int(free * gb / 4096), f_frsize=4096)
        self.assertEqual(guest.disks(MOUNTS, statvfs), [{"mount": "/", "used_gb": 14.0, "total_gb": 96.0},
                                                        {"mount": "/mnt/data", "used_gb": 1400.0, "total_gb": 2900.0}])

    def test_gpus(self):
        self.assertEqual(guest.gpus(lambda: "35, 2048, 8192\n90, 8000, 8192\n"),
                         [{"util": 35.0, "mem_used_mb": 2048.0, "mem_total_mb": 8192.0}, {"util": 90.0, "mem_used_mb": 8000.0, "mem_total_mb": 8192.0}])
        def missing():
            raise FileNotFoundError("nvidia-smi")
        self.assertEqual(guest.gpus(missing), [])

    def test_merge_keeps_fresh_samples_with_a_uuid(self):
        folder = os.path.join(self.dir.name, "usage")
        os.mkdir(folder)
        for name, obj in (("a.json", {"uuid": "vm-a", "ts": 1000}), ("old.json", {"uuid": "vm-old", "ts": 1}),
                          ("anon.json", {"ts": 1000}), ("notes.txt", {"uuid": "x", "ts": 1000})):
            with open(os.path.join(folder, name), "w") as f:
                json.dump(obj, f)
        with open(os.path.join(folder, "bad.json"), "w") as f:
            f.write("{")
        out = guest.merge({"uuid": "me", "ts": 1000}, folder, now=1100)
        self.assertEqual(sorted(out), ["me", "vm-a"])
        self.assertEqual(sorted(guest.merge({"uuid": "me", "ts": 1000}, os.path.join(self.dir.name, "none"), now=1100)), ["me"])

    def test_sample_on_this_machine(self):
        if not os.path.exists("/proc/stat"):
            self.skipTest("not Linux")
        s = guest.sample(os.path.join(self.dir.name, "cpu.state"), uuid="here")
        self.assertEqual(s["uuid"], "here")
        self.assertGreater(s["mem_total_mb"], 0)
        self.assertGreater(s["cores"], 0)


if __name__ == "__main__":
    unittest.main()
