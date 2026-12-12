#!/usr/bin/env bash
# U1 acceptance: a single changed byte anywhere is caught, by both verifiers.
#   tamper-check.sh BUNDLE_DIR ALLOWED_SIGNERS
# Each case changes one byte, expects verify_bundle.py and Verify-Bundle.ps1 (when pwsh exists) to fail, and
# restores the byte. Exits non-zero if a verifier accepts a tampered bundle or rejects the restored one.
set -euo pipefail

bundle=${1:?bundle folder}
signers=${2:?allowed signers file}
here=$(cd "$(dirname "$0")/../.." && pwd)
py=(python3 "$here/bundle/verify_bundle.py" "$bundle" --allowed-signers "$signers")
ps=()
if command -v pwsh >/dev/null 2>&1; then
  ps=(pwsh -NoProfile -File "$here/bundle/Verify-Bundle.ps1" -BundleDir "$bundle" -AllowedSigners "$signers")
fi

verifiers_pass() {
  "${py[@]}" >/dev/null || return 1
  if [ ${#ps[@]} -gt 0 ]; then "${ps[@]}" >/dev/null || return 1; fi
  return 0
}

# flip_byte FILE OFFSET: xor the byte at OFFSET with 0x01, in place
flip_byte() {
  python3 - "$1" "$2" <<'PY'
import sys
path, off = sys.argv[1], int(sys.argv[2])
with open(path, "r+b") as f:
    f.seek(off)
    b = f.read(1)
    f.seek(off)
    f.write(bytes([b[0] ^ 1]))
PY
}

fail=0
case_check() {
  local label=$1 file=$2 offset=$3
  flip_byte "$file" "$offset"
  if "${py[@]}" >/dev/null; then echo "FAIL $label: verify_bundle.py accepted it"; fail=1; else echo "ok   $label: verify_bundle.py refused"; fi
  if [ ${#ps[@]} -gt 0 ]; then
    if "${ps[@]}" >/dev/null; then echo "FAIL $label: Verify-Bundle.ps1 accepted it"; fail=1; else echo "ok   $label: Verify-Bundle.ps1 refused"; fi
  fi
  flip_byte "$file" "$offset"
}

verifiers_pass || { echo "FAIL the untouched bundle does not verify"; exit 1; }

first_part=$(find "$bundle/images" -name '*.part000' | sort | head -1)
size=$(stat -c %s "$first_part" 2>/dev/null || stat -f %z "$first_part")
case_check "one byte in the middle of $(basename "$first_part")" "$first_part" $((size / 2))
case_check "one byte in compose.yaml" "$bundle/compose.yaml" 10
# "version": "X" -> change a digit of the version: the manifest's checksums still hold, the signature must not
offset=$(python3 -c 'import sys;d=open(sys.argv[1],"rb").read();print(d.index(b"\"version\"")+12)' "$bundle/manifest.json")
case_check "one byte in manifest.json" "$bundle/manifest.json" "$offset"
case_check "one byte in manifest.json.sig" "$bundle/manifest.json.sig" 120

verifiers_pass || { echo "FAIL the restored bundle no longer verifies"; exit 1; }
[ "$fail" -eq 0 ] && echo "every changed byte was caught"
exit "$fail"
