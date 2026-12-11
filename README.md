# fir_interface

Dark-theme web dashboard for resource limits on the Alliance **Fir** cluster. Standard library only, so no install is needed.

Pages: **Lab** (every group you belong to: quotas, who uses the space, core-hours and GPU-hours per month, queue
wait, fairshare, cluster load, jobs by member) and **Me** (your /home and /scratch, your share of group storage,
your jobs, efficiency, pending and problem jobs with hints). One control: the "last N days" window (7 or 30;
Lab defaults to 30, Me to 7). URL: `?page=lab|me&days=N`.

Shows:
- Storage quotas (space + file count) for every def-/rrg- group you belong to, plus /home and /scratch
- /project and /nearline usage per user (tape-only hatched)
- Cluster cores busy/idle by node type, and fairshare per account
- Job tiles; the Lab problem-job table is collapsed, the Me pending and problem tables are open
- Pending jobs with Slurm's expected start time and the reason in plain words
- Job efficiency: peak memory vs requested and CPU efficiency per job name, idle core-hours
- CPU core-hours and GPU-hours per member per calendar month (sreport), queue wait per week (median and 90th percentile)
- The lab's **Arbutus** cloud project (Alliance OpenStack): quota bars (vCPUs, RAM, volume space, instances, floating IPs),
  a VM table (status, flavor, vCPU, RAM, disk, floating IP, age), vCPUs / RAM stacked by VM, every volume with the
  VM it is attached to (unattached ones flagged), the quota trend per day with a forecast for volume space, the
  ports each VM opens to the internet, and the credential's expiry date (also in the sidebar); collected every 5 min

Data comes from `diskusage_report`, `lfs quota` (per-group project ID; `df` misreports /nearline file counts), the nightly robinhood stats behind `diskusage_rbh` (`/project/.stats`, `/nearline/.stats`), `sinfo`, `squeue`, `sshare`, `sacct` and `sreport`. Every live source (lfs quota, squeue, sshare, sacct, sreport) is refreshed on one clock, every 5 min, the pages are rebuilt on that clock, and an open page reloads itself on it too, so nothing live is more than 5 min old. Nightly sources (robinhood stats, the nearline scan, the my-files scan) show their own date. The Me page's "My files in /project" card also measures the member's own top-level folder (`/project/<group>/<user>/`) against the lab rule of 1 TiB per member, from the same on-demand scan. The Lab page's Jobs section names members only for what runs now, completed jobs and efficiency; failed jobs are listed only on each member's own Me page (a cancel is not a problem, and JupyterHub sessions are left out).

## For lab members

Everyone runs it under their own account and sees their own quotas, jobs and fairshare, plus the per-user
storage of the groups they belong to. The shared copy for **def-kanj241** members is
`/project/def-kanj241/A04_GAIG_pipelines/fir-dashboard`.

**Web link:** open <https://fir.gaig.ca> and click **Open dashboard**. It signs in with your Fir account + Duo and
starts a small JupyterHub session (1 core, 2 GB, 3 h, `def-kanj241_cpu`; no Server Options form); the dashboard
opens by itself in 30–60 s. The session ends after 3 hours (jobs over 3 h go to a slow partition on Fir and can
queue for hours; the hub form allows at most 5 h); if one is already running it is reused.

One-time setup, on Fir (SSH, or a Terminal in JupyterLab):

```bash
/project/def-kanj241/A04_GAIG_pipelines/fir-dashboard/bin/firdash-jupyter-setup
```

then stop any running JupyterHub server once: open <https://jupyterhub.fir.alliancecan.ca/hub/home> (or, inside
JupyterLab, File → Hub Control Panel) and click **Stop My Server**. Do this again whenever the dashboard code is
updated, since a running server keeps the old code; a new browser window does not help. It adds a "Fir dashboard"
launcher to your own sessions, keeps the Alliance launchers, never overwrites a `~/.jupyter/jupyter_server_config.py`
it did not write, and is undone with `--remove`. Without it the button ends in "404 Not Found".

Short link: <https://fir.gaig.ca/direct>. After the click the address bar shows jupyterhub.fir.alliancecan.ca: the
dashboard runs there, and Fir JupyterHub cannot be embedded in or proxied through another site. fir.gaig.ca is a static
page on the gaig VM (nginx, `/var/www/fir-gaig`, `/etc/nginx/sites-available/fir-redirect`); it holds no data.

JupyterHub sessions run on compute nodes, where /nearline is not mounted. The dashboard then uses a copy of the
nightly /nearline stats kept in the shared folder `var/stats/` of the member copy (the /nearline card says "login-node
copy of <date>"). `bin/firdash-refresh-stats`, run on a login node (SSH), refreshes it and also runs our own /nearline scan (owner, size
and tape state of every file; one to five minutes; stored as `var/stats/nearline-scan-<group>.json`). Pages only read
the saved scan, never scan themselves. When a
scan exists the /nearline charts use it instead of the nightly stats, and the Lab page shows "/nearline by state" and
"Files not yet on tape". The setup command does the same refresh. Compute
nodes cannot see /nearline, so a Slurm job cannot do this, but a daily cron entry on login1 can
(`crontab -e`, add `0 3 * * * /project/def-kanj241/A04_GAIG_pipelines/fir-dashboard/bin/firdash-refresh-stats`;
Alliance writes the nightly files at about 01:00). A home-folder copy in `~/.firdash/stats/` is the fallback when
the shared folder is not writable.

### Arbutus (cloud) data

The Lab page ends with an "Arbutus cloud" section. The project is read through the OpenStack REST API (Keystone,
Nova, Cinder, Neutron, Glance; `urllib` only) and saved as `var/stats/arbutus.json` next to the nearline copies;
the cards show "as of <date time>" (a file older than 2 days is marked stale; no file gives a "no data yet" card).
It updates by itself, with nobody logged in anywhere: cron on the gaig VM runs `bin/firdash-arbutus-publish` every
5 minutes and writes the JSON into the fir.gaig.ca web root under a folder with an unguessable name. Every
dashboard fetches that address when it rebuilds the Lab page (5-minute clock), keeps the newest copy in
`var/stats/arbutus.json`, and falls back to it when the VM cannot be reached. The address is in
`var/stats/arbutus-url` of the shared copy (one line, https; outside git, readable by the group only). Do not
put it in the repo, an issue or a chat: whoever has it can read the VM list. A dashboard whose own user holds
the credential on Fir also collects directly on the same clock, and `bin/firdash-refresh-stats` does so by hand;
neither is needed while the VM job runs.

On the VM (`gaig-interface-basic`): the no-login system user `firdash` owns the credential
(`/var/lib/firdash-arbutus/.firdash/arbutus-appcred.json`, mode 600) and the output folder
(`/var/www/fir-gaig/arbutus-<token>/data.json`); the code is a copy of `bin/firdash-arbutus-publish` and
`firdash/{__init__,arbutus,collectors,guest}.py` under `/opt/firdash-arbutus` (copy them again after changing the
collector); the schedule is `/etc/cron.d/firdash-arbutus`, errors go to `/var/lib/firdash-arbutus/publish.log`.
Remove: `rm /etc/cron.d/firdash-arbutus`, `rm -r /var/www/fir-gaig/arbutus-* /opt/firdash-arbutus`,
`userdel -r firdash`. When the credential expires, replace the file there (and on Fir, if kept).

Only one member needs the credential; everyone else reads the saved file. It is an OpenStack **application
credential** (named `arbutus_dashboard`) and lives only in `~/.firdash/arbutus-appcred.json` of that member's
home directory, never in the repo and never in the shared folder:

```json
{"id": "<application credential id>", "secret": "<application credential secret>"}
```

Create it in Horizon (<https://arbutus.cloud.computecanada.ca>): **Identity → Application Credentials → Create
Application Credential**, name `arbutus_dashboard`, role **member**, set an expiry, create, and copy the ID and
secret into the file above (`chmod 600 ~/.firdash/arbutus-appcred.json`; the refresh script refuses a file others can
read). Do not keep the `clouds.yaml` or `openrc.sh` Horizon offers: they hold the same secret, and `.gitignore`
lists them so they can never land in the repo. An optional `"auth_url"` key overrides the Keystone URL
(`https://arbutus.cloud.computecanada.ca:5000/v3`). When the credential expires, create a new one and replace the
file. The credential is read-only in practice (member role, only GETs after the token request), and nothing on
Arbutus is per user, so there is no Me-page view. In-guest usage (CPU load, memory and disk used inside each VM)
is collected only for VMs that report it. Today that is the gaig VM itself: the publisher is started with
`--guest /var/lib/firdash-arbutus` and adds its own reading (`firdash/guest.py`: CPU averaged between runs, memory,
each disk, GPUs if any) under `usage`. Another VM joins by running the same sampler and delivering its JSON into
`/var/lib/firdash-arbutus/usage/<name>.json` on the gaig VM within 15 minutes; that delivery is not set up for any
VM yet. The card names the VMs that do not report.

## Usage

```bash
bin/firdash                      # default: private socket ~/.firdash/dash.sock (only you can open it)
bin/firdash --port 8765          # alternative: 127.0.0.1:8765 with a password page
bin/firdash --days 30            # default job-history window
bin/firdash --html lab.html              # static snapshot of the Lab page, no server
bin/firdash --html me.html --page me     # same for the Me page
```

**Socket mode (default).** No password: the socket file is mode 600, so other users on the login node
cannot connect, and the only way in from your PC is an SSH tunnel, which needs your Duo login:

```bash
ssh -N -L 18765:/home/$USER/.firdash/dash.sock $USER@login1.fir.alliancecan.ca   # use the node it runs on
```

then open http://localhost:18765. Pick any local port Windows allows (8765 can be reserved on Windows/WSL).

**Port mode (`--port`).** Works with the VS Code PORTS tab. The page asks for a password, generated on first
start in `~/.config/firdash/password` (mode 600); edit that file to change it (read at every sign-in) or set
`FIRDASH_PASSWORD` before starting. `/logout` signs out.

Reload the page to refresh (storage, monthly usage, queue wait and efficiency are cached 10 min, queue and job lists 60 s).

## Layout

![data flow](docs/architecture.svg)

```
bin/firdash            launcher (symlink into ~/bin to put it on PATH)
firdash/collectors.py  runs the cluster commands and parses their output
firdash/arbutus.py     Arbutus (OpenStack) API client, nightly collection and the reader of the saved copy
firdash/cache.py       TTL cache, storage bundle
firdash/panels.py      cards and charts
firdash/lab.py         the Lab page
firdash/me.py          the Me page
firdash/charts.py      SVG bar / column charts
firdash/render.py      shell: tabs, days select, CSS
firdash/server.py      CLI + HTTP server
```
