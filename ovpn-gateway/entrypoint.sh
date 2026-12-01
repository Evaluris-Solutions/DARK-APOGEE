#!/bin/sh
# Prepare tun device + NAT, then run OpenVPN in the foreground.
set -e

mkdir -p /dev/net
[ -c /dev/net/tun ] || mknod /dev/net/tun c 10 200

# Find the interface carrying the groundnet leg (172.28.1.1).
GN_IF=$(ip -o -4 addr show | awk '$4 ~ /^172\.28\.1\.1\// {print $2; exit}')
echo "[ovpn-gateway] groundnet interface: ${GN_IF:-<not found>}"

# Forwarding is enabled via compose sysctl; set again if permitted.
echo 1 > /proc/sys/net/ipv4/ip_forward 2>/dev/null || true

# Masquerade tunnel clients onto groundnet so hosts there (no route to 10.8.0.0/24)
# can reply. Without this, jump-host would never answer VPN clients.
if [ -n "$GN_IF" ]; then
  iptables -t nat -A POSTROUTING -s 10.8.0.0/24 -o "$GN_IF" -j MASQUERADE
  iptables -A FORWARD -i tun0 -o "$GN_IF" -j ACCEPT
  iptables -A FORWARD -i "$GN_IF" -o tun0 -m state --state ESTABLISHED,RELATED -j ACCEPT
fi

exec openvpn --config /etc/openvpn/server.conf --dev tun0
