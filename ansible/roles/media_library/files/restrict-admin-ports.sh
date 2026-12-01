#!/bin/sh
set -eu

iptables -N MEDIA-ADMIN-INGRESS 2>/dev/null || true
iptables -F MEDIA-ADMIN-INGRESS
iptables -C DOCKER-USER -j MEDIA-ADMIN-INGRESS 2>/dev/null ||
  iptables -I DOCKER-USER 1 -j MEDIA-ADMIN-INGRESS

# Nginx is the only LAN client allowed to reach published management ports.
for port in 6767 7878 8085 8086 8989 9696; do
  iptables -A MEDIA-ADMIN-INGRESS -p tcp -s 192.168.1.3/32 \
    -m conntrack --ctorigdstport "$port" -j RETURN
  iptables -A MEDIA-ADMIN-INGRESS -p tcp -m conntrack \
    --ctorigdstport "$port" -j DROP
done
iptables -A MEDIA-ADMIN-INGRESS -j RETURN
