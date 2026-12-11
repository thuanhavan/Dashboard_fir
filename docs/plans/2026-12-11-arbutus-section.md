# Arbutus Section Implementation Plan

**Goal:** Add an "Arbutus cloud" section to the Lab page from a nightly `var/stats/arbutus.json` written by
`bin/firdash-refresh-stats` through the OpenStack REST API, per `docs/specs/2026-12-11-arbutus-section-design.md`.

**Architecture:** One new module `firdash/arbutus.py` holds the API client (urllib, application credential),
the collection and the reader. The refresh script calls `arbutus.refresh()` after the nearline scan. Panels
get three Arbutus chart/table builders and `lab.py` adds the section through `safe()`, so a missing, stale
or broken file never takes the page down.

**Tech Stack:** Python 3.11+ standard library only. Tests with `unittest`
(`python3 -m unittest discover -s tests -v`).

## Global constraints

- Standard library only; `urllib.request` for HTTP, `json` for the bodies.
- The credential is read from `~/.firdash/arbutus-appcred.json` only; never from an environment variable or
  the repo; refused unless mode 600. `.gitignore` carries `arbutus-appcred.json`, `*-openrc.sh`, `clouds.yaml`.
- The dashboard process never calls the API: only `bin/firdash-refresh-stats` does, on a login node.
- Dark theme, 5-minute rebuild clock and the "as of <date>" convention for nightly sources stay as they are.
- `bin/firdash-jupyter-setup` is not changed.
- Commit messages end with `Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>`.

## Tasks

### Task 1: ignore the credential files, write spec and plan

- [x] `.gitignore`: `arbutus-appcred.json`, `*-openrc.sh`, `clouds.yaml`.
- [x] `docs/specs/2026-12-11-arbutus-section-design.md`, this plan.

### Task 2: collector (`firdash/arbutus.py`) with fixtures and tests

- [ ] `tests/fixtures/arbutus/`: trimmed, invented replies: `token.json` (catalog + project, no token),
      `nova_limits.json`, `cinder_limits.json`, `neutron_quota.json`, `neutron_floatingips.json`,
      `nova_servers.json` (three VMs: ACTIVE image-booted with a floating IP, SHUTOFF boot-from-volume, ERROR
      with a deleted image), `nova_flavor_<id>.json`, `cinder_volumes.json`, `glance_image_<id>.json`.
- [ ] `tests/test_arbutus.py`: `tokens_url()` normalisation; `credential()` (missing → None, group-readable →
      RuntimeError, ok → dict); `Client` + `collect()` against a fake fetcher keyed by path (quotas, servers,
      disk sums, image from volume metadata, deleted image, flavor fetched once per id, unlimited quota);
      auth failure message free of the secret; `load()` (none / fresh / stale / newest); `refresh()` without a
      credential writes nothing and returns the skip line.
- [ ] `firdash/collectors.py`: `newest_stats(name)` used by `nearline_scan()`.
- [ ] `firdash/arbutus.py`: `CRED`, `AUTH_URL`, `STALE_DAYS`; `tokens_url`, `credential`, `_fetch`, `Client`,
      `collect`, `refresh`, `load`.

### Task 3: refresh script

- [ ] `bin/firdash-refresh-stats`: after the nearline loop, `arbutus.refresh()` in its own try; missing
      credential prints the one-line skip; an API error goes to stderr; previous file kept in both cases.

### Task 4: panels and the Lab section

- [ ] `firdash/panels.py`: `age_text`, `vm_colors`, `arbutus_quota_chart`, `arbutus_alloc_chart`,
      `arbutus_vm_table`, `arbutus_cards`.
- [ ] `firdash/render.py`: CSS `tr.warn td`, `tr.crit td`.
- [ ] `firdash/lab.py`: gather `arb` through `cached("arbutus", CACHE_TTL, arbutus.load)`; section
      "Arbutus cloud" after Jobs.
- [ ] `tests/test_panels.py`, `tests/test_pages.py`: chart, table, section, missing, stale and broken cases.

### Task 5: docs

- [ ] `README.md`: Arbutus paragraph (what, where it runs, the credential and how to create it in Horizon).
- [ ] `docs/dashboard-guide.md`: source table row and a section for the three cards.

### Task 6: verify and commit

- [ ] `python3 -m unittest discover -s tests` green; `python3 -m py_compile` on the new files.
- [ ] One commit per task boundary where it makes sense; never the credential files.
- [ ] On Fir (manual, by Fang): run the refresh script on a login node, then `bin/firdash --html lab.html`.
