"""Finds the discs in a folder, and remembers what's on them."""

from __future__ import annotations

import fnmatch
import json
import logging
import os
import time
import tomllib
from pathlib import Path

from .cues import CueFile, CueFolder
from .discs import NotADisc, read_disc
from .layout import Tree, apply_fix, build

log = logging.getLogger(__name__)

VERSION = 2            # of the saved index; a new one reads every disc again
SETTLED = 120          # seconds since a file changed, for a rip to be finished


class Library:
    def __init__(self, source: Path, index: Path | None = None, fixes: Path | None = None,
                 only: list[str] | None = None, preferred_cue: str = "tag") -> None:
        self.source = source
        self.index = index
        self.fixes = fixes
        self.only = only or []
        self.preferred_cue = preferred_cue    # "tag" or "file", for rips that have both
        self.tree = Tree()
        self.discs: dict[str, dict] = {}
        self.skipped: dict[str, str] = {}
        self.unused: dict[str, str] = {}      # .cue files that don't fit, by rip
        self.waiting: list[str] = []          # rips that changed just now
        # By path: {"stat": [size, mtime], "disc" or "error", "sheet"}. The last is
        # the .cue file it was read with, [name, size, mtime], or None.
        self._known: dict[str, dict] = {}
        self._cues: dict[str, tuple[list, CueFile | None]] = {}    # by path, as last read
        self._seen: dict[str, list] = {}      # what the last look found
        self._built_from: object = None
        if index:
            try:
                saved = json.loads(index.read_text())
                if saved["version"] == VERSION:
                    self._known = saved["files"]
            except FileNotFoundError:
                pass
            except (OSError, ValueError, KeyError, TypeError) as e:
                log.warning("reading every disc again, since the index can't be used: %s", e)

    def _files(self) -> tuple[dict[str, list], dict[str, dict[str, list]]]:
        """The rips by path, and the .cue files by folder and name. Of each, its
        size and date."""
        found: dict[str, list] = {}
        cues: dict[str, dict[str, list]] = {}

        def failed(e: OSError) -> None:
            raise e
        for folder, folders, names in os.walk(self.source, onerror=failed):
            folders[:] = [f for f in folders if not f.startswith((".", "@", "#"))]
            for name in names:
                path = os.path.join(folder, name)
                below = os.path.relpath(path, self.source)
                if name.startswith("."):
                    continue
                if name.lower().endswith(".cue"):
                    try:
                        stat = os.stat(path)
                    except OSError:
                        continue
                    cues.setdefault(os.path.dirname(below), {})[name] = [stat.st_size, stat.st_mtime]
                    continue
                if not name.lower().endswith(".flac"):
                    continue
                if self.only and not any(fnmatch.fnmatch(below.casefold(), o.casefold()) for o in self.only):
                    continue
                stat = os.stat(path)
                found[below] = [stat.st_size, stat.st_mtime]
        return found, cues

    def _settled(self, path: str, stat: list) -> bool:
        return self._seen.get(path) == stat or stat[1] <= time.time() - SETTLED

    def _cue(self, path: str, stat: list) -> CueFile | None:
        """A .cue file, read again only if it changed."""
        old = self._cues.get(path)
        if old is None or old[0] != stat:
            try:
                old = (stat, CueFile.read(self.source / path))
            except OSError as e:
                log.warning("couldn't read %s: %s", path, e)
                old = (stat, None)
            self._cues[path] = old
        return old[1]

    def _cue_folder(self, folder: str, cues: dict[str, list]) -> CueFolder:
        read = {name: self._cue(os.path.join(folder, name), stat) for name, stat in cues.items()}
        return CueFolder({name: cue for name, cue in read.items() if cue},
                         {name for name, stat in cues.items() if not self._settled(os.path.join(folder, name), stat)})

    def _fixes(self) -> dict[str, dict]:
        if not self.fixes:
            return {}
        try:
            return tomllib.loads(self.fixes.read_text())
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            log.error("not using %s: %s", self.fixes, e)
            return {}

    def scan(self) -> bool:
        """Looks for new, changed and removed discs. True if anything did."""
        files, cues = self._files()
        if not files and self.discs:
            # The drive is more likely gone than every disc in the house.
            log.warning("no discs in %s; keeping the ones from before", self.source)
            return False
        known, changed = {}, False
        folders: dict[str, CueFolder] = {}
        self.waiting = []
        for path, stat in files.items():
            entry = self._known.get(path)
            if entry is not None and entry["stat"] != stat:
                entry = None
            if entry is None and not self._settled(path, stat):
                self.waiting.append(path)   # maybe still being copied; look again next time
                continue
            sheet = said = None
            # A cue sheet inside the rip settles it, unless .cue files come first.
            if self.preferred_cue == "file" or entry is None or "disc" in entry and not entry["disc"]["tagged"]:
                folder, rip = os.path.split(path)
                if folder not in folders:
                    folders[folder] = self._cue_folder(folder, cues.get(folder, {}))
                if folders[folder].is_fresh(rip):
                    if entry is None:
                        self.waiting.append(path)
                    else:
                        known[path] = entry     # as it was, until the .cue file is finished
                    continue
                name = folders[folder].find(rip)
                if name:
                    sheet, said = [name, *cues[folder][name]], folders[folder].cues[name].sheet(rip)
            if entry is None or entry["sheet"] != sheet:
                try:
                    disc = read_disc(self.source / path, said, self.preferred_cue == "file")
                    if disc["tagged"] and self.preferred_cue == "tag":
                        sheet = None
                    entry = {"stat": stat, "disc": disc, "sheet": sheet}
                except NotADisc as e:
                    entry = {"stat": stat, "error": str(e), "sheet": sheet if self.preferred_cue == "file" else None}
                except OSError as e:
                    log.warning("couldn't read %s: %s", path, e)
                    continue
                changed = True
            known[path] = entry
        self._seen = {**files, **{os.path.join(f, n): s for f, names in cues.items() for n, s in names.items()}}
        self._cues = {p: c for p, c in self._cues.items() if p in self._seen}
        changed = changed or known.keys() != self._known.keys()
        if not self.only:
            self._known = known
            if changed:
                self._save()
        else:
            self._known.update(known)
        fixes = self._fixes()
        if self._built_from == (known, fixes):
            return False
        self._built_from = (known, fixes)
        self.skipped = {p: e["error"] for p, e in known.items() if "error" in e}
        self.unused = {}
        discs = {}
        for path, entry in known.items():
            if "disc" in entry:
                disc = {**entry["disc"], "mtime": entry["stat"][1]}
                if disc["cue"] == "file":      # so servers read the tags again when it changes
                    disc["mtime"] = max(disc["mtime"], entry["sheet"][2])
                elif entry["sheet"]:
                    self.unused[path] = entry["sheet"][0]
                fix = fixes.get(path) or fixes.get(os.path.basename(path))
                try:
                    discs[path] = apply_fix(disc, fix) if fix else disc
                except (TypeError, AttributeError) as e:
                    log.error("the fix for %s doesn't work: %s", path, e)
                    discs[path] = disc
        self.discs = discs
        tree = build(discs, str(self.source))
        tree.date_folders(self.tree, time.time())
        self.tree = tree
        log.info("%d discs, %d files; skipped %d", len(discs), len(self.tree.files), len(self.skipped))
        for path, why in self.skipped.items():
            log.info("skipped %s: %s", path, why)
        for path, cue in self.unused.items():
            log.info("not using %s for %s: its times don't fit", cue, path)
        return True

    def _save(self) -> None:
        if not self.index:
            return
        try:
            new = self.index.with_suffix(".new")
            new.write_text(json.dumps({"version": VERSION, "files": self._known}))
            new.replace(self.index)
        except OSError as e:
            log.warning("couldn't save the index: %s", e)
