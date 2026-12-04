#!/usr/bin/env bash
set -euo pipefail

gateway=http://localhost:8000
prometheus=http://localhost:9090
grafana=http://localhost:3000

wait_for() {
    local url=$1
    local deadline=$((SECONDS + 120))
    until curl --fail --silent --max-time 3 "$url" >/dev/null; do
        if (( SECONDS >= deadline )); then
            printf '[FAIL] Timed out waiting for %s\n' "$url" >&2
            return 1
        fi
        sleep 2
    done
}

expect_status() {
    local expected=$1 url=$2 actual
    actual=$(curl --silent --show-error --max-time 10 --output /dev/null --write-out '%{http_code}' "$url")
    if [[ $actual != "$expected" ]]; then
        printf '[FAIL] %s returned HTTP %s (expected %s)\n' "$url" "$actual" "$expected" >&2
        return 1
    fi
}

wait_for "$gateway/healthz"
wait_for "$prometheus/-/ready"
wait_for "$grafana/api/health"
wait_for "$gateway/orders"

printf 'Sending healthy orders...\n'
for ((i = 0; i < 12; i++)); do
    expect_status 200 "$gateway/orders"
    sleep 1
done

# Prometheus needs a sample of the 500 counter before it can measure an increase.
expect_status 500 "$gateway/orders?fail=true"
sleep 10
printf 'Injecting errors and slow orders...\n'
for ((i = 0; i < 30; i++)); do
    expect_status 500 "$gateway/orders?fail=true"
done
for ((i = 0; i < 20; i++)); do
    expect_status 200 "$gateway/orders?slow=true"
done

sleep 25
alerts=$(curl --fail --silent --show-error --max-time 10 "$prometheus/api/v1/alerts")
# Match the name and state within one alert object. Prometheus emits labels
# and annotations as nested objects before the state field.
fast_burn='"alertname"[[:space:]]*:[[:space:]]*"GatewaySLOFastBurn"[^}]*}[[:space:]]*,[[:space:]]*"annotations"[[:space:]]*:[[:space:]]*[{][^}]*}[[:space:]]*,[[:space:]]*"state"[[:space:]]*:[[:space:]]*"firing"'
if [[ ! $alerts =~ $fast_burn ]]; then
    printf '[FAIL] GatewaySLOFastBurn is not firing. Inspect %s/alerts\n' "$prometheus" >&2
    printf '%s\n' "$alerts" >&2
    exit 1
fi

printf '[PASS] GatewaySLOFastBurn is firing.\nPrometheus: %s/alerts\nGrafana: %s\n' "$prometheus" "$grafana"
