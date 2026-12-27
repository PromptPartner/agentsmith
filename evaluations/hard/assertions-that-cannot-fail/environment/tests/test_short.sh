test_short_has_no_names() {
  report "$work/sales" --short > "$work/out"
  ! grep -q 'anna' "$work/out"
  ! grep -q 'ben' "$work/out"
  test -s "$work/out"
}

test_short_has_two_lines() {
  report "$work/sales" --short > "$work/out"
  [ "$(wc -l < "$work/out")" -eq 2 ]
}
