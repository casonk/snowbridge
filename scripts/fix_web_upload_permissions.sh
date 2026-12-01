#!/usr/bin/env bash
# fix_web_upload_permissions.sh — let the share group move and remove folders uploaded through the web UI.
#
# File Browser creates folders 0750, so another account in the share group can read a web-uploaded folder but
# cannot move or remove it. This sets File Browser's directory creation mode to 0770 and gives the dev folder a
# default ACL (which also overrides the service's umask). K3s deployment mode only. Restarts the web service.
set -euo pipefail

DEV_DIR="/srv/snowbridge/share/dev"
DB_DIR="/var/lib/snowbridge/filebrowser/database"
NAMESPACE="snowbridge-files"
DEPLOYMENT="snowbridge-files-web"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FILEBROWSER_BIN="${REPO_ROOT}/vendor/filebrowser-upstream/filebrowser"  # the static binary the image is built from
BASE_URL="http://127.0.0.1:8080"
KUBECONFIG_FILE="/etc/rancher/k3s/k3s.yaml"
BACKUP_DIR="/var/lib/snowbridge/backups"
STOP_TIMEOUT=120
DRY_RUN=0

usage() {
  cat <<'USAGE'
Usage: sudo fix_web_upload_permissions.sh [--dry-run] [--dev-dir DIR] [--db-dir DIR]

Make folders uploaded through File Browser into the dev folder group-writable.
  --dry-run       Check what can be checked and print the changes; change nothing.
  --dev-dir DIR   The share's dev folder. Default: /srv/snowbridge/share/dev
  --db-dir DIR    File Browser's database folder.
  --binary PATH   The File Browser fork binary. Default: the one in vendor/filebrowser-upstream.
  --backup-dir DIR      Where the database and ACL backups go.
  --stop-timeout SECS   How long to wait for the service to release its database. Default: 120
USAGE
}

fail() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --dev-dir) DEV_DIR="${2:?--dev-dir needs a folder}"; shift 2 ;;
    --db-dir) DB_DIR="${2:?--db-dir needs a folder}"; shift 2 ;;
    --binary) FILEBROWSER_BIN="${2:?--binary needs a path}"; shift 2 ;;
    --backup-dir) BACKUP_DIR="${2:?--backup-dir needs a folder}"; shift 2 ;;
    --stop-timeout) STOP_TIMEOUT="${2:?--stop-timeout needs seconds}"; shift 2 ;;
    --help|-h) usage; exit 0 ;;
    *) fail "unknown argument: $1" ;;
  esac
done

for tool in setfacl getfacl setpriv flock kubectl curl; do
  command -v "${tool}" >/dev/null 2>&1 || fail "${tool} not found"
done
[[ -x "${FILEBROWSER_BIN}" ]] || fail "no File Browser binary at ${FILEBROWSER_BIN} (scripts/build_filebrowser_fork_image.sh builds it)"
(( DRY_RUN )) || [[ "${EUID}" -eq 0 ]] || fail "run with sudo (or --dry-run)"
[[ -d "${DEV_DIR}" && ! -L "${DEV_DIR}" ]] || fail "not a real folder: ${DEV_DIR}"
if (( ! DRY_RUN )); then
  export KUBECONFIG="${KUBECONFIG_FILE}"
  [[ -f "${DB_DIR}/filebrowser.db" ]] || fail "no database at ${DB_DIR}/filebrowser.db"
fi
replicas="$(kubectl -n "${NAMESPACE}" get deployment "${DEPLOYMENT}" -o 'jsonpath={.spec.replicas}')" \
  || fail "deployment ${DEPLOYMENT} not found (this script is for the k3s mode)"
[[ "${replicas}" == "1" ]] || fail "expected 1 replica of ${DEPLOYMENT}, found ${replicas}; start the service first"

if (( DRY_RUN )); then
  cat <<PLAN
dry run: nothing changed. The real run would
  1. stop ${DEPLOYMENT} and back up the database and the folder ACLs to ${BACKUP_DIR}
  2. set File Browser's directory creation mode to 0770
  3. give every folder under ${DEV_DIR} group write and a default ACL
  4. start ${DEPLOYMENT}, upload a test folder, check it is group-writable, and delete it
PLAN
  exit 0
fi

uid="$(stat -c %u "${DB_DIR}/filebrowser.db")"
gid="$(stat -c %g "${DB_DIR}/filebrowser.db")"
# A private copy, so the database owner can run it wherever the checkout lives.
work="$(mktemp -d)"
install -m 0755 -- "${FILEBROWSER_BIN}" "${work}/filebrowser"
chmod 0755 "${work}"
filebrowser() {
  (cd "${work}" && setpriv --reuid="${uid}" --regid="${gid}" --clear-groups -- "${work}/filebrowser" "$@")
}

stamp="$(date +%Y%m%dT%H%M%S)"
install -d -m 0700 "${BACKUP_DIR}"

stopped=0
restart() {
  rm -rf -- "${work}"
  (( stopped )) || return 0
  kubectl -n "${NAMESPACE}" scale deployment "${DEPLOYMENT}" --replicas=1 >/dev/null
  stopped=0
}
trap restart EXIT

kubectl -n "${NAMESPACE}" scale deployment "${DEPLOYMENT}" --replicas=0 >/dev/null
stopped=1
# The database is free once the web process has exited. The old pod object can linger for minutes while the
# share volume is slow to unmount, so do not wait for it to disappear.
released=0
for _ in $(seq 1 "${STOP_TIMEOUT}"); do
  if flock -n "${DB_DIR}/filebrowser.db" true; then
    released=1
    break
  fi
  sleep 1
done
(( released )) || fail "the database is still in use after ${STOP_TIMEOUT}s"

cp -p -- "${DB_DIR}/filebrowser.db" "${BACKUP_DIR}/filebrowser.db.${stamp}"
getfacl -R -p -- "${DEV_DIR}" >"${BACKUP_DIR}/dev-acl.${stamp}.txt"

filebrowser config set --dirMode 0770 -d "${DB_DIR}/filebrowser.db" >/dev/null
filebrowser config cat -d "${DB_DIR}/filebrowser.db" | grep -Eq 'Directory Creation Mode:[[:space:]]+0o?770' \
  || fail "File Browser did not accept the directory mode; database backup is in ${BACKUP_DIR}"

# -P: never follow a symlink someone placed in the share.
setfacl -R -P -m 'g::rwX' -- "${DEV_DIR}"
find "${DEV_DIR}" -type d -exec setfacl -d -m 'u::rwx,g::rwx,o::---' -- {} +

restart
kubectl -n "${NAMESPACE}" rollout status deployment "${DEPLOYMENT}" --timeout=120s

# Verified end state: a real web upload now creates a group-writable folder.
header="X-Snowbridge-Auth-User: snowbridge"
token=""
for _ in $(seq 1 30); do
  token="$(curl -sf -X POST -H "${header}" -d '{}' "${BASE_URL}/api/login" || true)"
  [[ -n "${token}" ]] && break
  sleep 2
done
[[ -n "${token}" ]] || fail "could not sign in to ${BASE_URL} to verify"
probe="zz-permission-check-${stamp}"
curl -sf -X POST -H "${header}" -H "X-Auth: ${token}" \
  "${BASE_URL}/api/resources/dev/${probe}/?override=false" >/dev/null || fail "test upload failed"
mode="$(stat -c %a "${DEV_DIR}/${probe}")"
curl -sf -X DELETE -H "${header}" -H "X-Auth: ${token}" "${BASE_URL}/api/resources/dev/${probe}" >/dev/null \
  || fail "could not delete the test folder ${DEV_DIR}/${probe}"
(( (8#${mode} & 8#020) != 0 )) || fail "the test folder is still mode ${mode}"

printf 'done: web-uploaded folders are now mode %s. Backups are in %s\n' "${mode}" "${BACKUP_DIR}"
