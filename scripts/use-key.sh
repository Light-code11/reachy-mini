#!/bin/bash
# Switch Reachy to a different OpenAI API key.
#   1. Copy the new key (sk-...) to the clipboard.
#   2. Run: ./scripts/use-key.sh
# It checks the key works and the account has credit, saves it in .env (the old one goes to .env.bak),
# clears the clipboard, and restarts Reachy in the same mode if the Field Desk is running.
#   ./scripts/use-key.sh -      read the key from stdin instead of the clipboard
set -u
cd "$(dirname "$0")/.."
ok()   { printf '  \033[32m✔\033[0m %s\n' "$1"; }
fail() { printf '  \033[31m✘\033[0m %s\n' "$1"; exit 1; }

if [ "${1:-}" = "-" ]; then KEY=$(cat); else KEY=$(pbpaste 2>/dev/null); fi
KEY=$(printf '%s' "$KEY" | tr -d '[:space:]')
case "$KEY" in
  sk-*) ;;
  "") fail "Clipboard is empty. Copy the new key (starts with sk-) and run this again." ;;
  *) fail "That doesn't look like an OpenAI key (should start with sk-). Copy it again and rerun." ;;
esac
ok "Key found (…${KEY: -4})"

# A 1-token request: proves the key is valid AND the account can spend (a key with no credit still lists models).
BODY=$(curl -s -m 20 -w '\n%{http_code}' https://api.openai.com/v1/chat/completions \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"model":"gpt-4.1-mini","max_tokens":1,"messages":[{"role":"user","content":"hi"}]}')
CODE=$(printf '%s' "$BODY" | tail -1)
case "$CODE" in
  200) ok "Key works and the account has credit" ;;
  401) fail "OpenAI says this key is invalid or revoked." ;;
  429) if printf '%s' "$BODY" | grep -q insufficient_quota; then
         fail "This key's account is out of credit. Top it up or use another key."
       else
         ok "Key works (OpenAI is rate-limiting right now, but the key is fine)"
       fi ;;
  000) fail "Couldn't reach OpenAI. Check the internet connection." ;;
  *) fail "OpenAI answered $CODE: $(printf '%s' "$BODY" | sed '$d' | grep -o '"message": *"[^"]*"' | head -1)" ;;
esac

[ -f .env ] && cp .env .env.bak
if grep -q '^OPENAI_API_KEY=' .env 2>/dev/null; then
  TMP=$(mktemp) && awk -v k="$KEY" '/^OPENAI_API_KEY=/{print "OPENAI_API_KEY=" k; next} {print}' .env > "$TMP" && cat "$TMP" > .env && rm -f "$TMP"
else
  printf 'OPENAI_API_KEY=%s\n' "$KEY" >> .env
fi
ok "Saved in .env (previous version in .env.bak)"
[ "${1:-}" = "-" ] || { printf '' | pbcopy; ok "Clipboard cleared"; }

# Restart Reachy so he uses the new key, in whatever mode the Field Desk last started.
STATUS=$(curl -s -m 3 http://127.0.0.1:8790/status 2>/dev/null)
MODE=$(printf '%s' "$STATUS" | python3 -c 'import sys,json
try: d=json.loads(sys.stdin.read(),strict=False); print(d["mode"] if d.get("running") and d.get("mode") else "")
except Exception: print("")')
if [ -n "$MODE" ]; then
  J='Content-Type: application/json'
  curl -s -m 30 -X POST -H "$J" -d '{}' http://127.0.0.1:8790/stop >/dev/null
  sleep 3
  curl -s -m 5 -X POST -H "$J" -d "{\"mode\":\"$MODE\"}" http://127.0.0.1:8790/start >/dev/null
  ok "Restarting Reachy in $MODE mode (watch the Field Desk; takes about a minute)"
elif pgrep -f greeter.main >/dev/null; then
  echo "  ! Reachy is running outside the Field Desk: restart him (Ctrl+C, then ./scripts/start.sh) to use the new key."
else
  echo "  Reachy isn't running. Start him from the Field Desk or ./scripts/start.sh."
fi
