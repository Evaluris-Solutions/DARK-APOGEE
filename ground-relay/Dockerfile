FROM python:3.11-slim

ENV DEBIAN_FRONTEND=noninteractive
# cron (root-cron privesc target), ping (the diagnostics shell-out), and basic
# net tooling the rooted operator uses to pivot onward to bravo/charlie.
RUN apt-get update && apt-get install -y --no-install-recommends \
      cron iputils-ping iproute2 net-tools curl procps \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY ground-relay/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Shared fleet protocol/crypto, available to a rooted operator on this box
# (satnet, NET_RAW) for the Act III raw-socket work and for commanding bravo/charlie.
COPY shared/ /opt/shared/
COPY attacker/ccsds.py /opt/ccsds.py

COPY ground-relay/ /app/

# ── Low-privilege service account: the HTTP API (and therefore any shell obtained
#    through the /diagnostics/ping command injection) runs as this unprivileged user. ──
RUN useradd -m -s /bin/bash relaysvc

# ── Root-cron privilege-escalation target ──
#  /opt/relay/sync.sh is WORLD-WRITABLE *and* world-EXECUTABLE (777), and run as root by
#  cron every minute. The execute bit is load-bearing: a regular file needs at least one
#  x bit set for ANYONE to be execve()'d, even by root — CAP_DAC_OVERRIDE bypasses the
#  read/write permission checks but NOT the execute check (fixed in the kernel back in
#  2001; see capabilities(7)). chmod 666 here would make cron's own exec silently fail
#  every run, both the shipped heartbeat and anything a student later overwrites it with
#  (plain `>` redirection truncates the existing inode and keeps its mode bits) — so the
#  whole privesc path depends on this staying 777, not 666.
RUN mkdir -p /opt/relay \
    && cp /app/sync.sh /opt/relay/sync.sh \
    && chmod 777 /opt/relay/sync.sh \
    && touch /opt/relay/last_sync.log && chmod 666 /opt/relay/last_sync.log \
    && printf '* * * * * root /opt/relay/sync.sh\n' > /etc/cron.d/relay-sync \
    && chmod 0644 /etc/cron.d/relay-sync

RUN chmod +x /app/entrypoint.sh
EXPOSE 8088
ENTRYPOINT ["/app/entrypoint.sh"]
