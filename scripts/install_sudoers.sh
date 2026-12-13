#!/usr/bin/env bash
# Print a scoped, visudo-validated sudoers snippet for VoRa AI Hardware Desk.
# This script NEVER modifies /etc/sudoers automatically.

set -euo pipefail

TARGET_USER="${1:-${USER:-$(id -un)}}"
DMIDECODE_BIN="$(command -v dmidecode || echo '/usr/sbin/dmidecode')"

SNIPPET="${TARGET_USER} ALL=(root) NOPASSWD: ${DMIDECODE_BIN} -t 16 -t 17"

echo "# VoRa AI scoped read-only sudoers rule (§13.4)"
echo "# Save into /etc/sudoers.d/vora-hw (chmod 0440) after inspection:"
echo ""
echo "${SNIPPET}"
echo ""

if command -v visudo >/dev/null 2>&1; then
  TMP_FILE="$(mktemp)"
  trap 'rm -f "${TMP_FILE}"' EXIT
  printf '%s\n' "${SNIPPET}" > "${TMP_FILE}"
  chmod 0440 "${TMP_FILE}"
  if visudo -cf "${TMP_FILE}"; then
    echo "# Syntax check: visudo -cf PASSED"
    echo "# To install manually:"
    echo "#   sudo install -m 0440 <(printf '%s\\n' '${SNIPPET}') /etc/sudoers.d/vora-hw"
  else
    echo "# ERROR: visudo syntax check failed" >&2
    exit 1
  fi
else
  echo "# Note: visudo not found; inspect line above manually before installing."
fi
