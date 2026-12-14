# Fir dashboard: Arbutus section on the Lab page

Date: 2026-12-11. Status: requested by Fang in conversation, implemented with this spec.

## Goal

Show the lab's Arbutus project (the Alliance OpenStack cloud) on the Lab page next to the Fir figures, so the
PI and Steve can see at a glance how much of the cloud allocation is in use and which VMs hold it: quota bars,
a VM table, and one stacked bar each for vCPUs and RAM by VM.

## Not in scope

- In-guest usage (CPU load, memory used, disk used inside each VM). That needs an agent on every VM and the lab
  has access to only one of them. Possible later step: a small exporter on each VM writing a line to a shared
  place, merged into `arbutus.json` by the refresh script.
- VM owners. The OpenStack API does not expose who created another member's VM through a member-role
  application credential (`user_id` on a server is the creator only with admin rights), so no owner column.
- Anything that writes to the cloud. The credential has the member role but the code only ever sends GETs after
  the one POST that gets a token.
- A Me-page view. Nothing on Arbutus is per user.

## Data source and where it runs

The OpenStack REST API, read with `urllib` only (the repo is standard library only; no openstacksdk).

- **Auth.** Keystone v3, `POST https://arbutus.cloud.computecanada.ca:5000/v3/auth/tokens` with
  `{"auth": {"identity": {"methods": ["application_credential"], "application_credential": {"id": …, "secret": …}}}}`.
  The reply carries the token in the `X-Subject-Token` header and the service catalog in the body; the public
  endpoints of `compute` (Nova), `volumev3` (Cinder), `network` (Neutron) and `image` (Glance) come from that
  catalog, so nothing but the auth URL is hard-coded. The credential file may carry an optional `auth_url` key
  for the day the hostname changes (the Horizon download already uses `identity.arbutus.alliancecan.ca`).
- **Credential.** Only in `~/.firdash/arbutus-appcred.json` (mode 600, keys `id` and `secret`), the application
  credential named `arbutus_dashboard` in Horizon. Never in the repo: `.gitignore` lists `arbutus-appcred.json`,
  `*-openrc.sh` and `clouds.yaml` (the two files Horizon offers for download hold the secret too). It is read
  from the home directory only, never from, copied to or documented under the shared repo folder
  `/project/def-kanj241/A04_GAIG_pipelines/fir-dashboard`, which the whole group can read. A
  credential file readable by group or others is refused with a message that says to chmod 600 it. Error
  messages never include the secret or a response body (the auth reply could echo the request).
- **Where.** Same nightly-source pattern as the nearline scan: `bin/firdash-refresh-stats` on a login node
  (login nodes reach the API; compute nodes, where the dashboard runs, must never call it) writes
  `var/stats/arbutus.json` in the shared copy with a `time` stamp, through the same `_save_stats` as the
  nearline copies (shared folder first, `~/.firdash/stats/` fallback). Only one person needs the credential;
  everyone else reads the saved JSON. If the credential file is missing when the refresh runs, the Arbutus
  part is skipped with one line on stdout and the previous `arbutus.json` stays. If the API fails, one line on
  stderr, previous file kept. The nearline part runs first and is never affected.
- **Pages** only read the file (`arbutus.load()`, cached on the 5-minute clock like everything else) and show
  "as of <date>". Missing file: one card "Arbutus · no data yet" with the refresh command. Older than 2 days:
  the cards still show the data, titled "as of <date>", with a stale warning under the quota chart.

## What is collected (per project, one file)

| Field | API |
|---|---|
| vCPUs, RAM, instances used vs quota | Nova `GET /limits` (`totalCoresUsed`/`maxTotalCores`, `totalRAMUsed`/`maxTotalRAMSize`, `totalInstancesUsed`/`maxTotalInstances`) |
| volume GB and volume count used vs quota | Cinder `GET /limits` (`totalGigabytesUsed`/`maxTotalVolumeGigabytes`, `totalVolumesUsed`/`maxTotalVolumes`) |
| floating IPs used vs quota, and the list | Neutron `GET /v2.0/quotas/<project>/details.json` (`floatingip.used`/`limit`), `GET /v2.0/floatingips` (address, attached or not) |
| servers | Nova `GET /servers/detail`: name, status, flavor id, image id, addresses (`OS-EXT-IPS:type` fixed = private, floating), created, attached volume ids |
| flavor vCPU, RAM, root disk | Nova `GET /flavors/<id>`, once per distinct id |
| image name | Glance `GET /v2/images/<id>` for image-booted VMs; for boot-from-volume VMs the `volume_image_metadata.image_name` of the attached bootable volume. A deleted image reads "(deleted image)" |
| attached volumes with sizes | Cinder `GET /volumes/detail`, matched to servers by `attachments[].server_id` |

A quota limit of -1 means unlimited and is shown as such (no percentage).

`var/stats/arbutus.json`:

```
{"time": "2026-12-11 03:05", "project": {"id": "…", "name": "def-…"},
 "quotas": {"vcpus": {"used": 40, "limit": 64}, "ram_mb": {…}, "instances": {…},
            "gigabytes": {…}, "volumes": {…}, "floating_ips": {…}},
 "floating_ips": [{"address": "206.12.x.y", "attached": true}, …],
 "servers": [{"id": "…", "name": "gaig-web", "status": "ACTIVE", "flavor": "p8-12gb", "vcpus": 8, "ram_mb": 12288,
              "root_gb": 0, "disk_gb": 120, "image": "Ubuntu-24.04", "private": ["192.168.1.5"],
              "floating": ["206.12.x.y"], "created": "2025-03-04T10:11:12Z",
              "volumes": [{"name": "gaig-web-root", "size_gb": 20}, …]}, …]}
```

`disk_gb` is the sum of attached volume sizes; `root_gb` is the flavor's root disk when the VM booted from an
image (0 for boot-from-volume VMs), shown added to the disk column with the split in the tooltip.

## Shown on the Lab page (new section "Arbutus cloud", after Jobs)

1. **Arbutus quotas · as of <date>**: five bars, vCPUs, RAM, volume space, instances, floating IPs, each
   used/quota in the same style as the Space quota chart (0-100 %, amber at 85 %, red at 95 %, red dashed
   line at 95 %). Under it: the project name, the count of floating IPs not attached to any VM, and the stale
   warning when the file is older than 2 days.
2. **Arbutus vCPUs and RAM by VM**: two stacked bars, vCPUs and RAM, one segment per VM in the VM's colour,
   scaled to the quota so the empty part of the track is what is free; the VM name under each segment that is
   wide enough; VMs that are not ACTIVE are hatched (they still hold the quota). Legend of VMs.
3. **Arbutus VMs · N**: table with name (image name as tooltip), status, flavor, vCPU, RAM, disk (volumes +
   root disk), floating IP, age (from `created`). Rows that are not ACTIVE are amber, ERROR rows red.

No KPI tile and no alert line: the quota bars carry the colour.

## Code layout

```
firdash/arbutus.py      NEW: credential(), Client (auth + catalog), collect(), refresh(), load()
firdash/collectors.py   newest_stats(name) shared by nearline_scan() and arbutus.load()
firdash/panels.py       arbutus_quota_chart, arbutus_alloc_chart, arbutus_vm_table, arbutus_cards, age_text
firdash/lab.py          the section
firdash/render.py       CSS for the highlighted table rows
bin/firdash-refresh-stats   the Arbutus step after the nearline scan
tests/test_arbutus.py   collector tests against tests/fixtures/arbutus/*.json (trimmed, invented API replies)
tests/test_panels.py, tests/test_pages.py   chart, table and page tests
```

`bin/firdash-jupyter-setup` is not touched (it already calls the refresh script, which now also does Arbutus
when the credential is present; on anyone else's account it prints the one-line skip).

## Testing

- Collector: `collect()` against a fake fetcher that serves the fixture replies keyed by URL path: quotas,
  servers with flavor, image, addresses, volumes and disk sums, boot-from-volume image name, flavor lookups
  once per id, unlimited quota, a deleted image. Auth error text never contains the secret. `credential()`:
  missing file is None, bad mode is refused. `load()`: none, fresh, stale, newest copy wins. `refresh()`
  without a credential writes nothing.
- Panels: quota bars with percentages and the 95 % line; allocation bars hatched for SHUTOFF; table row
  classes and the age text.
- Page: the section and its three cards appear with "as of"; no file gives the "no data yet" card; a stale
  file gives the warning; a broken file gives a "no data ·" card, not an exception.
- Manual, on Fir: run the refresh script on a login node, then `bin/firdash --html lab.html` and check the
  section at desktop and phone widths.

## Amendment, 2026-12-11 (same day): automatic 5-minute update

Fang asked for the section to update by itself on the 5-minute clock. Checked first: Fir compute nodes reach
both Keystone hostnames (HTTP 200 from a compute node), so the rule above, "the dashboard never calls the API",
is replaced by this one: the dashboard of a member who holds the credential file collects and saves
`arbutus.json` on every beat of the page clock (`server.tick()` -> `arbutus.auto_refresh()`, before the pages
are rebuilt) and once at start-up. Every other member's dashboard finds no credential, makes no call, and only
reads the file. A failed call is one line on stderr and leaves the previous file. The Lab page reads the file
uncached, and the titles show the collection time, not just the date. Limit: with no credential holder's
dashboard running nothing updates (the 3 h JupyterHub session ends); the cards then keep the last state and its
time. An always-on writer would need the credential somewhere that runs unattended (for example cron on the
gaig VM publishing the JSON for the dashboards to fetch); not done here. The shared copy's path is now
`/project/def-kanj241/A04_GAIG_pipelines/fir-dashboard` (the old C01_pipelines path is a symlink to it).

## Amendment 2, 2026-12-11: always-on publisher on the gaig VM

Fang does not want the update to depend on anyone's dashboard session. So: cron on the gaig VM (always on, inside
the same Arbutus project, reaches Keystone) runs `bin/firdash-arbutus-publish` every 5 minutes as the no-login
user `firdash`, which holds its own copy of the credential (mode 600) and writes
`/var/www/fir-gaig/arbutus-<40 hex>/data.json`. nginx already serves that web root over HTTPS with no directory
listing, so its configuration is unchanged. Dashboards read the address from `var/stats/arbutus-url` (outside
git, group-only folder), fetch it in `arbutus.load()` on every Lab rebuild, save a newer copy to
`var/stats/arbutus.json` and fall back to the saved copy when the fetch fails or the reply has the wrong shape.
The data carries `ts` (UTC seconds): the VM clock is UTC and Fir's is not, so readers compare `ts` and show it
in their own local time. Trade-offs accepted: a second copy of the credential, on the VM (root there can read
it; root there administers VMs of this same project anyway); the VM list (names, flavors, addresses) is
readable by anyone who learns the address, which is why it is an unguessable path kept out of git.

## Amendment 3, 2026-12-11: volumes, trend, open ports, credential expiry

Asked for by Fang after the first real data showed volume space at 94 % and volumes at 8 of 10.

- **Volumes** (`data["volumes"]`, from the same Cinder `/volumes/detail`): name (unnamed ones as "unnamed" + the
  first 8 characters of the id), size, attached VM names, status, bootable, created. Card "Arbutus volumes":
  biggest first, unattached rows amber with their total, since they hold quota for nothing.
- **Trend** (`data["history"]`): one point per UTC day, `{"d", "q": {quota: [used, limit]}}`, today's point
  replaced at every collection, carried over from the previous copy by whoever writes (`with_history`), capped
  at 400 days. Card "Arbutus quota trend": % of quota per day for the five quotas, last 90 days; from 7 points
  on, a sentence with the growth of volume space per day and the days left at that rate. It starts on the day
  of this change; there is no older data to backfill.
- **Open ports** (`server["open"]`, from Neutron `/v2.0/security-groups` joined to each server's group names):
  ingress rules that admit 0.0.0.0/0 or ::/0. Card "Arbutus ports open to the internet": public VMs first; a
  public VM with more than tcp 22, 80, 443 and icmp open is amber; a VM without a floating IP is marked not
  reachable. Rules limited to a prefix or another group are not listed.
- **Credential expiry** (`data["credential"]`, Keystone
  `/v3/users/<user>/application_credentials/<id>`): shown under the quota chart and as an "Arbutus" row in the
  sidebar, amber in the last 14 days, red once expired.

The security-group and credential lookups are optional: if either fails the rest is still collected and the
card or note says the copy has no such data.

## Amendment 4, 2026-12-11: usage inside the VMs, starting with the gaig VM

The first version left in-guest usage out. Fang asked for it, at least for the VM the lab controls. OpenStack
does not expose it to a member (Nova diagnostics is admin-only), so it is measured inside the VM:
`firdash/guest.py` reads `/proc/stat` (CPU averaged between two runs, counters kept in a state file),
`/proc/meminfo` (total minus MemAvailable), `statvfs` of the real filesystems of 1 GB or more except /boot, and
`nvidia-smi` when present, and finds its own server id from the metadata service. The publisher, which already
runs on the gaig VM every 5 minutes, adds that reading as `data["usage"][<server id>]` (`--guest DIR`) and merges
any `DIR/usage/*.json` another VM delivers, dropping readings older than 15 minutes. Card "Arbutus usage inside
the VMs": one bar per VM and measure as % of what the VM has, same colours and 95 % line as the quota bars; VMs
with no reading are named under the chart. Not done: delivery from the other three VMs (needs a login on each
and a way in, for example an scp key restricted to that one folder).

## Amendment 5, 2026-12-14: trimmed after a first look

Fang's review: the trend card is removed from the page (the daily `history` is still recorded in the data, so it
can return); the allocation bars no longer print VM names under the segments (the legend has them); the VM table
drops vCPU, RAM (in the chart above; now the flavor's tooltip) and Disk (in the volumes card). Titles carry no
time since 2026-12-11.

## Amendment 6, 2026-12-14: no repeated figures; project, then VMs, then single VM

Fang's rule: nothing shown twice, and the cards run from the whole project to the VMs to one VM. Five cards:
quotas; vCPUs and RAM by VM; VMs (now with "Public address" and "Open to the internet", so the separate ports
card is gone); disks by VM (replaces the flat volume list: each VM's volumes with sizes and a total, then the
unattached volumes in amber, then the project total against the quota); usage inside the VMs. The trend
function is deleted; `history` is still written.

## Amendment 7, 2026-12-14: rings and one card per VM

Fang found the section visually monotonous (bars and tables only) and asked for circular charts and an easier
read. Now: "Arbutus quotas" is five rings (`charts.donut`, % in the middle, used of quota below, same 85/95 %
colours); "Arbutus allocation by VM" is three rings (vCPUs, RAM, volume space) segmented by VM with the free
part left dark, unattached volumes as a grey segment and listed below; then one card per VM (status dot in
the VM's ring colour, chips for size, address, open ports and age, a strip for its volumes with the parts
named, and rings for in-guest CPU, memory and disks when the VM reports them). No tables remain. Checked with
headless-Chrome screenshots of the real data at desktop and phone widths. The Lab rule "no full-width cards"
still holds: every VM is an ordinary grid card.

## Rollback

Delete `var/stats/arbutus.json` (the card says "no data yet") or revert the commit; no other data format
changes.
