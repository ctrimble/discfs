"""Reads what's on a CD ripped to one FLAC file: the cue sheet, the tags and
the cover, all from the start of the file. Never writes to it."""

from __future__ import annotations

import re
from pathlib import Path
from typing import BinaryIO

RATE, CHANNELS, BITS = 44100, 2, 16
SAMPLES_PER_CUE_FRAME = RATE // 75

STREAMINFO, COMMENTS, PICTURE = 0, 4, 6
FRONT_COVER = 3
MAX_TAGS = 4 * 1024 * 1024

CUE_LINE = re.compile(r'^\s*(TITLE|PERFORMER|SONGWRITER|ISRC|TRACK|INDEX)\s+(?:"(.*)"|(.*?))\s*$', re.I)
CUE_INDEX = re.compile(r"^01\s+(\d+):(\d\d):(\d\d)$")
IN_NAME = re.compile(r"\s*[(\[](?:disc|cd) (\d+)[)\]]\s*$", re.I)


class NotADisc(ValueError):
    pass


def parse_cue(text: str) -> dict:
    """{"title", "artist", "songs": [{"title", "artist", "composer", "isrc",
    "start"}], "end"}, in samples. "end" is where a data track starts, or None."""
    disc: dict = {"title": "", "artist": "", "songs": [], "end": None}
    names = {"TITLE": "title", "PERFORMER": "artist", "SONGWRITER": "composer", "ISRC": "isrc"}
    song: dict | None = None
    for line in text.splitlines():
        m = CUE_LINE.match(line)
        if not m:
            continue
        word, value = m[1].upper(), (m[2] if m[2] is not None else m[3]).strip()
        if word == "TRACK":
            song = {"title": "", "artist": "", "composer": "", "isrc": "", "start": None,
                    "audio": value.upper().endswith("AUDIO")}
            disc["songs"].append(song)
        elif word == "INDEX":
            at = CUE_INDEX.match(value)
            if song is not None and at:
                minutes, seconds, frames = map(int, at.groups())
                song["start"] = ((minutes * 60 + seconds) * 75 + frames) * SAMPLES_PER_CUE_FRAME
        elif song is not None:
            song[names[word]] = value
        elif names[word] in disc:
            disc[names[word]] = value
    songs = [s for s in disc["songs"] if s["start"] is not None]
    disc["end"] = next((s["start"] for s in songs if not s["audio"]), None)
    disc["songs"] = [{k: v for k, v in s.items() if k != "audio"} for s in songs if s["audio"]]
    return disc


def parse_comments(block: bytes) -> dict[str, str]:
    """Tags by upper-case name. Of a repeated one, the first."""
    def number(at: int) -> int:
        return int.from_bytes(block[at:at + 4], "little")

    tags: dict[str, str] = {}
    at = 4 + number(0)
    count = number(at)
    at += 4
    for _ in range(count):
        size = number(at)
        if at + 4 + size > len(block):
            break
        name, _, value = block[at + 4:at + 4 + size].decode("utf-8", "replace").partition("=")
        tags.setdefault(name.upper(), value.strip())
        at += 4 + size
    return tags


def _picture(f: BinaryIO, at: int, size: int) -> dict | None:
    """Where a picture block is, and the image inside it."""
    f.seek(at)
    head = f.read(min(size, 4096))

    def number(i: int) -> int:
        return int.from_bytes(head[i:i + 4], "big")

    i = 8 + number(4)
    i += 4 + number(i) + 16
    length = number(i)
    image = head[i + 4:i + 12]
    kind = "jpg" if image[:3] == b"\xff\xd8\xff" else "png" if image == b"\x89PNG\r\n\x1a\n" else ""
    if not kind or i + 4 + length > size:
        return None
    return {"block": [at, size], "image": [at + i + 4, length], "kind": kind, "front": number(0) == FRONT_COVER}


def _fits(cue: dict, samples: int) -> bool:
    """Whether a cue sheet from elsewhere can be about a rip this long."""
    starts = [s["start"] for s in cue["songs"]]
    return starts == sorted(set(starts)) and starts[-1] < samples and (cue["end"] or samples) > starts[-1]


def read_disc(path: Path, sheet: dict | None = None, sheet_first: bool = False) -> dict:
    """What a file says about itself, ready to be saved as JSON. Raises
    NotADisc for anything but a CD-quality FLAC file.

    `sheet` is what a .cue file says about it. The cue sheet in the rip's own
    tag comes before that, unless `sheet_first`. "cue" in the answer is the one
    that was used, "tag" or "file", and "tagged" is whether there's one inside."""
    tags: dict[str, str] = {}
    picture = None
    info = b""
    with open(path, "rb") as f:
        if f.read(4) != b"fLaC":
            raise NotADisc("not a FLAC file")
        while True:
            head = f.read(4)
            if len(head) < 4:
                raise NotADisc("the file ends early")
            kind, size = head[0] & 0x7F, int.from_bytes(head[1:], "big")
            at = f.tell()
            if kind == STREAMINFO:
                info = f.read(size)
            elif kind == COMMENTS and size <= MAX_TAGS:
                tags = parse_comments(f.read(size))
            elif kind == PICTURE:
                found = _picture(f, at, size)
                if found and (picture is None or found["front"] and not picture["front"]):
                    picture = found
            if head[0] & 0x80:
                break
            f.seek(at + size)
    if len(info) != 34:
        raise NotADisc("no stream details")
    packed = int.from_bytes(info[10:18], "big")
    rate, channels, bits = packed >> 44, (packed >> 41 & 7) + 1, (packed >> 36 & 31) + 1
    samples = packed & (1 << 36) - 1
    if (rate, channels, bits) != (RATE, CHANNELS, BITS) or not samples:
        raise NotADisc(f"not CD audio ({rate} Hz, {channels} channels, {bits} bits)")

    cue = parse_cue(tags.pop("CUESHEET", ""))
    tagged = bool(cue["songs"])
    used = "tag" if tagged else ""
    if sheet and (sheet_first or not tagged) and _fits(sheet, samples):
        cue, used = sheet, "file"
    end = min(cue["end"] or samples, samples)
    songs = [s for s in cue["songs"] if s["start"] < end]
    if any(a["start"] >= b["start"] for a, b in zip(songs, songs[1:])):
        raise NotADisc("the cue sheet's times are out of order")
    numbered = IN_NAME.search(path.stem)
    artist, dash, album = IN_NAME.sub("", path.stem).partition(" - ")
    if not dash:
        artist, album = "", artist
    if not songs:
        songs = [{"title": tags.get("TITLE", ""), "artist": "", "composer": "", "isrc": "", "start": 0}]
    # Whatever comes before the first song belongs to it, so nothing is lost.
    starts = [0] + [s["start"] for s in songs[1:]] + [end]
    for i, s in enumerate(songs):
        s["start"], s["end"] = starts[i], starts[i + 1]
    number = re.match(r"\d+", tags.get("DISCNUMBER", ""))
    return {
        "artist": tags.get("ALBUMARTIST") or cue["artist"] or tags.get("ARTIST") or artist or "Unknown Artist",
        "album": tags.get("ALBUM") or cue["title"] or album or "Unknown Album",
        "disc": int(number[0]) if number else int(numbered[1]) if numbered else 0,
        "samples": end,
        "songs": songs,
        "tags": {k: v for k, v in tags.items() if v and "\n" not in v and len(v) < 1000},
        "picture": picture,
        "cue": used,
        "tagged": tagged,
    }
