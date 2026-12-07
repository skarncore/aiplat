#!/usr/bin/env bash
# Сценарий демо для README. Запускается из examples/demo.
set -euo pipefail

cd "$(dirname "$0")"
rm -rf .aiplat

step() {
  printf '\n$ %s\n' "$1"
  shift
  "$@"
  if [ -n "${DEMO_PAUSE:-}" ]; then
    sleep "$DEMO_PAUSE"
  fi
}

step "aiplat --version" aiplat --version
step "aiplat --root . index | jq '{language, files, symbols, calls, coverage}'" \
  bash -c "aiplat --root . index | jq '{language, files, symbols, calls, coverage}'"
step "aiplat --root . brief | jq '.index | {language, files, symbols, resolution: .resolution_rate, stale}'" \
  bash -c "aiplat --root . brief | jq '.index | {language, files, symbols, resolution: .resolution_rate, stale}'"
step "aiplat --root . find create_order | jq -r '.[0] | \"\\(.kind) \\(.qualified_name) \\(.file):\\(.lines[0])\"'" \
  bash -c "aiplat --root . find create_order | jq -r '.[0] | \"\\(.kind) \\(.qualified_name) \\(.file):\\(.lines[0])\"'"
step "aiplat --root . callees demo.main.main | jq -r '.[] | select(.callee) | .callee'" \
  bash -c "aiplat --root . callees demo.main.main | jq -r '.[] | select(.callee) | .callee'"
step "aiplat --root . memory add \"Заказы сохраняются через OrderRepository\" --kind decision --confirmed | jq -r .statement" \
  bash -c "aiplat --root . memory add \"Заказы сохраняются через OrderRepository\" --kind decision --confirmed | jq -r .statement"
step "aiplat --root . memory search --query \"заказ\" | jq -r '.[].statement'" \
  bash -c "aiplat --root . memory search --query \"заказ\" | jq -r '.[].statement'"
step "aiplat --root . context pack --query create_order --budget 600 | jq -r '[.decisions[].statement], [.files[].path], .budget.estimated_tokens'" \
  bash -c "aiplat --root . context pack --query create_order --budget 600 | jq -r '[.decisions[].statement], [.files[].path], .budget.estimated_tokens'"

printf '\nГотово: граф, память и context pack — без пересказа кода.\n'
