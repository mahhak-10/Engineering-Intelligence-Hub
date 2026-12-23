#!/bin/bash
set -eu
export EIH_DEMO_MODE=1 PYTHON_DOTENV_DISABLED=1
if [[ ${PORT:-10000} == 8000 ]]; then exit 1; fi
(unset DEMO_VISITOR_PASSWORD; exec python -m uvicorn backend.demo:app --host 127.0.0.1 --port 8000 --workers 1 --limit-concurrency 8 --timeout-keep-alive 5 --no-access-log --no-proxy-headers) &
api=$!
(unset DEMO_DATABASE_URL LLM_API_KEY; export HOSTNAME=0.0.0.0 PORT=${PORT:-10000}; exec node /app/web/server.js) &
web=$!
cleanup() {
  kill -TERM "$api" "$web" 2>/dev/null || true
  wait || true
}
trap cleanup EXIT
trap 'exit 0' TERM INT
wait -n
exit 1
