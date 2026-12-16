#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
COMPOSE_FILE="$REPO_ROOT/docker-compose.yml"

cd "$REPO_ROOT"

if docker compose version >/dev/null 2>&1; then
  COMPOSE_CMD=("docker" "compose")
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE_CMD=("docker-compose")
else
  echo "Error: Neither 'docker compose' nor 'docker-compose' is available." >&2
  exit 1
fi

run_compose() {
  "${COMPOSE_CMD[@]}" -f "$COMPOSE_FILE" "$@"
}

http_get_code() {
  local url="$1"
  if command -v curl >/dev/null 2>&1; then
    curl -sS -o /dev/null -w "%{http_code}" "$url" || echo "000"
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c "import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=5); print(200)" "$url" 2>/dev/null || echo "000"
  elif command -v python >/dev/null 2>&1; then
    python -c "import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=5); print(200)" "$url" 2>/dev/null || echo "000"
  else
    wget -qO- "$url" >/dev/null 2>&1 && echo "200" || echo "000"
  fi
}

wait_for_http_200() {
  local label="$1"
  local url="$2"
  local max_attempts="${3:-60}"
  local sleep_secs="${4:-3}"
  local attempt=1

  while [ "$attempt" -le "$max_attempts" ]; do
    local code
    code="$(http_get_code "$url")"
    if [ "$code" = "200" ]; then
      echo "OK: $label ($url) returned HTTP 200"
      return 0
    fi
    echo "Waiting for $label ($url)... attempt $attempt/$max_attempts (status=$code)"
    sleep "$sleep_secs"
    attempt=$((attempt + 1))
  done

  echo "Error: Timed out waiting for $label at $url" >&2
  return 1
}

wait_for_service_healthy() {
  local service="$1"
  local max_attempts="${2:-40}"
  local sleep_secs="${3:-3}"
  local attempt=1

  while [ "$attempt" -le "$max_attempts" ]; do
    local container_id
    container_id="$(run_compose ps -q "$service" | head -n 1 || true)"
    if [ -n "$container_id" ]; then
      local status
      status="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$container_id" 2>/dev/null || echo "unknown")"
      if [ "$status" = "healthy" ] || [ "$status" = "running" ]; then
        echo "OK: Service '$service' status is '$status'"
        return 0
      fi
      echo "Waiting for service '$service' (status=$status)... attempt $attempt/$max_attempts"
    else
      echo "Waiting for service '$service' container... attempt $attempt/$max_attempts"
    fi
    sleep "$sleep_secs"
    attempt=$((attempt + 1))
  done

  echo "Error: Service '$service' did not become ready in time." >&2
  return 1
}

echo "1. Validating Docker Compose configuration..."
run_compose config --quiet
echo "OK: docker-compose.yml is valid."

echo "2. Building and starting services (db, redis, api, worker, ui)..."
mkdir -p "$REPO_ROOT/data/uploads"
run_compose up --build -d

trap 'echo "Compose verification failed; recent logs:" >&2; run_compose logs --tail=50 >&2 || true' ERR

echo "3. Waiting for db, redis, api, worker, and ui containers..."
wait_for_service_healthy "db" 40 3
wait_for_service_healthy "redis" 30 2
wait_for_service_healthy "api" 60 3
wait_for_service_healthy "worker" 30 2
wait_for_service_healthy "ui" 40 3

echo "4. Ensuring Alembic migrations are applied..."
run_compose exec -T "api" alembic upgrade head

echo "5. Checking HTTP health endpoints..."
wait_for_http_200 "API /health" "http://localhost:8000/health" 40 3
wait_for_http_200 "UI /health" "http://localhost:3000/health" 30 2
wait_for_http_200 "UI /" "http://localhost:3000/" 30 2

trap - ERR
echo "All Docker Compose services (db, redis, api, worker, ui) are running and healthy!"
run_compose ps
