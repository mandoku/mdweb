# One-time root setup for weekly MCP snapshot activation (krx)

The weekly job (chris's crontab, ~/kanripo-ops/weekly.sh) builds a new
snapshot at data/mcp/<date> and points data/mcp/current at it. The
kanripo-mcp service still has the old dated path hardcoded, and
restarting it needs root. Run once (copy/paste as-is):

```sh
# 1. Point the service at the stable symlink
sudo mkdir -p /etc/systemd/system/kanripo-mcp.service.d
printf '[Service]\nEnvironment=KANRIPO_MCP_SNAPSHOT=/home/Shared/baseline/mdweb/data/mcp/current\n' | sudo tee /etc/systemd/system/kanripo-mcp.service.d/snapshot.conf

# 2. Let chris restart just this service from the weekly cron job
echo 'chris ALL=(root) NOPASSWD: /usr/bin/systemctl restart kanripo-mcp.service' | sudo tee /etc/sudoers.d/kanripo-mcp-restart
sudo chmod 440 /etc/sudoers.d/kanripo-mcp-restart
sudo visudo -c

# 3. Reload and switch to the new snapshot
sudo systemctl daemon-reload
sudo systemctl restart kanripo-mcp.service
systemctl status kanripo-mcp.service --no-pager
```

After this, every weekly run activates its snapshot automatically.
Until then, weekly builds complete but the service keeps serving the
snapshot named in the unit (currently 2026-12-02).
