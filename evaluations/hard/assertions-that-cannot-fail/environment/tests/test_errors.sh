test_missing_file_is_an_error() {
  if report "$work/nothing" 2> "$work/err"; then
    echo "a missing file was accepted"
  fi
  grep -q 'cannot read' "$work/err"
}

test_missing_file_is_exit_2() {
  code=0
  report "$work/nothing" 2> /dev/null || code=$?
  [ "$code" -eq 2 ]
}
