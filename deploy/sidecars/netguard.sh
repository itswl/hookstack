#!/bin/bash
# Optional outbound containment for a deployment that cannot use an internal
# Docker network. Ported from the reference deployment's netguard script.
#
# Run as the container's root entrypoint BEFORE the service starts. It installs
# an iptables chain at the top of OUTPUT that allows only:
#   1. replies to established connections (host -> published port keeps working)
#   2. loopback (Docker DNS at 127.0.0.11, local health checks)
#   3. the container's own compose subnet on the egress proxy ports
#   4. everything else REJECTed, so a client that ignores HTTP(S)_PROXY fails
#      instead of reaching the host, the LAN, cloud metadata or the internet.
#
# After the rules verify themselves and the proxy is reachable (bounded wait),
# the script drops NET_ADMIN and SETPCAP from the bounding set and, when running
# as root, drops to NETGUARD_USER before exec'ing the service command. The
# container needs cap_add: [NET_ADMIN, SETPCAP, SETUID, SETGID] (with cap_drop
# ALL) and the iptables + util-linux binaries in the image — see
# hookprobe/deploy/docker-compose.netguard.yml.
#
# Fail closed: any rule failure, failed verification, unreachable proxy or
# failure to drop capabilities exits non-zero and the container does not start.
#
# Knobs (all optional):
#   NETGUARD_CHAIN          iptables chain name (default HOOKSTACK-NETGUARD)
#   NETGUARD_PROXY_HOST     proxy service name (default egress-proxy)
#   NETGUARD_PROXY_PORTS    allowed proxy ports (default 8888)
#   NETGUARD_PROXY_WAIT     seconds to wait for proxy (default 60)
#   NETGUARD_HOST_V4        extra host-mapped address to reject (default 0.250.250.254)
#   NETGUARD_USER           unprivileged user to exec as (default hookprobe; empty = keep uid)
#   NETGUARD_CA_SRC         optional CA cert file to install into system trust
#   NETGUARD_DRY_RUN=1      print rules and exit without changing anything (tests)
set -euo pipefail

CHAIN=${NETGUARD_CHAIN:-HOOKSTACK-NETGUARD}
KNOWN_HOST_V4=${NETGUARD_HOST_V4:-0.250.250.254}
HOST_NAMES="host.docker.internal host.orb.internal host.internal docker.for.mac.localhost docker.for.mac.host.internal"
PROXY_HOST=${NETGUARD_PROXY_HOST:-egress-proxy}
PROXY_PORTS=${NETGUARD_PROXY_PORTS:-8888}
PROXY_WAIT=${NETGUARD_PROXY_WAIT:-60}
NETGUARD_USER=${NETGUARD_USER-hookprobe}
CA_SRC=${NETGUARD_CA_SRC:-}
DRY_RUN=${NETGUARD_DRY_RUN:-0}
PROXY_PORT_MAIN=${PROXY_PORTS%% *}

say() { echo "netguard: $*" >&2; }
die() {
  say "failed: $*. Refusing to run without containment."
  exit 1
}

local_subnet() {
  local iface dest gw flags refcnt use metric mask rest
  # shellcheck disable=SC2034
  while read -r iface dest gw flags refcnt use metric mask rest; do
    [[ "${iface}" == "Iface" || "${iface}" == "lo" ]] && continue
    [[ "${gw}" == "00000000" && "${flags}" == "0001" ]] || continue
    printf '%d.%d.%d.%d/%d.%d.%d.%d\n' \
      "0x${dest:6:2}" "0x${dest:4:2}" "0x${dest:2:2}" "0x${dest:0:2}" \
      "0x${mask:6:2}" "0x${mask:4:2}" "0x${mask:2:2}" "0x${mask:0:2}"
    return 0
  done < /proc/net/route
  return 1
}

v4=" ${KNOWN_HOST_V4} "
v6=" "
for name in ${HOST_NAMES}; do
  for addr in $(getent ahosts "${name}" 2>/dev/null | awk '{print $1}' | sort -u); do
    case "${addr}" in
      *:*) [[ "${v6}" == *" ${addr} "* ]] || v6="${v6}${addr} " ;;
      *) [[ "${v4}" == *" ${addr} "* ]] || v4="${v4}${addr} " ;;
    esac
  done
done

if [[ "${DRY_RUN}" == "1" ]]; then
  echo "chain=${CHAIN} proxy=${PROXY_HOST}:${PROXY_PORTS} reject_v4=${v4# } reject_v6=${v6# }"
  echo "rules: ESTABLISHED,RELATED RETURN; -o lo RETURN; reject host addresses; allow local subnet proxy ports; tcp REJECT --reject-with tcp-reset; REJECT"
  echo "exec: ${*:-python3 -m hookprobe}"
  exit 0
fi

subnet=$(local_subnet) || die "cannot read this container's subnet from /proc/net/route"

apply() {
  local ipt=$1 net=$2 addr port
  shift 2
  ${ipt} -w -N "${CHAIN}" 2>/dev/null || ${ipt} -w -F "${CHAIN}" || return 1
  ${ipt} -w -A "${CHAIN}" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN || return 1
  ${ipt} -w -A "${CHAIN}" -o lo -j RETURN || return 1
  for addr in "$@"; do
    [[ -n "${addr}" ]] || continue
    ${ipt} -w -A "${CHAIN}" -d "${addr}" -j REJECT || return 1
  done
  if [[ -n "${net}" ]]; then
    for port in ${PROXY_PORTS}; do
      ${ipt} -w -A "${CHAIN}" -d "${net}" -p tcp --dport "${port}" -j RETURN || return 1
    done
  fi
  ${ipt} -w -A "${CHAIN}" -p tcp -j REJECT --reject-with tcp-reset || return 1
  ${ipt} -w -A "${CHAIN}" -j REJECT || return 1
  ${ipt} -w -C OUTPUT -j "${CHAIN}" 2>/dev/null || ${ipt} -w -I OUTPUT 1 -j "${CHAIN}" || return 1
  for addr in "$@"; do
    [[ -n "${addr}" ]] || continue
    ${ipt} -w -C "${CHAIN}" -d "${addr}" -j REJECT || return 1
  done
  ${ipt} -w -C "${CHAIN}" -p tcp -j REJECT --reject-with tcp-reset || return 1
  ${ipt} -w -C OUTPUT -j "${CHAIN}"
}

# shellcheck disable=SC2086
apply iptables "${subnet}" ${v4} || die "IPv4 rules could not be installed or verified"

if grep -qv ' lo$' /proc/net/if_inet6 2>/dev/null; then
  # shellcheck disable=SC2086
  apply ip6tables "" ${v6} || die "IPv6 rules could not be installed or verified"
else
  say "no IPv6 address in this container; skipping IPv6 rules"
fi

check_connect() { timeout 3 bash -c "exec 3<>/dev/tcp/$1/$2" 2>/dev/null; }
resolve_proxy() { getent ahosts "${PROXY_HOST}" 2>/dev/null | awk '$1 !~ /:/ {print $1}' | sort -u | tr '\n' ' '; }
deadline=$((SECONDS + PROXY_WAIT))
waited=0
proxy_v4=""
until proxy_v4=$(resolve_proxy) && [[ -n "${proxy_v4// /}" ]] && check_connect "${PROXY_HOST}" "${PROXY_PORT_MAIN}"; do
  (( SECONDS < deadline )) || die "waited ${PROXY_WAIT}s for ${PROXY_HOST}:${PROXY_PORT_MAIN}; egress proxy is not up"
  if (( waited % 10 == 0 )); then
    say "waiting for ${PROXY_HOST}:${PROXY_PORT_MAIN} (${waited}/${PROXY_WAIT}s)"
  fi
  sleep 2
  waited=$((waited + 2))
done
if check_connect 1.1.1.1 443; then
  die "direct outbound still works; default deny is not in effect"
fi

if [[ -n "${CA_SRC}" && -s "${CA_SRC}" ]]; then
  install -m 644 "${CA_SRC}" /usr/local/share/ca-certificates/hookstack-egress-proxy.crt \
    && update-ca-certificates >/dev/null 2>&1 || die "could not add egress proxy CA to system trust"
fi

exec_args=(setpriv --bounding-set -net_admin,-setpcap)
if [[ "$(id -u)" == "0" && -n "${NETGUARD_USER}" ]] && id "${NETGUARD_USER}" >/dev/null 2>&1; then
  uid=$(id -u "${NETGUARD_USER}")
  gid=$(id -g "${NETGUARD_USER}")
  exec_args+=(--reuid "${uid}" --regid "${gid}" --init-groups)
fi
"${exec_args[@]}" true 2>/dev/null || die "could not drop NET_ADMIN/SETPCAP (needs setpriv and SETPCAP in cap_add)"

say "outbound default deny active: allowed loopback and ${subnet} ports ${PROXY_PORTS} (${PROXY_HOST} ${proxy_v4% }); rejected hosts ${v4# }${v6# }; dropping NET_ADMIN, SETPCAP"
exec "${exec_args[@]}" -- "$@"
