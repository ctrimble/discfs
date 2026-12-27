"""Finds the discs in a folder, and remembers what's on them."""

from __future__ import annotations

import fnmatch
import json
import logging
import os
import time
import tomllib
from pathlib import Path

from .discs import NotADisc, read_disc
from .layout import Tree, apply_fix, build

log = logging.getLogger(__name__)

VERSION = 1            # of the saved index; a new one reads every disc again
SETTLED = 120          # seconds since a file changed, for a rip to be finished


class Library:
    def __init__(self, source: Path, index: Path | None = None, fixes: Path | None = None,
                 only: list[str] | None = None) -> None:
        self.source = source
        self.index = index
        self.fixes = fixes
        self.only = only or []
        self.tree = Tree()
        self.discs: dict[str, dict] = {}
        self.skipped: dict[str, str] = {}
        self._known: dict[str, dict] = {}     # by path: {"stat": [size, mtime], "disc" or "error"}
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

    def _files(self) -> dict[str, list]:
        found = {}

        def failed(e: OSError) -> None:
            raise e
        for folder, folders, names in os.walk(self.source, onerror=failed):
            folders[:] = [f for f in folders if not f.startswith((".", "@", "#"))]
            for name in names:
                path = os.path.join(folder, name)
                below = os.path.relpath(path, self.source)
                if name.startswith(".") or not name.lower().endswith(".flac"):
                    continue
                if self.only and not any(fnmatch.fnmatch(below.casefold(), o.casefold()) for o in self.only):
                    continue
                stat = os.stat(path)
                found[below] = [stat.st_size, stat.st_mtime]
        return found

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
        files = self._files()
        if not files and self.discs:
            # The drive is more likely gone than every disc in the house.
            log.warning("no discs in %s; keeping the ones from before", self.source)
            return False
        known, changed = {}, False
        for path, stat in files.items():
            entry = self._known.get(path)
            if entry is None or entry["stat"] != stat:
                if self._seen.get(path) != stat and stat[1] > time.time() - SETTLED:
                    continue   # maybe still being copied; look again next time
                try:
                    entry = {"stat": stat, "disc": read_disc(self.source / path)}
                except NotADisc as e:
                    entry = {"stat": stat, "error": str(e)}
                except OSError as e:
                    log.warning("couldn't read %s: %s", path, e)
                    continue
                changed = True
            known[path] = entry
        self._seen = files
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
        discs = {}
        for path, entry in known.items():
            if "disc" in entry:
                disc = {**entry["disc"], "mtime": entry["stat"][1]}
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
