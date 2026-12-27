"""The virtual folder. Read-only: nothing here can change a disc."""

from __future__ import annotations

import errno
import itertools
import logging
import os
import stat
import threading

import mfusepy

from .layout import Cover
from .library import Library
from .song import ChunkCache, Reader

log = logging.getLogger(__name__)


class DiscFS(mfusepy.Operations):
    use_ns = True

    def __init__(self, library: Library, every: float = 60.0) -> None:
        self.library = library
        self.every = every
        self._cache = ChunkCache()
        self._open: dict[int, Reader | Cover] = {}
        self._handles = itertools.count(1)
        self._stop = threading.Event()

    def init(self, path: str) -> None:
        threading.Thread(target=self._watch, name="scan", daemon=True).start()

    def destroy(self, path: str) -> None:
        self._stop.set()

    def _watch(self) -> None:
        while not self._stop.wait(self.every):
            try:
                self.library.scan()
            except Exception:   # keep showing what we have
                log.exception("couldn't look for new discs")

    def getattr(self, path: str, fh: int | None = None) -> dict:
        tree = self.library.tree
        if path in tree.folders:
            when = int(tree.changed.get(path, 0) * 1e9)
            return {"st_mode": stat.S_IFDIR | 0o555, "st_nlink": 2,
                    "st_mtime": when, "st_ctime": when, "st_atime": when}
        file = tree.files.get(path)
        if file is None:
            raise mfusepy.FuseOSError(errno.ENOENT)
        when = int(file.mtime * 1e9)
        return {"st_mode": stat.S_IFREG | 0o444, "st_nlink": 1, "st_size": file.size,
                "st_blocks": -(-file.size // 512), "st_mtime": when, "st_ctime": when, "st_atime": when}

    def readdir(self, path: str, fh: int):
        names = self.library.tree.folders.get(path)
        if names is None:
            raise mfusepy.FuseOSError(errno.ENOENT)
        return [".", "..", *names]

    def open(self, path: str, flags: int) -> int:
        if flags & (os.O_WRONLY | os.O_RDWR):
            raise mfusepy.FuseOSError(errno.EROFS)
        file = self.library.tree.files.get(path)
        if file is None:
            raise mfusepy.FuseOSError(errno.ENOENT)
        handle = next(self._handles)
        self._open[handle] = file if isinstance(file, Cover) else Reader(file, self._cache)
        return handle

    def read(self, path: str, size: int, offset: int, fh: int) -> bytes:
        file = self._open.get(fh)
        if file is None:
            raise mfusepy.FuseOSError(errno.EBADF)
        try:
            if isinstance(file, Reader):
                return file.read(offset, size)
            with open(file.source, "rb") as f:
                f.seek(file.offset + offset)
                return f.read(max(0, min(size, file.size - offset)))
        except OSError as e:
            log.warning("%s: %s", path, e)
            raise mfusepy.FuseOSError(e.errno or errno.EIO) from None

    def release(self, path: str, fh: int) -> int:
        file = self._open.pop(fh, None)
        if isinstance(file, Reader):
            file.close()
        return 0
