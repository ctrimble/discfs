"""Command line: show the folders, check the audio, or mount."""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import subprocess
import sys
from pathlib import Path

from . import __version__
from .library import Library
from .song import ChunkCache, Reader, Song

RAW = ["--force-raw-format", "--endian=big", "--sign=signed"]


def show(library: Library) -> int:
    for path, names in library.tree.folders.items():
        songs = [n for n in names if f"{path}/{n}" in library.tree.files]
        if songs:
            print(path[1:])
            for name in songs:
                print(f"    {name}")
    for path, why in library.skipped.items():
        print(f"skipped {path}: {why}")
    for path in library.waiting:
        print(f"left out {path}: it or its .cue file changed in the last two minutes")
    for path, cue in library.unused.items():
        print(f"not using {cue} for {path}: its times don't fit")
    return 0


def check(library: Library) -> int:
    """Puts every disc's songs back together, and compares them with the disc."""
    songs: dict[str, list[Song]] = {}
    for file in library.tree.files.values():
        if isinstance(file, Song):
            songs.setdefault(file.source, []).append(file)
    bad = 0
    for source, parts in sorted(songs.items()):
        parts.sort(key=lambda s: s.first)
        end = parts[-1].first + parts[-1].samples
        disc = hashlib.file_digest(subprocess.Popen(
            ["flac", "-d", "-s", "-c", *RAW, f"--until={end}", "--", source],
            stdout=subprocess.PIPE).stdout, "sha256").hexdigest()
        joined = hashlib.sha256()
        problem = ""
        for song in parts:
            reader = Reader(song, ChunkCache(2))
            # Quiet, since it would warn that each song has no MD5 sum. Its
            # exit code still tells of a real problem.
            decoder = subprocess.Popen(["flac", "-d", "--totally-silent", "-c", *RAW, "-"],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            try:
                data = b"".join(iter(lambda at=iter(range(0, song.size, 1 << 20)):
                                     reader.read(next(at, song.size), 1 << 20), b""))
            finally:
                reader.close()
            if len(data) != song.size:
                problem = "a song has the wrong size"
            pcm, _ = decoder.communicate(data)
            if decoder.returncode:
                problem = "a song can't be played"
            joined.update(pcm)
        if not problem and joined.hexdigest() != disc:
            problem = "the audio differs"
        bad += bool(problem)
        print(f"{problem or 'same audio'}: {Path(source).name} ({len(parts)} songs)", flush=True)
    return 1 if bad else 0


def left_behind(where: Path) -> bool:
    """Whether something is mounted there. One whose program was killed can't
    be looked at, and is_mount() says no to that."""
    try:
        os.lstat(where)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return where.is_mount()


def clear(where: Path) -> None:
    for _ in range(5):       # there can be several, one over the other
        if not left_behind(where):
            return
        print(f"clearing an old mount from {where}", file=sys.stderr, flush=True)
        subprocess.run(["umount", "-l", str(where)], check=False)


def mount(library: Library, where: Path, every: float) -> int:
    from mfusepy import FUSE
    from .fs import DiscFS
    clear(where)
    where.mkdir(parents=True, exist_ok=True)
    FUSE(DiscFS(library, every), str(where), foreground=True, ro=True, allow_other=True,
         fsname="discfs", attr_timeout=30, entry_timeout=30)
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="discfs", description="Shows CDs ripped to one FLAC file each "
                                "as folders of songs. Only ever reads them.")
    p.add_argument("--version", action="version", version=f"discfs {__version__}")
    p.add_argument("command", choices=("list", "check", "mount"))
    p.add_argument("source", type=Path, help="the folder with the discs")
    p.add_argument("where", type=Path, nargs="?", help="where to mount")
    p.add_argument("--index", type=Path, help="file that remembers what's on the discs")
    p.add_argument("--fixes", type=Path, help="TOML file with corrected names")
    p.add_argument("--only", action="append", metavar="PATTERN", help='only these files, as in "Example Band*"')
    p.add_argument("--every", type=float, default=60.0, help="seconds between looks for new discs")
    p.add_argument("--preferred-cue", metavar="tag|file", default=os.environ.get("DISCFS_PREFERRED_CUE") or "tag",
                   help="for a rip with a cue sheet in its CUESHEET tag and a .cue file as well: "
                        "which one to use (tag)")
    args = p.parse_args()
    if args.preferred_cue not in ("tag", "file"):     # the default isn't checked by argparse
        p.error(f'--preferred-cue is "tag" or "file", not "{args.preferred_cue}"')
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stderr)
    library = Library(args.source, args.index, args.fixes, args.only, args.preferred_cue)
    try:
        library.scan()
    except OSError as e:
        print(f"discfs: can't read {args.source}: {e}", file=sys.stderr)
        return 1
    if args.command == "list":
        return show(library)
    if args.command == "check":
        return check(library)
    if args.where is None:
        p.error("mount needs a place to mount")
    return mount(library, args.where, args.every)


if __name__ == "__main__":
    sys.exit(main())
