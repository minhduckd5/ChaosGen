#!/usr/bin/env bash
set -euo pipefail

# --- START MODIFICATION ---
# Limit published observability ports to the pinned K3s nodes and operator host.
CHAIN=CHAOSGEN_BASELINE
INTERFACE=eth0
PORTS=9090,3100,4317,4318,4319
SOURCES=(10.50.1.210 10.50.1.211 10.50.1.212 10.50.1.31)

require_root() {
    if [[ ${EUID} -ne 0 ]]; then
        printf 'Run as root\n' >&2
        exit 1
    fi
}

rule_count() {
    iptables -w -S "$CHAIN" | grep -c "^-A $CHAIN " || true
}

check() {
    iptables -w -S "$CHAIN" >/dev/null
    iptables -w -C DOCKER-USER -i "$INTERFACE" -p tcp \
        -m multiport --dports "$PORTS" -j "$CHAIN"
    for source in "${SOURCES[@]}"; do
        iptables -w -C "$CHAIN" -s "$source" -j RETURN
    done
    iptables -w -C "$CHAIN" -j DROP
    [[ $(rule_count) -eq $((${#SOURCES[@]} + 1)) ]]
}

apply() {
    if check >/dev/null 2>&1; then
        printf 'baseline ingress guard already active\n'
        return
    fi
    if iptables -w -S "$CHAIN" >/dev/null 2>&1; then
        printf 'Existing guard differs; refuse to replace it\n' >&2
        exit 1
    fi
    iptables -w -N "$CHAIN"
    for source in "${SOURCES[@]}"; do
        iptables -w -A "$CHAIN" -s "$source" -j RETURN
    done
    iptables -w -A "$CHAIN" -j DROP
    iptables -w -I DOCKER-USER 1 -i "$INTERFACE" -p tcp \
        -m multiport --dports "$PORTS" -j "$CHAIN"
    check
    printf 'baseline ingress guard active\n'
}

remove() {
    if iptables -w -C DOCKER-USER -i "$INTERFACE" -p tcp \
        -m multiport --dports "$PORTS" -j "$CHAIN" >/dev/null 2>&1; then
        iptables -w -D DOCKER-USER -i "$INTERFACE" -p tcp \
            -m multiport --dports "$PORTS" -j "$CHAIN"
    fi
    if iptables -w -S "$CHAIN" >/dev/null 2>&1; then
        iptables -w -F "$CHAIN"
        iptables -w -X "$CHAIN"
    fi
    printf 'baseline ingress guard removed\n'
}

require_root
case "${1:-}" in
    apply) apply ;;
    check) check ;;
    remove) remove ;;
    *) printf 'Usage: %s apply|check|remove\n' "$0" >&2; exit 2 ;;
esac
# --- END MODIFICATION ---
