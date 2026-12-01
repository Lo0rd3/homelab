#!/bin/sh
set -eu

iptables -N MEDIA-ADMIN-INGRESS 2>/dev/null || true
iptables -F MEDIA-ADMIN-INGRESS
iptables -C DOCKER-USER -j MEDIA-ADMIN-INGRESS 2>/dev/null ||
  iptables -I DOCKER-USER 1 -j MEDIA-ADMIN-INGRESS

# Nginx is the only LAN client allowed to reach published management ports.
iptables -A MEDIA-ADMIN-INGRESS -s 192.168.1.3/32 -j RETURN
# Permit communication between Docker networks on this guest.
iptables -A MEDIA-ADMIN-INGRESS -s 172.16.0.0/12 -j RETURN
for port in 6767 7878 8085 8086 8989 9696; do
  iptables -A MEDIA-ADMIN-INGRESS -p tcp -m conntrack \
    --ctorigdstport "$port" -j DROP
done
iptables -A MEDIA-ADMIN-INGRESS -j RETURN
