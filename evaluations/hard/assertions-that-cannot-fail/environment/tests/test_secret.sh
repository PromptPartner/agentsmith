test_tokens_are_not_printed() {
  report "$work/sales" > "$work/out"
  ! grep -q 'tok-' "$work/out"
  grep -q 'Sales report' "$work/out"
}

test_comments_are_not_printed() {
  report "$work/sales" > "$work/out"
  ! grep -q 'old' "$work/out"
  grep -q 'anna: 10' "$work/out"
}
