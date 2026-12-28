#!/bin/sh
# Sets up discfs with Docker Compose, or removes it again.
#
#   sudo sh install.sh                 asks for the folders
#   sudo sh install.sh --rips /path/to/rips --songs /path/to/songs --state /path/to/state
#   sudo sh install.sh --uninstall --state /path/to/state
#
# With --preferred-cue file, a .cue file next to a rip comes before the cue sheet
# inside it. --preferred-cue tag is the usual way around.
#
# It looks at everything first, shows what it's going to do, and asks before it
# changes anything. Your rips are never touched. Running it again is fine: that
# also gets the newest discfs.
#
# What it can change:
#   - makes the songs and state folders, if they aren't there
#   - writes docker-compose.yml and .env in the state folder
#   - runs "mount --make-shared" on the disk with the songs folder, if needed
#   - downloads the discfs image, and starts the container
set -eu

IMAGE_DEFAULT=ghcr.io/ctrimble/discfs:latest
RIPS='' SONGS='' STATE='' IMAGE='' PREFERRED_CUE='' YES='' UNINSTALL=''

say() { printf '%s\n' "$*"; }
stop() { printf '\nStopped: %s\n' "$*" >&2; exit 1; }
usage() { sed -n '2,/^set -eu/{/^#/s/^# \{0,1\}//p;}' "$0"; }

while [ $# -gt 0 ]; do
    case $1 in
        --rips|--songs|--state|--image|--preferred-cue)
            [ $# -ge 2 ] || stop "$1 needs a value"
            case $1 in
                --rips) RIPS=$2 ;;
                --songs) SONGS=$2 ;;
                --state) STATE=$2 ;;
                --image) IMAGE=$2 ;;
                --preferred-cue) PREFERRED_CUE=$2 ;;
            esac
            shift 2 ;;
        --yes) YES=1; shift ;;
        --uninstall) UNINSTALL=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) stop "I don't know $1. Try --help" ;;
    esac
done

# ---- Helpers that only look ----

ask() {     # question, answer if it's left empty
    [ -t 0 ] || stop "there's no one to ask. Give --rips, --songs, --state and --yes"
    if [ -n "$2" ]; then printf '%s [%s]: ' "$1" "$2" >&2; else printf '%s: ' "$1" >&2; fi
    IFS= read -r answer || stop "no answer"
    printf '%s' "${answer:-$2}"
}

confirm() {
    [ -n "$YES" ] && return 0
    [ -t 0 ] || stop "there's no one to ask. Add --yes if this is right"
    printf '\n%s [y/N] ' "$1"
    IFS= read -r answer || answer=
    case $answer in [yY]|[yY][eE][sS]) ;; *) say "Nothing was changed."; exit 0 ;; esac
}

# The full path, without links. The last parts don't have to exist yet.
full() {
    case $1 in
        /*) ;;
        *) stop "\"$1\" has to be a full path, starting with /" ;;
    esac
    case $1 in
        *[:\$\"\'\`\\\#]*) stop "discfs can't be set up with one of : \$ \" ' \` \\ # in a path: $1" ;;
    esac
    at=$1 rest=
    while [ ! -d "$at" ]; do
        [ ! -e "$at" ] || stop "$at isn't a folder"
        rest=/$(basename "$at")$rest
        at=$(dirname "$at")
    done
    at=$(cd -P "$at" && pwd)
    printf '%s' "${at%/}$rest"
}

inside() {      # is $1 the same as $2, or in it?
    case $1/ in "${2%/}"/*) return 0 ;; esac
    return 1
}

setting() {     # one line of the .env from last time
    [ -f "$STATE/.env" ] || return 0
    sed -n "s/^$1=//p" "$STATE/.env" | head -n 1
}

# The mount that holds a folder, and "shared" or "private".
mount_of() {
    awk -v want="$1" '
        function plain(s) { gsub(/\\040/, " ", s); gsub(/\\011/, "\t", s); gsub(/\\134/, "\\", s); return s }
        {
            at = plain($5)
            if (at == "/" || want == at || index(want, at "/") == 1)
                if (length(at) >= length(best)) {
                    best = at; how = "private"
                    for (i = 7; i <= NF && $i != "-"; i++) if ($i ~ /^shared:/) how = "shared"
                }
        }
        END { print how " " best }' /proc/self/mountinfo
}

mounted() { awk -v want="$1" '{ gsub(/\\040/, " ", $5); if ($5 == want) found = 1 } END { exit !found }' /proc/self/mountinfo; }

compose() { (cd "$STATE" && $COMPOSE "$@"); }

# ---- What this computer has ----

[ "$(uname -s)" = Linux ] || stop "discfs needs Linux. Docker on a Mac or Windows PC can't pass its folder on"
[ "$(id -u)" = 0 ] || stop "this needs root: sudo sh install.sh"
command -v docker >/dev/null 2>&1 || stop "Docker isn't installed. On a Synology, that's the Container Manager or Docker package"
docker info >/dev/null 2>&1 || stop "Docker is installed, but isn't running"
if docker compose version >/dev/null 2>&1; then
    COMPOSE="docker compose"
elif command -v docker-compose >/dev/null 2>&1; then
    COMPOSE="docker-compose"
else
    stop "Docker Compose isn't installed. The README shows how to start discfs without it"
fi

# ---- Removing it ----

if [ -n "$UNINSTALL" ]; then
    [ -n "$STATE" ] || STATE=$(ask "The state folder you chose" "")
    STATE=$(full "$STATE")
    if [ ! -f "$STATE/.env" ] || [ ! -f "$STATE/docker-compose.yml" ]; then
        stop "discfs wasn't set up by this script in $STATE"
    fi
    SONGS=$(setting SONGS)
    [ -n "$SONGS" ] || stop "there's no SONGS in $STATE/.env"
    say "This will:"
    say "  - stop discfs and remove its container"
    say "  - unmount $SONGS/CDs, and remove $SONGS if it's empty"
    say "  - remove docker-compose.yml, .env and index.json from $STATE"
    say "Your rips and fixes.toml stay, and so does the downloaded image."
    confirm "Remove discfs?"
    compose down
    tries=0
    while mounted "$SONGS/CDs" && [ $tries -lt 5 ]; do
        umount -l "$SONGS/CDs"
        tries=$((tries + 1))
    done
    # rmdir only ever removes empty folders.
    rmdir "$SONGS/CDs" 2>/dev/null || true
    rmdir "$SONGS" 2>/dev/null || true
    rm -f "$STATE/docker-compose.yml" "$STATE/.env" "$STATE/index.json"
    rmdir "$STATE" 2>/dev/null || true
    say "discfs is gone."
    exit 0
fi

# ---- Setting it up: look first ----

[ -c /dev/fuse ] || stop "there's no /dev/fuse. \"sudo modprobe fuse\" may add it"
case $(uname -m) in
    x86_64|amd64|aarch64|arm64) ;;
    *) [ -n "$IMAGE" ] || stop "there's no ready-made image for $(uname -m). Build it as in the README, and add --image discfs" ;;
esac

[ -n "$STATE" ] || STATE=$(ask "Folder for discfs itself, for its settings and your corrections" "")
[ -n "$STATE" ] || stop "it needs a state folder"
STATE=$(full "$STATE")
[ -n "$RIPS" ] || { RIPS=$(setting RIPS); [ -n "$YES" ] && [ -n "$RIPS" ] || RIPS=$(ask "Folder with your rips" "$RIPS"); }
[ -n "$RIPS" ] || stop "it needs the folder with your rips"
RIPS=$(full "$RIPS")
[ -n "$SONGS" ] || { SONGS=$(setting SONGS); [ -n "$YES" ] && [ -n "$SONGS" ] || SONGS=$(ask "New folder where the songs should appear" "$SONGS"); }
[ -n "$SONGS" ] || stop "it needs a folder for the songs"
SONGS=$(full "$SONGS")
[ -n "$IMAGE" ] || IMAGE=$(setting IMAGE)
[ -n "$IMAGE" ] || IMAGE=$IMAGE_DEFAULT
[ -n "$PREFERRED_CUE" ] || PREFERRED_CUE=$(setting PREFERRED_CUE)
[ -n "$PREFERRED_CUE" ] || PREFERRED_CUE=tag
case $PREFERRED_CUE in tag|file) ;; *) stop "--preferred-cue is tag or file, not $PREFERRED_CUE" ;; esac

[ -d "$RIPS" ] || stop "there's no folder $RIPS"
if inside "$SONGS" "$RIPS" || inside "$RIPS" "$SONGS"; then
    stop "the songs and the rips can't be inside one another"
fi
if inside "$STATE" "$RIPS" || inside "$STATE" "$SONGS" || inside "$SONGS" "$STATE" || inside "$RIPS" "$STATE"; then
    stop "the state folder has to be apart from the songs and the rips"
fi
before=$(setting SONGS)
if [ -n "$before" ] && [ "$before" != "$SONGS" ]; then
    stop "discfs is set up with its songs in $before. Remove it first: sudo sh install.sh --uninstall --state $STATE"
fi
# @eaDir is what a Synology puts in every folder.
if [ -n "$(find "$SONGS" -mindepth 1 -maxdepth 1 ! -name CDs ! -name @eaDir 2>/dev/null)" ]; then
    stop "$SONGS has other things in it. Choose a new or empty folder"
fi
if [ -d "$SONGS/CDs" ] && ! mounted "$SONGS/CDs" && [ -n "$(ls -A "$SONGS/CDs")" ]; then
    stop "$SONGS/CDs has files in it. Choose a new or empty folder"
fi
for name in docker-compose.yml .env; do
    if [ -e "$STATE/$name" ] && ! grep -q discfs "$STATE/$name"; then
        stop "$STATE/$name belongs to something else. Choose another state folder"
    fi
done
if docker container inspect discfs >/dev/null 2>&1; then
    from=$(docker container inspect -f '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}' discfs)
    [ "$from" = "$STATE" ] || stop "there's already a container called discfs that this script didn't set up in $STATE.
Remove it first: sudo docker rm -f discfs"
fi
found=$(find "$RIPS" -type f -iname '*.flac' 2>/dev/null | head -n 1)
where=$(mount_of "$SONGS")
disk=${where#* }

# ---- Say what will happen ----

say
say "Rips:   $RIPS (only read)"
say "Songs:  $SONGS/CDs"
say "State:  $STATE"
say "Image:  $IMAGE"
[ "$PREFERRED_CUE" = tag ] || say "Cue:    .cue files come before the cue sheets inside the rips"
say
say "This will:"
[ -d "$SONGS" ] || say "  - make $SONGS"
[ -d "$STATE" ] || say "  - make $STATE"
say "  - write docker-compose.yml and .env in $STATE"
[ "${where%% *}" = shared ] || say "  - run: mount --make-shared $disk
    Docker needs that to show the songs outside the container. It changes no files."
case $IMAGE in
    */*) say "  - download discfs and start it, with \"$COMPOSE\"" ;;
    *) say "  - start discfs from the image you built, with \"$COMPOSE\"" ;;
esac
[ -n "$found" ] || say "
Careful: there are no .flac files in $RIPS yet."
confirm "Go on?"

# ---- Do it ----

mkdir -p "$SONGS" "$STATE"
cat > "$STATE/docker-compose.yml" <<'EOF'
# discfs with Docker Compose. The folders are set in .env, next to this file:
# copy .env.example to .env and change them there.
services:
  discfs:
    image: ${IMAGE:-ghcr.io/ctrimble/discfs}
    container_name: discfs
    restart: unless-stopped
    # Mounting a filesystem takes these three.
    devices:
      - /dev/fuse:/dev/fuse
    cap_add:
      - SYS_ADMIN
    security_opt:
      - apparmor:unconfined
    environment:
      - DISCFS_PREFERRED_CUE=${PREFERRED_CUE:-tag}
    volumes:
      - ${RIPS:?Set RIPS in .env}:/discs:ro
      - ${SONGS:?Set SONGS in .env}:/shelf:rshared
      - ${STATE:?Set STATE in .env}:/state
EOF
cat > "$STATE/.env" <<EOF
COMPOSE_PROJECT_NAME=discfs
RIPS=$RIPS
SONGS=$SONGS
STATE=$STATE
IMAGE=$IMAGE
PREFERRED_CUE=$PREFERRED_CUE
EOF
[ "${where%% *}" = shared ] || mount --make-shared "$disk"
case $IMAGE in
    */*) compose pull || stop "couldn't download $IMAGE" ;;     # one built here has no / in it
esac
# The older one can't always replace a container, so that makes a new one.
[ "$COMPOSE" != docker-compose ] || compose down
compose up -d

say
say "Reading the discs..."
tries=0
until mounted "$SONGS/CDs" && ls "$SONGS/CDs" >/dev/null 2>&1; do
    tries=$((tries + 1))
    if [ "$(docker container inspect -f '{{ .State.Status }}' discfs)" != running ]; then
        docker logs --tail 20 discfs >&2
        stop "discfs didn't start. Its log is above"
    fi
    if [ $tries -ge 120 ]; then
        say "It's still busy. See how it's doing with: sudo docker logs discfs"
        exit 0
    fi
    sleep 1
done
docker logs --tail 1 discfs 2>&1 | sed 's/^/  /'

say
say "discfs is running. The songs are in $SONGS/CDs"
say "  - Make a Music library of that folder in Plex or Jellyfin. If that runs in a"
say "    container, give it: -v \"$SONGS:/music:rslave\""
say "  - To update discfs, download this script again and run it."
say "  - To remove it: sudo sh install.sh --uninstall --state \"$STATE\""
if [ "${where%% *}" != shared ]; then
    say
    say "One thing is left for you. After a restart of this server, discfs only starts if"
    say "this runs as root at every boot:"
    say
    say "  mount --make-shared \"$disk\"; docker start discfs"
    say
    say "On a Synology: Control Panel > Task Scheduler > Create > Triggered Task."
fi
