# Weekly Kanripo refresh (krx)

Installed as `~/kanripo-ops/` on krx (oryp13), run from chris's crontab:

```
30 3 * * 0 /home/chris/kanripo-ops/weekly.sh
```

Pipeline (logs in `~/kanripo-ops/logs/<date>/weekly.log`, `flock` guards
against overlap):

1. **Mirror sync** — `fetch-repo-list.py` lists the kanripo org's work
   repos (unauthenticated API; sleeps through rate-limit resets), then
   `resync.py` fetches every repo, backs up moved HEADs under
   `refs/backup/pre-resync-<date>` and any uncommitted diffs, and checks
   out `master` at `origin/master`. Missing repos are cloned.
   `SKIP_SYNC=1` reuses `work-list-seed.txt` instead of the API listing.
2. **Site search reindex** — `flask index build --direct --quiet`
   (idempotent per juan) plus `flask index load-metadata`, writing
   `data/search.sqlite` in place (WAL; readers stay live).
3. **MCP snapshot** — `python -m kanripo_mcp.build_snapshot` into
   `data/mcp/<date>`, then `data/mcp/current` is pointed at it.
4. **Activation** — `sudo -n systemctl restart kanripo-mcp.service`.
   Requires the one-time root setup in [activation-setup.md](activation-setup.md)
   (unit drop-in pointing at `data/mcp/current` + scoped sudoers rule).
   Without it the build still completes, but the service keeps serving
   the snapshot hardcoded in the unit.

Dated snapshots are pruned to the newest 4, never deleting one still
referenced by the unit or by `current`.
