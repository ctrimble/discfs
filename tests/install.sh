#!/bin/sh
# Tries install.sh for real. Needs root, Docker, the flac tools and an image
# called discfs. Everything it makes is on a small disk of its own in memory.
#   sudo sh tests/install.sh [shell to run install.sh with]
set -eu
cd "$(dirname "$0")/.."
SHELL_TO_TRY=${1:-sh}
DISK=/tmp/discfs-install-test
RIPS="$DISK/my rips" SONGS="$DISK/my songs" STATE=$DISK/state

run() { $SHELL_TO_TRY install.sh "$@" </dev/null; }
clean() {
    docker rm -f discfs >/dev/null 2>&1 || true
    while umount -l "$SONGS/CDs" 2>/dev/null; do :; done
    umount -l "$DISK" 2>/dev/null || true
    rmdir "$DISK" 2>/dev/null || true
}
refuses() {     # words it should say, then what to run
    words=$1; shift
    if out=$(run "$@" 2>&1); then echo "should have refused: $*"; echo "$out"; exit 1; fi
    case $out in *"$words"*) echo "ok: refused, $words" ;; *) echo "wrong reason: $out"; exit 1 ;; esac
}

if docker container inspect discfs >/dev/null 2>&1; then echo "there's a discfs here already"; exit 1; fi
trap clean EXIT
mkdir "$DISK"
mount -t tmpfs none "$DISK"
mount --make-private "$DISK"
mkdir "$RIPS"
python3 -B -c "import sys; from pathlib import Path; from tests.test_discfs import make_disc; make_disc(Path(sys.argv[1], 'First Album.flac'), ['One', 'Two'])" "$RIPS"
sum=$(cksum "$RIPS/First Album.flac")
set -- --rips "$RIPS" --songs "$SONGS" --state "$STATE" --image discfs

refuses "no one to ask" "$@"
refuses "full path" --rips rips --songs "$SONGS" --state "$STATE" --yes
refuses "inside one another" --rips "$RIPS" --songs "$RIPS/songs" --state "$STATE" --yes
refuses "has to be apart" --rips "$RIPS" --songs "$SONGS" --state "$SONGS/state" --yes
refuses "there's no folder" --rips "$DISK/nope" --songs "$SONGS" --state "$STATE" --yes
refuses "tag or file" "$@" --preferred-cue both --yes
refuses "in a path" --rips "$RIPS" --songs "$DISK/a:b" --state "$STATE" --yes
mkdir "$SONGS"; touch "$SONGS/mine"
refuses "has other things in it" "$@" --yes
rm "$SONGS/mine"; rmdir "$SONGS"
docker create --name discfs discfs >/dev/null
refuses "already a container" "$@" --yes
docker rm discfs >/dev/null
test "$(ls "$DISK")" = "my rips"
echo "ok: nothing changed so far"

run "$@" --yes
test -f "$SONGS/CDs/Example Band/First Album/02 - Two.flac"
flac -t -s "$SONGS/CDs/Example Band/First Album/02 - Two.flac"
echo "ok: set up"

echo '["First Album.flac"]' > "$STATE/fixes.toml"
run --state "$STATE" --yes       # the rest comes from last time
test -f "$SONGS/CDs/Example Band/First Album/02 - Two.flac"
refuses "Remove it first" --rips "$RIPS" --songs "$DISK/other" --state "$STATE" --yes
echo "ok: again"

printf 'TITLE "First Album"\nPERFORMER "Example Band"\nFILE "First Album.wav" WAVE\n  TRACK 01 AUDIO\n    TITLE "From the file"\n    INDEX 01 00:00:00\n' > "$RIPS/First Album.cue"
touch -d "1 hour ago" "$RIPS/First Album.cue"
run --state "$STATE" --preferred-cue file --yes
test -f "$SONGS/CDs/Example Band/First Album/01 - From the file.flac"
run --state "$STATE" --yes       # remembered
test -f "$SONGS/CDs/Example Band/First Album/01 - From the file.flac"
run --state "$STATE" --preferred-cue tag --yes
test -f "$SONGS/CDs/Example Band/First Album/02 - Two.flac"
echo "ok: .cue files first, and back"

docker kill discfs >/dev/null
run --state "$STATE" --yes
test -f "$SONGS/CDs/Example Band/First Album/02 - Two.flac"
echo "ok: after a crash"

run --uninstall --state "$STATE" --yes
test ! -e "$SONGS"
test "$(ls -A "$STATE")" = fixes.toml
test "$(cksum "$RIPS/First Album.flac")" = "$sum"
if docker container inspect discfs >/dev/null 2>&1; then echo "the container is still there"; exit 1; fi
refuses "wasn't set up" --uninstall --state "$STATE" --yes
echo "ok: removed, and the rip is as it was"
