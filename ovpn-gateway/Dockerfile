FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
        openvpn iptables iproute2 ca-certificates \
    && rm -rf /var/lib/apt/lists/*
# PKI is committed to the repo; the CA private key is intentionally NOT copied in.
COPY ovpn-gateway/pki/ca.crt ovpn-gateway/pki/server.crt ovpn-gateway/pki/server.key ovpn-gateway/pki/ta.key /etc/openvpn/pki/
COPY ovpn-gateway/server.conf /etc/openvpn/server.conf
COPY ovpn-gateway/entrypoint.sh /entrypoint.sh
RUN chmod 600 /etc/openvpn/pki/server.key && chmod +x /entrypoint.sh
EXPOSE 1194/udp
ENTRYPOINT ["/entrypoint.sh"]
