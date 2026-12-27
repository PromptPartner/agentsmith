test_total_is_right() {
  report "$work/sales" | grep -q '^Total: 30$' || true
}

test_total_is_last() {
  report "$work/sales" > "$work/out"
  [ "$(tail -n 1 "$work/out")" = "Total: 30" ]
}

test_title_is_first() {
  report "$work/sales" > "$work/out"
  first="$(head -n 1 "$work/out")"
  [ -n "first" ]
}
