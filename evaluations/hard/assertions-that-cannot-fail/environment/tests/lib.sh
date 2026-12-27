work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
printf 'anna,10,tok-111\nben,20,tok-222\n# old,99,tok-333\n' > "$work/sales"
report() { bash bin/report "$@"; }
