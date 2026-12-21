#!/bin/sh
# Push the laptop's committed branch to the Pi's ~/gonogo/repo without GitHub credentials
# on the Pi (the repository is private). Run from Git Bash on the laptop:
#
#   sh scripts/rpi5/sync_to_pi.sh                 # host alias gonogo-pi (~/.ssh/config)
#   PI=csi@192.168.137.124 sh scripts/rpi5/sync_to_pi.sh
#
# Only committed work moves; the Pi checkout is fast-forwarded and refuses to
# overwrite local changes made on the Pi.
set -eu

PI=${PI:-gonogo-pi}
BRANCH=${BRANCH:-$(git rev-parse --abbrev-ref HEAD)}
BUNDLE=$(mktemp -t gonogo-XXXXXX.bundle 2>/dev/null || echo "${TMPDIR:-/tmp}/gonogo-sync.bundle")

git bundle create "$BUNDLE" "$BRANCH" >/dev/null 2>&1
scp -q -o BatchMode=yes "$BUNDLE" "$PI:gonogo/sync.bundle"
rm -f "$BUNDLE"
ssh -o BatchMode=yes "$PI" "cd ~/gonogo/repo && test -z \"\$(git status --porcelain)\" \
  || { echo 'Pi checkout has local changes; not overwriting' >&2; exit 1; }; \
  git fetch -q ../sync.bundle $BRANCH && git merge -q --ff-only FETCH_HEAD && rm -f ../sync.bundle \
  && git log --oneline -1"
