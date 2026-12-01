FROM kalilinux/kali-rolling

ENV DEBIAN_FRONTEND=noninteractive

# Pin apt to Kali's direct mirror (kali.download) instead of the http.kali.org redirector,
# so a build behind a strict egress allowlist only needs this one host (same as ORBITAL-EXPLOIT).
RUN sed -i 's|http://http.kali.org/kali/|http://kali.download/kali/|g' /etc/apt/sources.list.d/kali.sources

# DARK APOGEE attacker: a Kali toolbox with a browser-reachable XFCE desktop (noVNC on 6080).
RUN apt-get update && apt-get install -y --no-install-recommends \
      nmap gobuster ffuf whatweb sqlmap hydra \
      burpsuite \
      wireshark tcpdump tshark \
      python3 python3-pip python3-scapy python3-pycryptodome \
      hashcat john \
      proxychains4 openvpn dirb \
      curl netcat-traditional socat openssh-client \
      git ca-certificates \
      iproute2 net-tools iputils-ping file \
      xfce4 xfce4-terminal kali-menu \
      tigervnc-standalone-server tigervnc-common \
      novnc websockify \
      dbus-x11 xterm \
      && rm -rf /var/lib/apt/lists/*

# chisel: installed in its OWN step (not the combined list above), so an unresolvable package
# name here can never abort the big nmap/burpsuite/xfce4/... install. apt failure falls through
# to the static-binary fallback a few lines down.
RUN ( apt-get update && apt-get install -y --no-install-recommends chisel ) \
    || echo "chisel apt package unavailable; static-binary fallback below will handle it"; \
    rm -rf /var/lib/apt/lists/*

# jwt_tool: try the Kali package first (name varies by release), else clone upstream.
# jwt_tool_config.py pre-seeds its config - see that file for why (its own bootstrap crashes
# on Python 3.14's stricter configparser; confirmed by actually running it).
COPY attacker/jwt_tool_config.py /tmp/jwt_tool_config.py
RUN ( apt-get update && apt-get install -y --no-install-recommends jwt-tool ) \
    || ( git clone --depth 1 https://github.com/ticarpi/jwt_tool /opt/jwt_tool \
         && pip3 install --no-cache-dir --break-system-packages -r /opt/jwt_tool/requirements.txt \
         && python3 /tmp/jwt_tool_config.py \
         && printf '#!/bin/sh\nexec python3 /opt/jwt_tool/jwt_tool.py "$@"\n' > /usr/local/bin/jwt_tool \
         && chmod +x /usr/local/bin/jwt_tool \
         && ln -sf /usr/local/bin/jwt_tool /usr/local/bin/jwtool ) \
    || echo "WARNING: jwt_tool unavailable; install manually"; \
    rm -rf /var/lib/apt/lists/* /tmp/jwt_tool_config.py

# chisel: the apt package is installed above; if it was not resolvable, fall back to the static
# release binary (needed for the TCP pivot through jump-host).
RUN command -v chisel >/dev/null 2>&1 || ( \
      ARCH="$(dpkg --print-architecture)" \
      && curl -fsSL "https://github.com/jpillora/chisel/releases/download/v1.10.1/chisel_1.10.1_linux_${ARCH}.gz" \
         | gunzip > /usr/local/bin/chisel \
      && chmod +x /usr/local/bin/chisel ) \
    || echo "WARNING: chisel unavailable; install manually"

RUN pip3 install --no-cache-dir --break-system-packages pycryptodome scapy

# Let dumpcap (Wireshark's capture helper) run as root inside the container; NET_RAW/NET_ADMIN
# are granted to this service in docker-compose.yml.
RUN dpkg-reconfigure -f noninteractive wireshark-common 2>/dev/null || true

RUN mkdir -p /root/.config/tigervnc
COPY attacker/xstartup /root/.config/tigervnc/xstartup
RUN chmod +x /root/.config/tigervnc/xstartup

COPY attacker/ccsds.py /root/ccsds.py
COPY attacker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

EXPOSE 6080
WORKDIR /root
ENTRYPOINT ["/entrypoint.sh"]
