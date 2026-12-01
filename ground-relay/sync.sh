#!/bin/sh
# ground-relay periodic sync job — SHIPPED BASELINE.
# Runs as root via /etc/cron.d/relay-sync every minute. Harmless by default:
# it only appends a heartbeat. This file is world-writable AND world-executable
# (chmod 777 — the x bit is required for cron/root to exec it at all) and
# root-executed, which is the intended privilege-escalation path.
echo "[sync] $(date -u +%Y-%m-%dT%H:%M:%SZ) relay sync ok" >> /opt/relay/last_sync.log
