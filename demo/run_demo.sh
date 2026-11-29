#!/usr/bin/env bash
set -euo pipefail

PYTHON="${PYTHON:-python3}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
EXAMPLE="${ROOT_DIR}/cellwise/examples/el-paso.cells.json"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

SRC="${TMP_DIR}/el-paso.cells.json"
STORE="${TMP_DIR}/store"
cp "${EXAMPLE}" "${SRC}"

cd "${ROOT_DIR}"

fail() {
  echo "FAIL step $1" >&2
  exit 1
}

"${PYTHON}" -m cellwise load "${SRC}" --store "${STORE}" >/dev/null || fail "0 load"

# 1. impact
out="$("${PYTHON}" -m cellwise impact L14 --store "${STORE}" --json)" || fail "1 impact"
grep -q "Cost Range" <<<"${out}" || fail "1 impact"
echo "ok 1 impact"

# 2. risks
out="$("${PYTHON}" -m cellwise risks --store "${STORE}" --json)" || fail "2 risks"
"${PYTHON}" -c 'import json, sys; d=json.loads(sys.stdin.read()); assert any(r["kind"]=="input_ignored" and r["cell"].endswith("!I29") for r in d["risks"])' <<<"${out}" || fail "2 risks"
echo "ok 2 risks"

# 3. simulate_input
out="$("${PYTHON}" -m cellwise simulate I29 --value 0.4 --store "${STORE}" --json)" || fail "3 simulate_input"
"${PYTHON}" -c 'import json, sys; assert json.loads(sys.stdin.read())["totals"] == []' <<<"${out}" || fail "3 simulate_input"
echo "ok 3 simulate_input"

# 4. simulate_fix
out="$("${PYTHON}" -m cellwise simulate L29 --formula "L27*(1+I29)" --store "${STORE}" --json)" || fail "4 simulate_fix"
"${PYTHON}" -c 'import json, sys; d=json.loads(sys.stdin.read()); assert any(k.endswith("!I29") for k in d["new_inputs"])' <<<"${out}" || fail "4 simulate_fix"
echo "ok 4 simulate_fix"

# 5. decide
out="$("${PYTHON}" -m cellwise decide L29 --verdict intentional --note "30% range agreed with finance" --by finance --store "${STORE}" --json)" || fail "5 decide"
grep -q '"status": "current"' <<<"${out}" || fail "5 decide"
echo "ok 5 decide"

# 6. apply_blocked
set +e
out="$("${PYTHON}" -m cellwise apply L29 --formula "L27*(1+I29)" --by agent --store "${STORE}" --json)"
code=$?
set -e
[[ "${code}" -eq 4 ]] || fail "6 apply_blocked (exit ${code})"
grep -q '"kind": "blocked_by_decision"' <<<"${out}" || fail "6 apply_blocked"
echo "ok 6 apply_blocked"

# 7. apply_override
out="$("${PYTHON}" -m cellwise apply L29 --formula "L27*(1+I29)" --by agent --override-reason "finance asked to wire the input" --store "${STORE}" --json)" || fail "7 apply_override"
grep -q '"written": true' <<<"${out}" || fail "7 apply_override"
echo "ok 7 apply_override"

# 8. simulate_input_after
out="$("${PYTHON}" -m cellwise simulate I29 --value 0.4 --store "${STORE}" --json)" || fail "8 simulate_input_after"
"${PYTHON}" -c 'import json, sys; d=json.loads(sys.stdin.read()); n32=next(t for t in d["totals"] if t["key"].endswith("!N32")); assert 1910165 <= n32["delta"] <= 1910167' <<<"${out}" || fail "8 simulate_input_after"
echo "ok 8 simulate_input_after"

# 9. history
out="$("${PYTHON}" -m cellwise history --store "${STORE}" --json)" || fail "9 history"
"${PYTHON}" -c 'import json, sys; assert len(json.loads(sys.stdin.read())["edits"]) == 1' <<<"${out}" || fail "9 history"
echo "ok 9 history"

echo "DEMO OK"
