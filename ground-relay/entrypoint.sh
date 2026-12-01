#!/bin/sh
set -e
# Start cron as root (runs /opt/relay/sync.sh every minute as root).
cron
echo "[ground-relay] cron started (root). API starting as low-priv user relaysvc."
# Drop privileges: the API + ping injection run UNPRIVILEGED. runuser is in util-linux.
exec runuser -u relaysvc -- python3 -u /app/app.py
