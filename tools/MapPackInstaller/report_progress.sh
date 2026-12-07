#!/usr/bin/env bash
# Tells the website how far a map pack install has got, so its settings page can show a
# progress bar. Usage: report_progress.sh <stage-code> <percent> <message>
#
# The stage code is also written to $RUNNER_TEMP/stage, so if a later step fails the final
# report can say which stage it failed in (see the error codes in README.md).
# Reporting is best effort: a progress report that can't be delivered never fails the install.
set -u
code="${1:?stage code}"; pct="${2:?percent}"; msg="${3:-}"
[ -n "${RUNNER_TEMP:-}" ] && printf '%s\n' "$code" > "$RUNNER_TEMP/stage"
echo "[$code ${pct}%] $msg"
[ -n "${CALLBACK:-}" ] || exit 0
case "$CALLBACK" in
  https://*/api/1.1/wf/map_pack_installed) ;;
  *) exit 0 ;;
esac
url="${CALLBACK%map_pack_installed}map_pack_progress"
body=$(python3 -I -c 'import json,sys; print(json.dumps({"install_id":sys.argv[1],"stage":sys.argv[2],"percent":int(sys.argv[3]),"run_url":sys.argv[4]}))' \
  "${INSTALL_ID:-}" "$msg" "$pct" "${RUN_URL:-}") || exit 0
curl -fsS --max-time 20 -X POST "$url" \
  -H "Authorization: Bearer ${TOKEN:-}" -H "Content-Type: application/json" \
  --data-binary "$body" >/dev/null || echo "::warning::Couldn't send progress to the website"
exit 0
