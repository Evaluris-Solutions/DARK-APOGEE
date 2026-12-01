FROM debian:bookworm-slim
# Plain pivot box: sshd + basic nc/curl only. Student brings their own tunnelling tools (scp chisel here).
RUN apt-get update && apt-get install -y --no-install-recommends \
        openssh-server netcat-openbsd curl iproute2 iputils-ping ca-certificates \
        python3 python3-pip \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /run/sshd \
    && useradd -m -s /bin/bash ops_svc \
    && echo 'ops_svc:Apogee#2027!' | chpasswd
# INTENTIONAL WEAKNESS: password auth enabled for ops_svc (credential found in leaked notes.txt).
# pycryptodome via PIP, not apt: Debian's python3-pycryptodome package only exposes the
# `Cryptodome` import namespace, not `Crypto` — confirmed by actually running this container
# and watching `from Crypto... import ...` fail with ModuleNotFoundError. attacker/ccsds.py
# (and every other service in this stack) imports `Crypto.*`, which only pip's pycryptodome
# provides both namespaces for. python3 + pycryptodome let a student run the CCSDS toolkit from
# this satnet foothold — the UDP telecommand/telemetry work in Acts II/III cannot traverse a
# TCP-only SOCKS/chisel pivot, so it runs here (and later from the rooted relay), not from the
# Kali box over the tunnel.
RUN pip3 install --no-cache-dir --break-system-packages pycryptodome==3.20.0
COPY attacker/ccsds.py /opt/ccsds.py
COPY jump-host/sshd_config /etc/ssh/sshd_config
COPY jump-host/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
EXPOSE 22
ENTRYPOINT ["/entrypoint.sh"]
