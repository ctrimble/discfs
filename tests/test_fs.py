"""The virtual folder's answers, without FUSE itself."""

import errno
import os
import stat
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

try:
    import mfusepy
except (ImportError, OSError):     # not here, or no libfuse
    mfusepy = types.ModuleType("mfusepy")
    mfusepy.Operations = object
    mfusepy.FuseOSError = type("FuseOSError", (OSError,), {
        "__init__": lambda self, number: OSError.__init__(self, number, os.strerror(number))})
    sys.modules["mfusepy"] = mfusepy

from discfs import __main__ as main
from discfs.fs import DiscFS
from discfs.library import Library
from tests.test_discfs import JPEG, make_disc, read_all


class Folder(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        make_disc(Path(d.name) / "First Album.flac", ["One", "Two"])
        library = Library(Path(d.name))
        library.scan()
        self.fs = DiscFS(library)
        self.song = "/Example Band/First Album/02 - Two.flac"

    def fails(self, number, call, *args):
        with self.assertRaises(OSError) as got:
            call(*args)
        self.assertEqual(got.exception.errno, number)

    def test_looking_around(self):
        self.assertEqual(self.fs.readdir("/", 0), [".", "..", "Example Band"])
        self.assertTrue(stat.S_ISDIR(self.fs.getattr("/Example Band/First Album")["st_mode"]))
        about = self.fs.getattr(self.song)
        self.assertGreater(about["st_mtime"], 0)
        self.assertEqual(self.fs.getattr("/")["st_mtime"], about["st_mtime"])
        self.assertEqual(about["st_mode"], stat.S_IFREG | 0o444)
        self.assertEqual(about["st_size"], len(read_all(self.fs.library.tree.files[self.song])))
        for path in ("/nope", "/Example Band/First Album/03 - x.flac", "/@eaDir"):
            self.fails(errno.ENOENT, self.fs.getattr, path)
        self.fails(errno.ENOENT, self.fs.readdir, "/nope", 0)

    def test_reading(self):
        whole = read_all(self.fs.library.tree.files[self.song])
        a, b = self.fs.open(self.song, os.O_RDONLY), self.fs.open(self.song, os.O_RDONLY)
        self.assertNotEqual(a, b)
        self.assertTrue(self.fs.read(self.song, 131072, 900000, a) == whole[900000:900000 + 131072])
        self.assertTrue(self.fs.read(self.song, 4096, 0, b) == whole[:4096])
        self.assertEqual(self.fs.read(self.song, 4096, len(whole), b), b"")
        reader = self.fs._open[a]
        self.fs.release(self.song, a)
        self.fs.release(self.song, b)
        self.assertIsNone(reader._decoder)
        self.assertEqual(self.fs._open, {})
        self.fails(errno.EBADF, self.fs.read, self.song, 1, 0, a)

    def test_tags_are_read_without_the_audio(self):
        # What a library scan mostly does. It shouldn't start flac at all.
        size = self.fs.library.tree.files[self.song].header_size
        handle = self.fs.open(self.song, os.O_RDONLY)
        self.assertEqual(self.fs.read(self.song, 4096, 0, handle)[:4], b"fLaC")
        self.fs.read(self.song, size - 4096, 4096, handle)
        self.assertIsNone(self.fs._open[handle]._decoder)
        self.fs.release(self.song, handle)

    def test_cover_and_no_writing(self):
        path = "/Example Band/First Album/cover.jpg"
        handle = self.fs.open(path, os.O_RDONLY)
        self.assertEqual(self.fs.read(path, 1 << 20, 0, handle), JPEG)
        self.assertEqual(self.fs.read(path, 100, len(JPEG) - 10, handle), JPEG[-10:])
        self.fails(errno.EROFS, self.fs.open, path, os.O_RDWR)

    def test_a_lost_disc_is_an_error_not_silence(self):
        file = self.fs.library.tree.files[self.song]
        os.unlink(file.source)
        handle = self.fs.open(self.song, os.O_RDONLY)
        with self.assertRaises(OSError):
            self.fs.read(self.song, 4096, file.header_size + 10, handle)
        self.fs.release(self.song, handle)


class Starting(unittest.TestCase):
    def test_clears_what_a_killed_one_left(self):
        look = os.lstat

        def lstat(path, **more):
            if run.call_count < 2:
                raise OSError(errno.ENOTCONN, "Transport endpoint is not connected")
            return look(path, **more)
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(main.subprocess, "run") as run, mock.patch.object(main.os, "lstat", lstat):
                main.clear(Path(d))
        self.assertEqual([c.args[0] for c in run.call_args_list], [["umount", "-l", d]] * 2)

    def test_leaves_a_plain_folder_alone(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(main.subprocess, "run") as run:
            main.clear(Path(d))
            main.clear(Path(d, "not there"))
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
