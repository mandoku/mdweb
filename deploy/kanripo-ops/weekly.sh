#!/bin/bash
# Weekly Kanripo refresh: GitHub mirror -> site search index -> MCP snapshot.
# Installed in chris's crontab on krx. Logs: ~/kanripo-ops/logs/<date>/weekly.log
set -u
OPS="$HOME/kanripo-ops"
MDWEB=/home/Shared/baseline/mdweb
MIRROR=/home/Shared/krpdev/gh
METADATA=/home/Shared/krpdev/system
STAMP=$(date +%F)
LOGDIR="$OPS/logs/$STAMP"
mkdir -p "$LOGDIR"
exec 9>"$OPS/.lock"
flock -n 9 || { echo "another run in progress; exiting"; exit 0; }
{
  echo "=== weekly kanripo refresh $STAMP start $(date) ==="

  echo "--- 1/4 mirror sync"
  if [ "${SKIP_SYNC:-0}" = 1 ] && [ -s "$OPS/work-list-seed.txt" ]; then
      echo "SKIP_SYNC=1: using seeded repo list"
      cp "$OPS/work-list-seed.txt" "$LOGDIR/work-list.txt"
  elif ! python3 "$OPS/fetch-repo-list.py" > "$LOGDIR/work-list.txt" 2> "$LOGDIR/repo-list.log"; then
      echo "FATAL: repo list fetch failed"; exit 1
  fi
  RESYNC_WORK="$LOGDIR/sync" python3 "$OPS/resync.py" "$LOGDIR/work-list.txt" 8 || {
      echo "FATAL: mirror sync failed"; exit 1; }

  echo "--- 2/4 site search reindex"
  cd "$MDWEB" || exit 1
  export FLASK_APP=manage.py
  .venv/bin/flask index build --direct --quiet || { echo "FATAL: index build failed"; exit 1; }
  .venv/bin/flask index load-metadata || { echo "FATAL: metadata load failed"; exit 1; }

  echo "--- 3/4 MCP snapshot build"
  OUT="$MDWEB/data/mcp/$STAMP"
  if [ -e "$OUT" ]; then
      echo "snapshot $OUT already exists; skipping build"
  else
      .venv/bin/python -m kanripo_mcp.build_snapshot \
          --mirror "$MIRROR" --metadata "$METADATA" --output "$OUT" || {
          echo "FATAL: snapshot build failed"; exit 1; }
  fi
  ln -sfn "$OUT" "$MDWEB/data/mcp/current"
  echo "current -> $OUT"

  echo "--- 4/4 activate MCP snapshot"
  ACTIVATED=no
  if sudo -n /usr/bin/systemctl restart kanripo-mcp.service 2>/dev/null; then
      ACTIVATED=yes
      echo "kanripo-mcp restarted on $OUT"
  else
      echo "NOT ACTIVATED: passwordless 'systemctl restart kanripo-mcp.service' not granted."
      echo "See $OPS/activation-setup.md for the one-time root setup."
  fi

  # Prune dated snapshots, keeping the newest 4; never delete a snapshot
  # still referenced by the systemd unit or by data/mcp/current.
  REFERENCED=$(systemctl show kanripo-mcp.service -p Environment 2>/dev/null)
  CURRENT=$(readlink "$MDWEB/data/mcp/current" 2>/dev/null)
  cd "$MDWEB/data/mcp" || exit 1
  ls -d 20[0-9][0-9]-[0-9][0-9]-[0-9][0-9] 2>/dev/null | sort | head -n -4 | while read -r old; do
      case "$REFERENCED" in *"/data/mcp/$old"*) echo "keeping $old (unit reference)"; continue;; esac
      [ "$CURRENT" = "$MDWEB/data/mcp/$old" ] && { echo "keeping $old (current)"; continue; }
      echo "pruning old snapshot $old"
      rm -rf -- "$old"
  done
  echo "=== done $(date) (activated=$ACTIVATED) ==="
} >> "$LOGDIR/weekly.log" 2>&1
