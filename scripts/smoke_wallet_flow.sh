#!/usr/bin/env bash
set -euo pipefail

# Usage: ./scripts/smoke_wallet_flow.sh adminosvan 'ChangeMe!123'
USER="${1:-adminosvan}"
PASS="${2:-ChangeMe!123}"
HOST="${HOST:-http://127.0.0.1:8001}"

# load env (ALLOWED_HOSTS, etc.) if present
if [ -f /etc/osvan.env ]; then
  set -a; . /etc/osvan.env; set +a
fi

echo "==> Health"
curl -sS "$HOST/api/health/" | jq -c . || curl -sS "$HOST/api/health/"

echo "==> Token (username)"
JWT_JSON=$(curl -sS "$HOST/api/token/" -H 'Content-Type: application/json' \
  --data "{\"username\":\"$USER\",\"password\":\"$PASS\"}")
ACCESS=$(python3 - <<'PY' "$JWT_JSON"
import json,sys
print(json.loads(sys.argv[1]).get("access",""))
PY
)
echo "ACCESS len: ${#ACCESS}"
if [ -z "$ACCESS" ]; then echo "!! No access token"; exit 1; fi
AUTH="Authorization: Bearer $ACCESS"

echo "==> Wallets (list)"
WL=$(curl -sS -H "$AUTH" "$HOST/api/wallets/")
echo "$WL"

# Create NGN wallet if empty
if [ "$WL" = "[]" ] || [ -z "$WL" ]; then
  echo "==> Create NGN wallet"
  curl -sS -X POST "$HOST/api/wallets/create/" \
    -H 'Content-Type: application/json' -H "$AUTH" \
    --data '{"currency":"NGN"}' | jq -c . || true
  WL=$(curl -sS -H "$AUTH" "$HOST/api/wallets/")
fi

# Parse first wallet id
WID=$(python3 - <<'PY' "$WL"
import json,sys
data=json.loads(sys.argv[1]); print(data[0]["id"] if data else "")
PY
)
if [ -z "$WID" ]; then echo "!! Could not read wallet id"; exit 1; fi
echo "Wallet ID: $WID"

echo "==> Add money ₦10.00"
curl -sS -X POST "$HOST/api/wallets/$WID/add_money/" \
  -H 'Content-Type: application/json' -H "$AUTH" \
  --data '{"amount":"10.00","currency":"NGN"}' | jq -c . || true

echo "==> Transactions (paginated)"
TX=$(curl -sS -H "$AUTH" "$HOST/api/transactions/?page=1&page_size=5")
echo "$TX"

# Basic asserts: expect pagination wrapper with results array
python3 - <<'PY' "$TX"
import json,sys
try:
  d=json.loads(sys.argv[1])
  assert isinstance(d, dict) and "results" in d, "transactions not paginated"
  assert isinstance(d["results"], list), "results not a list"
  print("Smoke OK: paginated transactions present (", len(d["results"]), "items )")
except Exception as e:
  print("!! Smoke FAILED:", e)
  sys.exit(1)
PY
