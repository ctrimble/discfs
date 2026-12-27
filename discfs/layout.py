"""Decides which folders and songs the discs turn into:

    Artist/Album/cover.jpg
    Artist/Album/01 - Song.flac
    Artist/Album of two discs/201 - First song of the second.flac
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field

from .song import Song

# Set for each song here, or only true of the disc as a whole.
NOT_COPIED = {"TITLE", "ARTIST", "ALBUM", "ALBUMARTIST", "TRACKNUMBER", "TRACKTOTAL", "TOTALTRACKS",
              "DISCNUMBER", "DISCTOTAL", "TOTALDISCS", "ENCODER", "ISRC", "COMPOSER", "COMMENT",
              "REPLAYGAIN_TRACK_GAIN", "REPLAYGAIN_TRACK_PEAK"}


@dataclass(frozen=True)
class Cover:
    source: str
    offset: int
    size: int
    mtime: float


@dataclass
class Tree:
    folders: dict[str, list[str]] = field(default_factory=lambda: {"/": []})
    files: dict[str, Song | Cover] = field(default_factory=dict)
    changed: dict[str, float] = field(default_factory=dict)     # folders

    def add(self, folder: list[str], name: str, file: Song | Cover) -> None:
        at = "/"
        for part in folder:
            if part not in self.folders[at]:
                self.folders[at].append(part)
            at = at.rstrip("/") + "/" + part
            self.folders.setdefault(at, [])
        self.folders[at].append(name)
        self.files[f"{at}/{name}"] = file

    def date_folders(self, before: Tree, now: float) -> None:
        """Servers look at a folder's date to see if it's worth scanning. So a
        folder is as new as the newest thing in it, or changes now if its
        contents aren't what they were."""
        newest: dict[str, float] = dict.fromkeys(self.folders, 0.0)
        for path, file in self.files.items():
            at = path
            while at != "/":
                at = at.rpartition("/")[0] or "/"
                newest[at] = max(newest[at], file.mtime)
        for at, names in self.folders.items():
            old = before.folders.get(at)
            if old is None or not before.changed:
                self.changed[at] = newest[at]
            elif set(old) != set(names):
                self.changed[at] = now
            else:
                self.changed[at] = max(newest[at], before.changed[at])


def clean(name: str) -> str:
    """A name that's safe for a file, also on a Windows or Mac share."""
    name = unicodedata.normalize("NFC", name)
    name = re.sub(r"\s*:\s+", " - ", name).replace("/", "-").replace("\\", "-").replace('"', "'")
    name = re.sub(r"[\x00-\x1f\x7f<>:|?*]", "", name)
    name = re.sub(r"\s+", " ", name).strip()
    while len(name.encode()) > 180:
        name = name[:-1]
    name = name.rstrip(" .")
    return re.sub(r"^\.+", lambda m: "_" * len(m[0]), name) or "_"


def apply_fix(disc: dict, fix: dict) -> dict:
    """The disc with the names from the fixes file."""
    disc = {**disc, "tags": dict(disc["tags"]), "songs": [dict(s) for s in disc["songs"]]}
    old = disc["artist"]
    for key in ("artist", "album", "disc"):
        if key in fix:
            disc[key] = fix[key]
    if "year" in fix:
        disc["tags"]["DATE"] = str(fix["year"])
    if "musicbrainz" in fix:
        disc["tags"]["MUSICBRAINZ_ALBUMID"] = fix["musicbrainz"]
    for s in disc["songs"]:
        if "artist" in fix and s["artist"] in ("", old):
            s["artist"] = fix["artist"]
    for s, title in zip(disc["songs"], fix.get("songs", [])):
        s["title"] = title
    return disc


def find_sets(discs: dict[str, dict]) -> dict[str, str]:
    """The name of the set, for each disc that is part of one. First by the
    same name, then by the same name before a subtitle, as in
    "Long Album - Morning"."""
    sets: dict[str, str] = {}
    for name in (lambda d: d["album"], lambda d: d["album"].rsplit(" - ", 1)[0]):
        groups = defaultdict(list)
        for path, d in discs.items():
            if path not in sets and d["disc"]:
                groups[(d["artist"].casefold(), name(d).casefold())].append(path)
        for paths in groups.values():
            numbers = {discs[p]["disc"] for p in paths}
            if len(paths) > 1 and len(numbers) == len(paths):
                sets.update({p: name(discs[p]) for p in paths})
    return sets


def build(discs: dict[str, dict], root: str = "") -> Tree:
    """`discs` by path below `root`, as read_disc gives them, each with an
    "mtime" as well."""
    tree = Tree()
    sets = find_sets(discs)
    totals: dict[tuple, int] = defaultdict(int)
    for path, album in sets.items():
        key = (discs[path]["artist"].casefold(), album.casefold())
        totals[key] = max(totals[key], discs[path]["disc"])
    artists: dict[str, str] = {}     # one folder for "EXAMPLE BAND" and "Example Band"
    taken: dict[tuple, str] = {}     # album folders, and the disc or set in each
    for path in sorted(discs):
        d = discs[path]
        album = sets.get(path) or d["album"]
        key = (d["artist"].casefold(), album.casefold())
        artist = artists.setdefault(clean(d["artist"]).casefold(), clean(d["artist"]))
        folder, n = clean(album), 2
        owner = repr(key) if path in sets else path
        while taken.setdefault((artist, folder.casefold()), owner) != owner:
            folder, n = f"{clean(album)} ({n})", n + 1
        if path in sets:   # the same spelling for every disc
            folder = next((f for f in tree.folders.get(f"/{artist}", []) if f.casefold() == folder.casefold()), folder)
        source = f"{root}/{path}" if root else path
        shared = {k: v for k, v in d["tags"].items() if k not in NOT_COPIED}
        picture = d["picture"]
        prefix = str(d["disc"]) if path in sets or d["disc"] > 1 else ""
        for i, s in enumerate(d["songs"], 1):
            title = s["title"] or (album if len(d["songs"]) == 1 else f"Track {i}")
            tags = {
                "TITLE": title, "ARTIST": s["artist"] or d["artist"],
                "ALBUM": album, "ALBUMARTIST": d["artist"],
                "TRACKNUMBER": str(i), "TRACKTOTAL": str(len(d["songs"])),
                "DISCNUMBER": str(d["disc"] or ""), "DISCTOTAL": str(totals.get(key, "") if path in sets else ""),
                "DISCSUBTITLE": d["album"][len(album):].removeprefix(" - "),
                "COMPOSER": s["composer"], "ISRC": s["isrc"], **shared}
            tree.add([artist, folder], f"{prefix}{i:02d} - {clean(title)}.flac", Song(
                source=source, first=s["start"], samples=s["end"] - s["start"],
                tags=tuple((k, v) for k, v in tags.items() if v),
                picture=tuple(picture["block"]) if picture else None, mtime=d["mtime"]))
        cover = f"cover.{picture['kind']}" if picture else ""
        if cover and not any(f.startswith("cover.") for f in tree.folders[f"/{artist}/{folder}"]):
            tree.add([artist, folder], cover, Cover(source, *picture["image"], d["mtime"]))
    return tree
