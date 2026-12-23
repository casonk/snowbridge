#!/usr/bin/env bash
# check_filebrowser_backend.sh - verify and optionally restart the File Browser backend

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=lib_deploy_mode.sh
source "${REPO_ROOT}/scripts/lib_deploy_mode.sh"
ENV_FILE="${REPO_ROOT}/config/web/filebrowser/filebrowser.env.local"
COMPOSE_FILE="${REPO_ROOT}/config/web/filebrowser/docker-compose.local.yml"
if [[ ! -f "${COMPOSE_FILE}" ]]; then
  COMPOSE_FILE="${REPO_ROOT}/config/web/filebrowser/docker-compose.example.yml"
fi

URL=""
TIMEOUT="5"
WAIT_ATTEMPTS="1"
WAIT_SLEEP="2"
RESTART=0
CONTAINER_NAME="snowbridge-filebrowser"
COMPOSE_CMD=()
COMPOSE_CMD_TEXT=""

usage() {
  cat <<'EOF'
Usage: check_filebrowser_backend.sh [options]

Probe the local File Browser backend with a GET request. With --restart,
recreate the configured compose service if the backend is not returning the web UI.

While the K3s pod serves, the host container is never touched. Instead each share folder is compared with what the
pod has mounted (a pod that started before an encrypted volume was unlocked still sees the empty directory
underneath); with --restart a pod that differs is restarted.

Options:
  --restart               Recreate the File Browser service when the backend probe fails.
  --env-file PATH         File Browser env file. Default: config/web/filebrowser/filebrowser.env.local
  --compose-file PATH     Compose file. Default: docker-compose.local.yml when present, otherwise example.
  --url URL               Probe URL. Default: http://127.0.0.1:${FILEBROWSER_HTTP_PORT}/
  --container NAME        Podman container checked for a live conmon. Default: snowbridge-filebrowser
  --timeout SECONDS       curl max-time for each probe. Default: 5
  --wait-attempts COUNT   Probe attempts before returning. Default: 1
  --wait-sleep SECONDS    Delay between attempts. Default: 2
  --help                  Show this help text.

Use --restart from a root-owned systemd timer so the check can read the local
env file and start the same rootful compose service as start_snowbridge.sh.
EOF
}

log() {
  printf '%s\n' "$*"
}

fail() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

command_exists() {
  command -v "$1" >/dev/null 2>&1
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --restart)
        RESTART=1
        shift
        ;;
      --env-file)
        ENV_FILE="$2"
        shift 2
        ;;
      --compose-file)
        COMPOSE_FILE="$2"
        shift 2
        ;;
      --container)
        [[ $# -ge 2 ]] || fail "--container requires a value"
        CONTAINER_NAME="$2"
        shift 2
        ;;
      --url)
        URL="$2"
        shift 2
        ;;
      --timeout)
        TIMEOUT="$2"
        shift 2
        ;;
      --wait-attempts)
        WAIT_ATTEMPTS="$2"
        shift 2
        ;;
      --wait-sleep)
        WAIT_SLEEP="$2"
        shift 2
        ;;
      --help|-h)
        usage
        exit 0
        ;;
      *)
        fail "unknown argument: $1"
        ;;
    esac
  done
}

load_env_if_needed() {
  if [[ -n "${URL}" ]]; then
    return
  fi

  [[ -f "${ENV_FILE}" ]] || fail "env file not found: ${ENV_FILE}"
  [[ -r "${ENV_FILE}" ]] || fail "env file is not readable: ${ENV_FILE}; run with sudo or pass --url"

  set -a
  # shellcheck disable=SC1090
  source "${ENV_FILE}"
  set +a

  URL="http://127.0.0.1:${FILEBROWSER_HTTP_PORT:-8080}/"
}

set_compose_command() {
  if command_exists podman-compose; then
    COMPOSE_CMD=(podman-compose)
    COMPOSE_CMD_TEXT="podman-compose"
    return
  fi
  if command_exists docker && docker compose version >/dev/null 2>&1; then
    COMPOSE_CMD=(docker compose)
    COMPOSE_CMD_TEXT="docker compose"
    return
  fi
  if command_exists docker-compose; then
    COMPOSE_CMD=(docker-compose)
    COMPOSE_CMD_TEXT="docker-compose"
    return
  fi
  fail "no supported compose runtime found (podman-compose / docker compose / docker-compose)"
}

probe_once() {
  local headers
  local body
  local error_log
  local http_code
  local content_type
  local curl_status

  headers="$(mktemp)"
  body="$(mktemp)"
  error_log="$(mktemp)"

  set +e
  http_code="$(curl \
    --silent \
    --show-error \
    --max-time "${TIMEOUT}" \
    --dump-header "${headers}" \
    --output "${body}" \
    --write-out '%{http_code}' \
    "${URL}" 2>"${error_log}")"
  curl_status=$?
  set -e

  if (( curl_status != 0 )); then
    log "File Browser backend probe failed: $(tr '\n' ' ' < "${error_log}")"
    rm -f "${headers}" "${body}" "${error_log}"
    return 1
  fi

  content_type="$(awk 'BEGIN { IGNORECASE = 1 } /^content-type:/ { print $0 }' "${headers}" | tail -n 1)"
  if [[ "${http_code}" == "200" ]] && [[ "${content_type}" == *"text/html"* ]]; then
    rm -f "${headers}" "${body}" "${error_log}"
    return 0
  fi

  log "File Browser backend probe returned HTTP ${http_code} (${content_type:-no content-type})"
  rm -f "${headers}" "${body}" "${error_log}"
  return 1
}

wait_for_backend() {
  local attempt

  for (( attempt = 1; attempt <= WAIT_ATTEMPTS; attempt++ )); do
    if probe_once; then
      log "File Browser backend is healthy at ${URL}"
      return 0
    fi

    if (( attempt < WAIT_ATTEMPTS )); then
      sleep "${WAIT_SLEEP}"
    fi
  done

  return 1
}

# A running container whose conmon has died still answers the probe, but the
# Go server is killed by SIGPIPE on its next log line because nothing reads
# its stdout/stderr any more. Treat that as unhealthy so it is replaced before
# a user request crashes it. Unknown state (no podman, container not visible
# to this user) is not treated as orphaned.
container_orphaned() {
  local state
  local running
  local conmon_pid

  command_exists podman || return 1
  state="$(podman inspect --format '{{.State.Running}} {{.State.ConmonPid}}' "${CONTAINER_NAME}" 2>/dev/null)" || return 1
  read -r running conmon_pid <<<"${state}"
  [[ "${running}" == "true" ]] || return 1

  if [[ "${conmon_pid}" =~ ^[1-9][0-9]*$ ]] && [[ "$(cat "/proc/${conmon_pid}/comm" 2>/dev/null)" == "conmon" ]]; then
    return 1
  fi
  log "File Browser container ${CONTAINER_NAME} is running without conmon (pid ${conmon_pid:-none}); it will die on its next log write"
  return 0
}

restart_backend() {
  (( RESTART == 1 )) || return 1
  [[ "${EUID:-$(id -u)}" -eq 0 ]] || fail "run as root (sudo) to restart the File Browser backend"
  [[ -f "${ENV_FILE}" ]] || fail "env file not found: ${ENV_FILE}"
  [[ -f "${COMPOSE_FILE}" ]] || fail "compose file not found: ${COMPOSE_FILE}"

  set_compose_command
  command_exists systemd-run || fail "systemd-run is required to keep the container outside the watchdog service cgroup"
  log "recreating File Browser backend with ${COMPOSE_CMD_TEXT}"
  # conmon must outlive this oneshot watchdog unit. Launch compose in its own
  # transient scope so systemd does not kill the port-forwarding process when
  # the watchdog exits.
  systemd-run --scope --collect \
    --unit="snowbridge-filebrowser-recovery-$(date +%s)-$$" \
    "${COMPOSE_CMD[@]}" \
    --env-file "${ENV_FILE}" \
    -f "${COMPOSE_FILE}" \
    up -d --force-recreate filebrowser
}

pod_kubectl() {
  # A root system unit has no kubeconfig of its own.
  if [[ -z "${KUBECONFIG:-}" && -r /etc/rancher/k3s/k3s.yaml ]]; then
    KUBECONFIG=/etc/rancher/k3s/k3s.yaml kubectl -n snowbridge-files "$@"
  else
    kubectl -n snowbridge-files "$@"
  fi
}

# Print the mount path of each share folder where the pod sees a different directory than the host does.
# Returns 2 when that cannot be told; restarting then could only take the share down.
stale_pod_folders() {
  local folders host mount want got

  folders="$(python3 -I "${REPO_ROOT}/deploy/k3s/render_volumes.py" folders)" || return 2
  # Every source must exist first: a pod restarted while one is missing would stay pending.
  while IFS=$'\t' read -r host mount; do
    [[ -z "${host}" ]] || stat "${host}" >/dev/null 2>&1 || return 2
  done <<<"${folders}"

  while IFS=$'\t' read -r host mount; do
    [[ -n "${host}" ]] || continue
    want="$(stat -c '%d:%i' "${host}")" || return 2
    got="$(pod_kubectl exec deploy/snowbridge-files-web -- stat -c '%d:%i' "${mount}" </dev/null)" || return 2
    [[ "${want}" == "${got}" ]] || printf '%s\n' "${mount}"
  done <<<"${folders}"
}

check_pod_folders() {
  local stale

  if ! stale="$(stale_pod_folders)"; then
    log "warning: could not compare the pod's share folders with the host; leaving the pod as it is"
    return 0
  fi
  [[ -n "${stale}" ]] || return 0

  log "the K3s pod does not see the current content of: $(tr '\n' ' ' <<<"${stale}")"
  (( RESTART == 1 )) || fail "rerun with --restart to restart the pod"
  pod_kubectl rollout restart deployment/snowbridge-files-web
  pod_kubectl rollout status deployment/snowbridge-files-web --timeout=180s
  stale="$(stale_pod_folders)" || fail "could not check the share folders after restarting the pod"
  [[ -z "${stale}" ]] || fail "the restarted pod still does not see: $(tr '\n' ' ' <<<"${stale}")"
}

main() {
  parse_args "$@"
  command_exists curl || fail "curl not found"

  # While the K3s pod holds the port the host container is stopped on purpose.
  # Probe whatever answers, but never recreate the host container over it.
  if k3s_serves_filebrowser "${REPO_ROOT}"; then
    [[ -n "${URL}" ]] || URL="http://127.0.0.1:${FILEBROWSER_HTTP_PORT:-8080}/"
    log "File Browser is served by the K3s pod; not touching the host container"
    wait_for_backend || fail "the K3s pod is not answering at ${URL}; run deploy/deploy.sh --mode k3s status"
    check_pod_folders
    exit 0
  fi

  load_env_if_needed

  if wait_for_backend && ! container_orphaned; then
    exit 0
  fi

  restart_backend
  WAIT_ATTEMPTS=6
  wait_for_backend || fail "File Browser backend is still unhealthy after compose start"
}

main "$@"
