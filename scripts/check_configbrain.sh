#!/usr/bin/env bash
# configbrain2 の、d2v を使うテストを、この作業ツリーの d2v で回す。
# d2v.diagram を変えたら、master に入れる前に回す (configbrain2 は d2v を外の部品として使っている)。
#
#   scripts/check_configbrain.sh            # ~/git/configbrain2 を使う
#   CONFIGBRAIN=/path/to/configbrain2 scripts/check_configbrain.sh
#
# 回すのは、configbrain2 の tests/ のうち "d2v" を参照するテスト。configbrain2 のファイルは書き換えない。
set -u
here="$(cd "$(dirname "$0")/.." && pwd)"
cb="${CONFIGBRAIN:-$HOME/git/configbrain2}"
py="$cb/.venv/bin/python"
[ -x "$py" ] || { echo "configbrain2 の .venv が無い: $py" >&2; exit 2; }

cd "$cb" || exit 2
tests=$(grep -l 'd2v' tests/test_*.py | sort)
[ -n "$tests" ] || { echo "d2v を使うテストが見つからない: $cb/tests" >&2; exit 2; }
echo "d2v: $here/src"
echo "configbrain2: $cb ($(git rev-parse --short HEAD 2>/dev/null))"
fail=0
for t in $tests; do
  log=$(mktemp)
  start=$SECONDS
  if PYTHONPATH="$here/src:." "$py" "$t" >"$log" 2>&1; then
    echo "  ok    $t ($((SECONDS - start)) 秒)"
  else
    echo "  FAIL  $t ($((SECONDS - start)) 秒)"
    tail -20 "$log" | sed 's/^/        /'
    fail=1
  fi
  rm -f "$log"
done
[ $fail -eq 0 ] && echo "全部 ok" || echo "失敗あり"
exit $fail
