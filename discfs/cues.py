"""Reads .cue files, and finds the one that belongs to a rip."""

from __future__ import annotations

import codecs
import re
import unicodedata
from collections import defaultdict
from pathlib import Path, PurePosixPath

from .discs import parse_cue

MAX_SIZE = 1024 * 1024
FILE_LINE = re.compile(r'^\s*FILE\s+(?:"(.*)"|(.*?))(?:\s+\w+)?\s*$', re.I)
TRACK_LINE = re.compile(r"^\s*TRACK\s", re.I)
INDEX_LINE = re.compile(r"^\s*INDEX\s+01\s", re.I)


def decode(data: bytes) -> str:
    """Older programs write the text in Windows' own encoding, and say nothing
    about it. Text like that is almost never valid UTF-8 by accident."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def stem(name: str) -> str:
    """A name to compare by: no folder and no extension. Macs may spell an é in
    a file's name as two characters, so both ways count as the same."""
    name = PurePosixPath(name.replace("\\", "/")).name
    return unicodedata.normalize("NFC", re.sub(r"\.\w{1,5}$", "", name)).casefold()


class CueFile:
    """What a .cue file says, for each of the audio files it's about."""

    def __init__(self, text: str) -> None:
        head: list[str] = []
        self.parts: dict[str, list[list[str]]] = {}    # by file: its tracks, as lines
        file = ""
        track: list[str] | None = None
        for line in text.splitlines():
            m = FILE_LINE.match(line)
            if m:
                file = stem(m[1] if m[1] is not None else m[2])
            elif TRACK_LINE.match(line):
                track = [line]
            elif track is None:
                head.append(line)
            else:
                track.append(line)
                # A track is in the file where it starts. Its gap can be at the
                # end of the file before, with a FILE line in the middle.
                if INDEX_LINE.match(line):
                    tracks = self.parts.setdefault(file, [])
                    if not any(t is track for t in tracks):
                        tracks.append(track)
        self._head = head
        self._sheets: dict[str, dict | None] = {}

    @classmethod
    def read(cls, path: Path) -> CueFile:
        with open(path, "rb") as f:
            return cls(decode(f.read(MAX_SIZE)))

    def sheet(self, rip: str) -> dict | None:
        """The songs in this rip, as parse_cue gives them. None if this is about
        other files, such as a folder with one file per song.

        The FILE lines often say .wav, from before the audio was compressed. If
        there's only one, its name doesn't matter: the file may have a new one."""
        if stem(rip) not in self._sheets:
            self._sheets[stem(rip)] = self._sheet(stem(rip))
        return self._sheets[stem(rip)]

    def _sheet(self, file: str) -> dict | None:
        if len(self.parts) == 1:
            tracks = next(iter(self.parts.values()))
        else:
            tracks = self.parts.get(file, [])
            if len(tracks) < 2:
                return None
        cue = parse_cue("\n".join(self._head + [line for t in tracks for line in t]))
        return cue if cue["songs"] else None


class CueFolder:
    """The .cue files in one folder. `fresh` are the ones that changed just now,
    and may not be finished."""

    def __init__(self, cues: dict[str, CueFile], fresh: set[str]) -> None:
        self.cues = cues
        self.fresh = fresh
        self._by_name: dict[str, list[str]] = defaultdict(list)
        self._by_file: dict[str, list[str]] = defaultdict(list)
        for name in sorted(cues):
            self._by_name[stem(name)].append(name)
            for file in cues[name].parts:
                self._by_file[file].append(name)

    def find(self, rip: str) -> str | None:
        """The .cue file for a rip: one with the rip's name, or else the only
        one with a FILE line about it."""
        for name in self._same(rip):
            if self.cues[name].sheet(rip):
                return name
        others = [n for n in self._by_file.get(stem(rip), []) if self.cues[n].sheet(rip)]
        return others[0] if len(others) == 1 else None

    def is_fresh(self, rip: str) -> bool:
        """Whether one that could be about this rip changed just now."""
        return not self.fresh.isdisjoint(self._same(rip) + self._by_file.get(stem(rip), []))

    def _same(self, rip: str) -> list[str]:
        """disc.cue and disc.flac.cue, for disc.flac"""
        return self._by_name.get(stem(rip), []) + self._by_name.get(stem(rip + ".cue"), [])
