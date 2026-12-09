#!/bin/sh
# Forge's firewall rules, applied by forge-firewall.service (start) and removed on stop.
#  - no container may read the cloud metadata service (it can hold user_data and credentials)
#  - the web search network (deploy/websearch) reaches only the public internet: bots choose the pages it
#    opens, so it must not reach private addresses (redirects and page scripts included) or this host itself
set -u
WEB=172.29.71.0/24

add() { iptables -C "$@" 2>/dev/null || iptables -I "$@"; }
remove() { while iptables -C "$@" 2>/dev/null; do iptables -D "$@"; done; }

rules() {
  op=$1
  $op DOCKER-USER -d 169.254.169.254 -j DROP
  for net in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10 169.254.0.0/16; do
    $op DOCKER-USER -s "$WEB" -d "$net" -j DROP
  done
  # inserted last, so they sit above the drops: name lookups still work wherever the resolver lives
  $op DOCKER-USER -s "$WEB" -p udp --dport 53 -j RETURN
  $op DOCKER-USER -s "$WEB" -p tcp --dport 53 -j RETURN
  # nothing on this host (the updater, the model proxy) accepts new connections from the crawler
  $op INPUT -s "$WEB" -m conntrack --ctstate NEW -j DROP
}

case "${1:-start}" in
  start) rules add ;;
  stop) rules remove ;;
  *) echo "usage: $0 start|stop" >&2; exit 2 ;;
esac
