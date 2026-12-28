"""Makes small whole-disc files with the real flac program, as XLD would."""

import os
import random
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

from discfs import cues, layout, song
from discfs.discs import NotADisc, parse_cue, read_disc
from discfs.library import Library
from discfs.song import BLOCK, CHUNK, ChunkCache, Reader, Song

JPEG = b"\xff\xd8\xff\xe0" + bytes(range(256)) * 20
RAW = ["--force-raw-format", "--endian=big", "--sign=signed"]


def cue(titles, album="First Album", artist="Example Band", step=None):
    """Songs of odd lengths, so they never start where a FLAC frame does."""
    lines = [f'TITLE "{album}"', f'PERFORMER "{artist}"', 'REM DATE "2001-11-20"', 'FILE "CDImage.wav" WAVE']
    at = 0
    for i, title in enumerate(titles, 1):
        lines += [f"  TRACK {i:02d} AUDIO", f'    TITLE "{title}"', f'    PERFORMER "{artist}"']
        if i > 1:
            lines.append(f"    INDEX 00 {(at - 20) // 4500:02d}:{(at - 20) // 75 % 60:02d}:{(at - 20) % 75:02d}")
        lines.append(f"    INDEX 01 {at // 4500:02d}:{at // 75 % 60:02d}:{at % 75:02d}")
        at += step or 75 * 7 + 13 * i
    return "\n".join(lines) + "\n", at


def make_disc(path, titles, album="First Album", artist="Example Band", cover=True, seed=1, **tags):
    text, length = cue(titles, album, artist)
    pcm = random.Random(seed).randbytes(length * 588 * 4 - 40)   # not a whole frame at the end
    with tempfile.TemporaryDirectory() as d:
        Path(d, "cue").write_text(text)
        Path(d, "cover.jpg").write_bytes(JPEG)
        args = [f"--tag={k}={v}" for k, v in {"ALBUM": album, "ALBUMARTIST": artist, "DATE": "2001", **tags}.items()]
        if cover:
            args.append(f"--picture=3|image/jpeg||500x500x24|{d}/cover.jpg")
        subprocess.run(["flac", "-s", "-0", "-f", *RAW, "--channels=2", "--bps=16", "--sample-rate=44100", *args,
                        f"--tag-from-file=CUESHEET={d}/cue", "-o", str(path), "-"], input=pcm, check=True)
    old = time.time() - 3600
    os.utime(path, (old, old))
    return pcm


def read_all(s, size=131072):
    reader = Reader(s, ChunkCache())
    try:
        return b"".join(reader.read(at, size) for at in range(0, s.size + size, size))
    finally:
        reader.close()


class Checksums(unittest.TestCase):
    def test_same_as_byte_by_byte(self):
        rnd = random.Random(2)
        for size in [1, 2, 3, 4, 5, 7, 16, 17, 1000, 16391, 16392, 16393]:
            data = rnd.randbytes(size)
            crc = 0
            for b in data:
                crc = (crc << 8 & 0xFFFF) ^ song._CRC16[crc >> 8 ^ b]
            self.assertEqual(song.crc16(data), crc, size)
        self.assertEqual(song.crc16(b"123456789"), 0xFEE8)   # the published check value
        self.assertEqual(song.crc8(b"123456789"), 0xF4)


class Cue(unittest.TestCase):
    def test_reads_songs(self):
        got = parse_cue('TITLE "A"\nPERFORMER "B"\n TRACK 01 AUDIO\n  TITLE "Say "Hi""\n  SONGWRITER "C"\n'
                        '  ISRC XXABC0000001\n  INDEX 01 00:00:00\n TRACK 02 AUDIO\n  INDEX 00 01:00:00\n'
                        '  INDEX 01 01:02:03\n TRACK 03 MODE1/2352\n  INDEX 01 02:00:00\n')
        self.assertEqual((got["title"], got["artist"], got["end"]), ("A", "B", 120 * 44100))
        self.assertEqual(got["songs"][0], {"title": 'Say "Hi"', "artist": "", "composer": "C",
                                           "isrc": "XXABC0000001", "start": 0})
        self.assertEqual(got["songs"][1]["start"], (62 * 75 + 3) * 588)


class Audio(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.source = Path(cls.dir.name)
        cls.pcm = make_disc(cls.source / "Example Band - First Album (Disc 1).flac",
                            ["Song One", "S.O.N.G.", "Part One / Part Two", "Ünïcödé?"])
        library = Library(cls.source)
        library.scan()
        cls.tree = library.tree
        cls.songs = sorted((f for f in cls.tree.files.values() if isinstance(f, Song)), key=lambda s: s.first)

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def test_folders(self):
        self.assertEqual(self.tree.folders, {
            "/": ["Example Band"], "/Example Band": ["First Album"],
            "/Example Band/First Album": ["01 - Song One.flac", "02 - S.O.N.G.flac",
                                "03 - Part One - Part Two.flac", "04 - Ünïcödé.flac", "cover.jpg"]})

    def test_songs_join_into_the_disc_exactly(self):
        joined = b""
        for s in self.songs:
            data = read_all(s)
            self.assertEqual(len(data), s.size)
            # flac checks every frame's checksum, and fails on any mistake.
            subprocess.run(["flac", "-t", "-s", "-"], input=data, check=True, stderr=subprocess.DEVNULL)
            joined += subprocess.run(["flac", "-d", "-s", "-c", *RAW, "-"], input=data, check=True,
                                     capture_output=True).stdout
        self.assertEqual(len(joined), len(self.pcm))
        self.assertTrue(joined == self.pcm)

    def test_any_part_is_the_same(self):
        s = self.songs[1]
        whole = read_all(s)
        rnd = random.Random(3)
        reader = Reader(s, ChunkCache(2))
        self.addCleanup(reader.close)
        places = [rnd.randrange(s.size) for _ in range(60)] + [s.header_size - 1, s.header_size, s.size - 1, s.size,
                                                               s.size + 5]
        places += [s.header_size + song.frame_offset(CHUNK) + d for d in (-1, 0, 1)]
        for at in places:
            size = rnd.choice([1, 100, 4096, 131072, 2_000_000])
            self.assertTrue(reader.read(at, size) == whole[at:at + size], (at, size))

    def test_players_can_read_it(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, "song.flac")
            path.write_bytes(read_all(self.songs[2]))
            tags = subprocess.run(["metaflac", "--export-tags-to=-", str(path)], capture_output=True, text=True,
                                  check=True).stdout.splitlines()
            for tag in ("TITLE=Part One / Part Two", "ARTIST=Example Band", "ALBUM=First Album",
                        "ALBUMARTIST=Example Band", "TRACKNUMBER=3", "TRACKTOTAL=4", "DISCNUMBER=1", "DATE=2001"):
                self.assertIn(tag, tags)
            self.assertFalse([t for t in tags if "CUE" in t])
            subprocess.run(["metaflac", f"--export-picture-to={d}/out.jpg", str(path)], check=True)
            self.assertEqual(Path(d, "out.jpg").read_bytes(), JPEG)
            if shutil.which("ffmpeg"):
                # From the middle, the way a player jumps.
                s = replace(self.songs[2], picture=None)   # ffmpeg can tell it's not a real one
                path.write_bytes(read_all(s))
                got = subprocess.run(["ffmpeg", "-v", "error", "-ss", "3", "-i", str(path), "-f", "s16be", "-"],
                                     capture_output=True, check=True)
                self.assertEqual(got.stderr, b"")
                start = (s.first + 3 * 44100) * 4
                self.assertTrue(got.stdout == self.pcm[start:(s.first + s.samples) * 4])

    def test_cover(self):
        c = self.tree.files["/Example Band/First Album/cover.jpg"]
        self.assertEqual(Path(c.source).read_bytes()[c.offset:c.offset + c.size], JPEG)

    def test_fails_loudly_on_a_cut_file(self):
        with tempfile.TemporaryDirectory() as d:
            short = Path(d, "x.flac")
            data = Path(self.songs[0].source).read_bytes()
            short.write_bytes(data[:len(data) // 2])
            s = self.songs[-1]
            with self.assertRaises(OSError):
                read_all(Song(str(short), s.first, s.samples, s.tags, None, 0.0))

    def test_long_songs(self):
        # Frame numbers take up more room past 128 and 2048.
        for frames in (1, 127, 128, 129, 2047, 2048, 2049, 51000):
            s = Song("", 0, frames * BLOCK - 1, (), None, 0.0)
            sizes = [len(song._coded(n)) for n in range(frames)]
            full = 4 + 1 + 2 * (1 + 2 * BLOCK) + 2
            self.assertEqual(s.size - s.header_size, full * frames + sum(sizes) + 2 - 4)

    def test_fast_enough(self):
        pcm = bytes(BLOCK * 4)
        song.frame(1, pcm)
        start = time.perf_counter()
        for n in range(200):
            song.frame(n, pcm)
        # 200 frames are 18 seconds of music. Seeks and scans need far better than that.
        self.assertLess(time.perf_counter() - start, 1.0)


def disc(artist, album, number=1, songs=2, picture=False):
    return {"artist": artist, "album": album, "disc": number, "samples": songs * 9000, "mtime": 0.0,
            "tags": {"DATE": "1995", "GENRE": "Rock", "ENCODER": "XLD"},
            "picture": {"block": [10, 99], "image": [50, 40], "kind": "jpg"} if picture else None,
            "songs": [{"title": f"Song {i}", "artist": "", "composer": "", "isrc": "",
                       "start": i * 9000, "end": (i + 1) * 9000} for i in range(songs)]}


class Layout(unittest.TestCase):
    def albums(self, *discs):
        tree = layout.build({f"{i}.flac": d for i, d in enumerate(discs)})
        return {p[1:]: [n for n in names] for p, names in tree.folders.items() if p.count("/") == 2}

    def test_sets_share_a_folder(self):
        got = self.albums(
            disc("Band A", "Long Album - Morning", 1, picture=True),
            disc("Band A", "Long Album - Evening", 2, picture=True),
            disc("Band B", "Second Album", 1), disc("Band B", "Second Album - Disc Two", 2),
            disc("Band C", "Third Album", 1), disc("Band C", "Third Album", 2),
            disc("Band D", "Box Set - One", 1),
            disc("Band E", "Fourth Album - Live", 2))
        self.assertEqual(got["Band A/Long Album"], ["101 - Song 0.flac", "102 - Song 1.flac", "cover.jpg",
                                                         "201 - Song 0.flac", "202 - Song 1.flac"])
        self.assertEqual(len(got["Band B/Second Album"]), 4)
        self.assertEqual(len(got["Band C/Third Album"]), 4)
        self.assertEqual(got["Band D/Box Set - One"][0], "01 - Song 0.flac")
        self.assertEqual(got["Band E/Fourth Album - Live"][0], "201 - Song 0.flac")

    def test_set_tags(self):
        tree = layout.build({"a": disc("P", "Album - Morning", 1), "b": disc("P", "Album - Evening", 2)})
        tags = dict(tree.files["/P/Album/201 - Song 0.flac"].tags)
        self.assertEqual({k: tags.get(k) for k in ("ALBUM", "DISCNUMBER", "DISCTOTAL", "DISCSUBTITLE", "GENRE",
                                                   "ENCODER")},
                         {"ALBUM": "Album", "DISCNUMBER": "2", "DISCTOTAL": "2", "DISCSUBTITLE": "Evening",
                          "GENRE": "Rock", "ENCODER": None})

    def test_same_name_twice_is_not_a_set(self):
        got = self.albums(disc("Same Name", "Same Name"), disc("Same Name", "Same Name"), disc("SAME NAME", "Other"))
        self.assertEqual(sorted(got), ["Same Name/Other", "Same Name/Same Name", "Same Name/Same Name (2)"])

    def test_names_are_safe(self):
        for name, want in (("A/B", "A-B"), ("...Dots", "___Dots"), ("Why?", "Why"),
                           ("Album 2: Original", "Album 2 - Original"), ("", "_"), ("..", "_"),
                           ("×2: One / Two", "×2 - One - Two"), ("a\nb", "ab")):
            self.assertEqual(layout.clean(name), want)
        self.assertLessEqual(len(layout.clean("é" * 300).encode()), 180)


class Finding(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.source = self.dir / "CDs"
        self.source.mkdir()
        make_disc(self.source / "One.flac", ["A", "B"], "One")

    def library(self, **more):
        return Library(self.source, self.dir / "index.json", self.dir / "fixes.toml", **more)

    def test_new_changed_and_removed_discs(self):
        lib = self.library()
        self.assertTrue(lib.scan())
        self.assertFalse(lib.scan())
        new = self.source / "sub" / "Two.flac"
        new.parent.mkdir()
        make_disc(new, ["C"], "Two", cover=False)
        now = time.time()
        os.utime(new, (now, now))
        self.assertFalse(lib.scan())        # could still be copying
        self.assertTrue(lib.scan())         # it stayed the same
        self.assertIn("/Example Band/Two", lib.tree.folders)
        new.unlink()
        self.assertTrue(lib.scan())
        self.assertNotIn("/Example Band/Two", lib.tree.folders)

    def test_folders_get_new_dates_when_they_change(self):
        lib = self.library()
        lib.scan()
        rip = (self.source / "One.flac").stat().st_mtime
        self.assertEqual(lib.tree.changed, {"/": rip, "/Example Band": rip, "/Example Band/One": rip})
        make_disc(self.source / "Two.flac", ["C"], "Two")
        old = rip - 90000      # copied here with an old date
        os.utime(self.source / "Two.flac", (old, old))
        start = time.time()
        lib.scan()
        self.assertEqual(lib.tree.changed["/"], rip)      # still one artist in it
        self.assertGreaterEqual(lib.tree.changed["/Example Band"], start)
        self.assertEqual(lib.tree.changed["/Example Band/One"], rip)
        self.assertEqual(lib.tree.changed["/Example Band/Two"], old)
        when = lib.tree.changed["/Example Band"]
        (self.source / "Two.flac").unlink()
        lib.scan()
        self.assertGreater(lib.tree.changed["/Example Band"], when)

    def test_keeps_the_discs_if_the_drive_goes_away(self):
        lib = self.library()
        lib.scan()
        (self.source / "One.flac").unlink()
        self.assertFalse(lib.scan())
        self.assertIn("/Example Band/One", lib.tree.folders)
        self.source.rmdir()
        with self.assertRaises(OSError):
            lib.scan()
        self.assertIn("/Example Band/One", lib.tree.folders)

    def test_index_saves_reading_again(self):
        self.library().scan()
        lib = self.library()
        import discfs.library as module
        old, module.read_disc = module.read_disc, None
        self.addCleanup(setattr, module, "read_disc", old)
        lib.scan()
        self.assertIn("/Example Band/One", lib.tree.folders)
        (self.dir / "index.json").write_text("junk")
        module.read_disc = old
        lib = self.library()
        lib.scan()
        self.assertIn("/Example Band/One", lib.tree.folders)

    def test_fixes(self):
        lib = self.library()
        lib.scan()
        (self.dir / "fixes.toml").write_text(
            '["One.flac"]\nartist = "Them"\nalbum = "Two"\nyear = 1999\nsongs = ["First"]\n')
        self.assertTrue(lib.scan())
        self.assertEqual(lib.tree.folders["/Them/Two"][:2], ["01 - First.flac", "02 - B.flac"])
        tags = dict(lib.tree.files["/Them/Two/01 - First.flac"].tags)
        self.assertEqual((tags["ARTIST"], tags["DATE"]), ("Them", "1999"))
        (self.dir / "fixes.toml").write_text("not toml")
        self.assertTrue(lib.scan())
        self.assertIn("/Example Band/One", lib.tree.folders)

    def test_only_and_skipped(self):
        (self.source / "bad.flac").write_bytes(b"nothing")
        os.utime(self.source / "bad.flac", (1, 1))
        (self.source / "._One.flac").write_bytes(b"mac junk")
        lib = self.library()
        lib.scan()
        self.assertEqual(lib.skipped, {"bad.flac": "not a FLAC file"})
        lib = self.library(only=["one*"])
        lib.scan()
        self.assertEqual((len(lib.discs), lib.skipped), (1, {}))

    def test_sources_are_never_changed(self):
        path = self.source / "One.flac"
        before = (path.read_bytes(), path.stat().st_mtime)
        lib = self.library()
        lib.scan()
        for f in lib.tree.files.values():
            if isinstance(f, Song):
                read_all(f)
        self.assertEqual((path.read_bytes(), path.stat().st_mtime), before)

    def test_other_audio_is_refused(self):
        path = self.dir / "hi.flac"
        subprocess.run(["flac", "-s", *RAW, "--channels=2", "--bps=24", "--sample-rate=96000", "-o", str(path), "-"],
                       input=bytes(6000), check=True)
        with self.assertRaisesRegex(NotADisc, re.escape("96000 Hz")):
            read_disc(path)


class CueFiles(unittest.TestCase):
    """A .cue file next to a rip. These have what different programs write."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.source = self.dir / "CDs"
        self.source.mkdir()

    def rip(self, name="Rip.flac", titles=("In 1", "In 2", "In 3"), tagged=False, album="", **more):
        path = self.source / name
        path.parent.mkdir(exist_ok=True)
        make_disc(path, list(titles), album or "Inside", **more)
        if not tagged:
            subprocess.run(["metaflac", "--remove-all-tags", str(path)], check=True)
            self.age(path)
        return path

    def age(self, path, seconds=3600):
        when = time.time() - seconds
        os.utime(path, (when, when))

    def cue(self, name, titles=("Out 1", "Out 2", "Out 3"), file="Rip.wav", data=None, album="Outside", old=True):
        text = cue(list(titles), album)[0].replace("CDImage.wav", file)
        path = self.source / name
        path.write_bytes(data if data is not None else text.encode())
        if old:
            self.age(path)
        return text

    def library(self, **more):
        return Library(self.source, self.dir / "index.json", **more)

    def names(self, library=None, **more):
        library = library or self.library(**more)
        library.scan()
        return {p.rpartition("/")[0][1:]: [n for n in names if n != "cover.jpg"]
                for p, names in ((f"{p}/", n) for p, n in library.tree.folders.items()) if p.count("/") == 3}

    OUT = {"Example Band/Outside": ["01 - Out 1.flac", "02 - Out 2.flac", "03 - Out 3.flac"]}
    IN = {"Example Band/Inside": ["01 - In 1.flac", "02 - In 2.flac", "03 - In 3.flac"]}

    def test_beside_the_rip(self):
        path = self.rip()
        for name, file in (("Rip.cue", "Rip.wav"), ("RIP.CUE", "Rip.flac"), ("Rip.flac.cue", "CDImage.wav"),
                           ("Rip.cue", "Range.wav"), ("Example Band - Outside.cue", "Rip.wav"),
                           ("Other.cue", "C:\\\\rips\\\\Rip.wav"), ("Other.cue", "RIP.ape")):
            with self.subTest(name=name, file=file):
                self.cue(name, file=file)
                self.assertEqual(self.names(), self.OUT)
                (self.source / name).unlink()
        self.assertEqual(self.names(), {"Unknown Artist/Rip": ["01 - Rip.flac"]})
        self.assertTrue(path.exists())

    def test_someone_elses(self):
        self.rip()
        self.cue("Other.cue", file="Other.wav")
        self.assertEqual(self.names(), {"Unknown Artist/Rip": ["01 - Rip.flac"]})
        # Two that name the same rip: no way to tell which is right.
        self.cue("Other.cue")
        self.cue("Another.cue")
        self.assertEqual(self.names(), {"Unknown Artist/Rip": ["01 - Rip.flac"]})

    def test_text(self):
        self.rip()
        titles = ("Ünïcödé", "Señor’s", "Plain")
        want = {"Example Band/Café": ["01 - Ünïcödé.flac", "02 - Señor’s.flac", "03 - Plain.flac"]}
        text = cue(titles, "Café")[0]
        for how in ("utf-8", "utf-8-sig", "utf-16", "cp1252"):
            for end in ("\n", "\r\n", "\r"):
                with self.subTest(how=how, end=end):
                    self.cue("Rip.cue", data=text.replace("\n", end).encode(how))
                    (self.dir / "index.json").unlink(missing_ok=True)
                    self.assertEqual(self.names(), want)

    def test_names_as_a_mac_spells_them(self):
        self.rip("Cafe\u0301.flac")
        self.cue("Something.cue", file="Caf\u00e9.wav")
        self.assertEqual(self.names(), self.OUT)

    def test_one_cue_for_two_discs(self):
        self.rip("Set 1.flac", ["a", "b"])
        self.rip("Set 2.flac", ["a", "b", "c"], seed=2)
        two = [cue(t, "Set")[0].partition('FILE "CDImage.wav" WAVE\n')[2] for t in (("A1", "A2"), ("B1", "B2", "B3"))]
        self.cue("Set.cue", data=('PERFORMER "Us"\nTITLE "Set"\nFILE "Set 1.wav" WAVE\n' + two[0]
                                  + 'FILE "Set 2.wav" WAVE\n' + two[1]).encode())
        got = self.names()
        self.assertEqual(got, {"Us/Set": ["01 - A1.flac", "02 - A2.flac"],
                               "Us/Set (2)": ["01 - B1.flac", "02 - B2.flac", "03 - B3.flac"]})

    def test_a_file_for_each_song_is_not_for_a_rip(self):
        # As Exact Audio Copy writes them, with the gap at the end of the file before.
        text = ('PERFORMER "Us"\nTITLE "Songs"\nFILE "01.wav" WAVE\n  TRACK 01 AUDIO\n    TITLE "A"\n'
                '    INDEX 01 00:00:00\n  TRACK 02 AUDIO\n    TITLE "B"\n    INDEX 00 03:00:00\n'
                'FILE "02.wav" WAVE\n    INDEX 01 00:00:00\n  TRACK 03 AUDIO\n    TITLE "C"\n    INDEX 00 03:00:00\n'
                'FILE "03.wav" WAVE\n    INDEX 01 00:00:00\n').encode()
        parsed = cues.CueFile(text.decode())
        self.assertEqual({k: len(v) for k, v in parsed.parts.items()}, {"01": 1, "02": 1, "03": 1})
        self.rip()
        self.rip("01.flac", ["x"], seed=2)
        before = self.names()
        self.cue("Rip.cue", data=text)
        self.assertEqual(self.names(), before)

    def test_one_that_does_not_fit(self):
        self.rip()
        self.cue("Rip.cue", data=cue(["x"] * 9)[0].encode())       # longer than the rip
        library = self.library()
        self.assertEqual(self.names(library), {"Unknown Artist/Rip": ["01 - Rip.flac"]})
        self.assertEqual(library.unused, {"Rip.flac": "Rip.cue"})
        self.assertFalse(library.scan())

    def test_junk(self):
        self.rip()
        for data in (b"", b"\x00\xff\xfe\x81", b"FILE\nTRACK\nINDEX 01\n", b"TRACK 01 AUDIO\nINDEX 01 xx\n"):
            self.cue("Rip.cue", data=data)
            self.assertEqual(self.names(), {"Unknown Artist/Rip": ["01 - Rip.flac"]})
        (self.source / "Rip.cue").unlink()
        (self.source / "Rip.cue").symlink_to("nowhere")
        (self.source / "._Rip.cue").write_bytes(b"mac junk")
        self.assertEqual(self.names(), {"Unknown Artist/Rip": ["01 - Rip.flac"]})

    def test_which_comes_first(self):
        self.rip(tagged=True)
        self.assertEqual(self.names(preferred_cue="file"), self.IN)     # no .cue file yet
        self.cue("Rip.cue")
        # The same index each time, so turning it around has to be noticed.
        for preferred, want in (("tag", self.IN), ("file", {"Example Band/Inside": self.OUT["Example Band/Outside"]}),
                             ("tag", self.IN)):
            library = self.library(preferred_cue=preferred)
            self.assertEqual(self.names(library), want)      # the album is still from the ALBUM tag
            self.assertFalse(library.scan())
        self.cue("Rip.cue", data=cue(["x"] * 9)[0].encode())
        self.assertEqual(self.names(preferred_cue="file"), self.IN)     # that one can't be right

    def test_a_tagged_rip_does_not_change(self):
        self.rip(tagged=True)
        library = self.library()
        library.scan()
        before = library.tree
        self.cue("Rip.cue", old=False)
        self.assertFalse(library.scan())
        self.assertFalse(library.scan())
        self.assertIs(library.tree, before)
        again = self.library()
        again.scan()
        self.assertEqual(again.tree, before)

    def test_added_changed_and_removed(self):
        self.rip()
        library = self.library()
        one = {"Unknown Artist/Rip": ["01 - Rip.flac"]}
        self.assertEqual(self.names(library), one)
        self.cue("Rip.cue", old=False)
        self.assertEqual(self.names(library), one)           # could still be copying
        self.assertEqual(self.names(library), self.OUT)      # it stayed the same
        self.assertEqual(self.names(), self.OUT)             # from the index
        first = library.tree.files["/Example Band/Outside/01 - Out 1.flac"].mtime
        self.assertAlmostEqual(first, time.time(), delta=60)

        self.cue("Rip.cue", ["New 1", "New 2"], old=False)
        os.utime(self.source / "Rip.cue", (first + 5, first + 5))
        self.assertEqual(self.names(library), self.OUT)      # as it was, until it's finished
        self.assertEqual(self.names(library), {"Example Band/Outside": ["01 - New 1.flac", "02 - New 2.flac"]})
        self.assertGreater(library.tree.files["/Example Band/Outside/01 - New 1.flac"].mtime, first)

        (self.source / "Rip.cue").unlink()
        self.assertEqual(self.names(library), one)

    def test_a_new_rip_waits_for_its_cue_file(self):
        self.rip()
        self.cue("Rip.cue", old=False)
        library = self.library()
        self.assertEqual(self.names(library), {})
        self.assertEqual(library.waiting, ["Rip.flac"])
        self.assertEqual(self.names(library), self.OUT)
        self.assertEqual(library.waiting, [])

    def test_the_audio_is_all_there(self):
        path = self.rip()
        self.cue("Rip.cue", ["One", "Two"])
        library = self.library()
        library.scan()
        songs = sorted((f for f in library.tree.files.values() if isinstance(f, Song)), key=lambda s: s.first)
        self.assertEqual(len(songs), 2)
        joined = b"".join(subprocess.run(["flac", "-d", "-s", "-c", *RAW, "-"], input=read_all(s), check=True,
                                         capture_output=True).stdout for s in songs)
        whole = subprocess.run(["flac", "-d", "-s", "-c", *RAW, str(path)], check=True, capture_output=True).stdout
        self.assertTrue(joined == whole)


class Installer(unittest.TestCase):
    def test_has_the_same_compose_file(self):
        top = Path(__file__).parent.parent
        self.assertIn("<<'EOF'\n" + (top / "docker-compose.yml").read_text() + "EOF\n",
                      (top / "install.sh").read_text())


if __name__ == "__main__":
    unittest.main()
