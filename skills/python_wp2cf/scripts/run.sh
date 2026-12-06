#!/usr/bin/env bash
# One-shot pipeline: survey → export → scaffold → build → verify → local server → visual compare → preview deploy.
# Usage: run.sh <wordpress-url> [workspace] [--full] [export options, e.g. --max-pages N --concurrency 4]
#   default : SAMPLE — only 3 pages (homepage, one content page, one listing page), then a preview deploy
#   --full  : the whole site (every URL)
# Default workspace: ${WP2CF_WORKSPACE:-$PWD/wp2cf-sites}/<domain>
# Optional config file ~/.config/wp2cf/env (sourced): CLOUDFLARE_API_TOKEN, CLOUDFLARE_ACCOUNT_ID,
#   WP2CF_PREVIEW_ZONE (preview at <site-slug>.<zone>), WP2CF_WORKSPACE, WP2CF_NO_DEPLOY=1, WP2CF_NO_COMPARE=1
set -euo pipefail
[ -f "${WP2CF_CONFIG:-$HOME/.config/wp2cf/env}" ] && set -a && . "${WP2CF_CONFIG:-$HOME/.config/wp2cf/env}" && set +a
URL="${1:?usage: run.sh <wordpress-url> [workspace] [--full]}"; shift
B="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
PY="${WP2CF_PYTHON:-$( [ -x "$B/../../../.venv/bin/python" ] && echo "$B/../../../.venv/bin/python" || echo python3)}"
"$PY" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" 2>/dev/null \
  || { echo "wp2cf needs Python 3.11+"; exit 2; }
"$PY" -c "import selectolax" 2>/dev/null || { echo "wp2cf needs the selectolax package: pip install -r requirements.txt"; exit 2; }
HOST=$("$PY" -c 'import sys,urllib.parse; u=sys.argv[1]; u=u if u.startswith("http") else "https://"+u; h=urllib.parse.urlsplit(u).hostname or ""; print(h[4:] if h.startswith("www.") else h)' "$URL")
WS="${WP2CF_WORKSPACE:-$PWD/wp2cf-sites}/$HOST"
if [ $# -gt 0 ] && [[ "$1" != --* ]]; then WS="$1"; shift; fi
MODE=--sample; EXPORT_ARGS=()
for x in "$@"; do if [ "$x" = --full ]; then MODE=""; else EXPORT_ARGS+=("$x"); fi; done
mkdir -p "$WS"; WS="$(cd "$WS" && pwd)"

# survey first: it checks that the site is WordPress; exit 3 = not WordPress (report already printed), stop here
SURVEY_RC=0; "$PY" "$B/survey.py" "$URL" --out "$WS" > /dev/null || SURVEY_RC=$?
if [ "$SURVEY_RC" = 3 ]; then exit 3; elif [ "$SURVEY_RC" != 0 ]; then echo "[wp2cf] survey failed (exit $SURVEY_RC)"; exit "$SURVEY_RC"; fi
"$PY" "$B/export.py" --out "$WS" $MODE ${EXPORT_ARGS[@]+"${EXPORT_ARGS[@]}"}
"$PY" "$B/scaffold.py" --out "$WS" > "$WS/migration/scaffold.json"
cat "$WS/migration/scaffold.json" >&2
"$PY" "$B/build.py" --out "$WS" > "$WS/migration/build.log" 2>&1 || { tail -30 "$WS/migration/build.log"; exit 1; }
"$PY" "$B/verify.py" --out "$WS" > /dev/null || echo "[wp2cf] verify reported problems (migration/verify.json)"

if [ "${WP2CF_NO_COMPARE:-}" != 1 ]; then
  PORT=$(( 8800 + RANDOM % 100 ))
  "$PY" "$B/serve.py" "$WS/dist" $PORT > "$WS/migration/server.log" 2>&1 & SRV=$!
  trap 'kill $SRV 2>/dev/null || true' EXIT
  for i in $(seq 1 30); do curl -s -o /dev/null "http://127.0.0.1:$PORT/" && break; sleep 1; done
  "$PY" "$B/compare.py" --out "$WS" --target "http://127.0.0.1:$PORT" --n 12 > /dev/null || echo "[wp2cf] compare failed or skipped (see output above)"
  kill $SRV 2>/dev/null || true
fi

PREVIEW=""
if [ "${WP2CF_NO_DEPLOY:-}" != 1 ]; then
  if [ -n "${CLOUDFLARE_API_TOKEN:-}" ] || npx --yes wrangler@4 whoami 2>/dev/null | grep -q "associated with"; then
    if bash "$B/deploy.sh" "$WS" preview > "$WS/migration/deploy.log" 2>&1; then
      PREVIEW=$("$PY" -c 'import json,re,sys; w=sys.argv[1]
try: s=json.load(open(w+"/migration/scaffold.json"))
except Exception: s={}
l=open(w+"/migration/deploy.log").read(); m=re.search(r"https://[^\s]+workers\.dev",l)
print(s.get("previewUrl") or (m.group(0) if m else ""))' "$WS")
    else echo "[wp2cf] preview deploy failed:"; tail -20 "$WS/migration/deploy.log"; fi
  else echo "[wp2cf] no Cloudflare credentials — skipped deploy (npx wrangler login, or CLOUDFLARE_API_TOKEN)"; fi
fi
"$PY" "$B/summary.py" "$WS" "$PREVIEW"
