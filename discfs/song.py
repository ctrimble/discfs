"""One song from a whole-disc file, as a FLAC file that doesn't exist.

The audio is stored uncompressed inside the FLAC ("verbatim" subframes). It
is still lossless, and every byte's place is known beforehand. So the size is
exact without reading any audio, and any part can be made on its own.
"""

from __future__ import annotations

import errno
import subprocess
import threading
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache

from .discs import BITS, CHANNELS, RATE

BLOCK = 4096                   # samples in a frame
SAMPLE = CHANNELS * BITS // 8  # bytes
CHUNK = 64                     # frames made at a time: 6 seconds, 1 MB
SEEK_EVERY = 108               # frames between seek points: 10 seconds


def _table(poly: int, bits: int) -> list[int]:
    out = []
    for value in range(256):
        value <<= bits - 8
        for _ in range(8):
            value = value << 1 ^ (poly if value >> bits - 1 else 0)
            value &= (1 << bits) - 1
        out.append(value)
    return out


_CRC8, _CRC16 = _table(0x07, 8), _table(0x8005, 16)


def crc8(data: bytes) -> int:
    crc = 0
    for b in data:
        crc = _CRC8[crc ^ b]
    return crc


def _shift16(value: int, count: int) -> int:
    """The CRC-16 of these 16 bits with `count` zero bytes after them, less
    the 16 bits every CRC adds."""
    for _ in range(count):
        value = (value << 8 & 0xFFFF) ^ _CRC16[value >> 8]
    return value


@lru_cache(maxsize=256)
def _fold_maps(words: int) -> tuple[bytes, bytes, bytes, bytes]:
    """What the high and low byte of a word turn into, moved `words` along."""
    bits = [_shift16(1 << i, 2 * words) for i in range(16)]

    def moved(value: int) -> int:
        out = 0
        for i, b in enumerate(bits):
            if value >> i & 1:
                out ^= b
        return out
    high, low = [moved(v << 8) for v in range(256)], [moved(v) for v in range(256)]
    return (bytes(v >> 8 for v in high), bytes(v & 255 for v in high),
            bytes(v >> 8 for v in low), bytes(v & 255 for v in low))


def crc16(data: bytes) -> int:
    """FLAC's frame checksum. A loop over every byte is too slow in Python, so
    this folds the first half of the data onto the second until one word is
    left. That gives the same answer, since a CRC is a remainder."""
    if len(data) % 2:
        data = b"\0" + data
    high, low = data[0::2], data[1::2]
    while len(high) > 1:
        keep = (len(high) + 1) // 2
        hh, hl, lh, ll = _fold_maps(keep)
        first_high, first_low = high[:-keep], low[:-keep]
        number = int.from_bytes
        high, low = (
            (number(high[-keep:]) ^ number(first_high.translate(hh)) ^ number(first_low.translate(lh))
             ).to_bytes(keep),
            (number(low[-keep:]) ^ number(first_high.translate(hl)) ^ number(first_low.translate(ll))
             ).to_bytes(keep))
    return _shift16(high[0] << 8 | low[0], 2) if data else 0


def _coded(n: int) -> bytes:
    """A frame's number, in the way of UTF-8."""
    return chr(n).encode("utf-8", "surrogatepass")


def frame_offset(n: int) -> int:
    """Where full frame n starts, from the first one."""
    size = 4 + 1 + CHANNELS * (1 + BLOCK * BITS // 8) + 2
    return n * (size + 1) + max(0, n - 0x80) + max(0, n - 0x800) + max(0, n - 0x10000)


def frame(n: int, pcm: bytes) -> bytes:
    """A FLAC frame from big-endian samples, left and right in turn."""
    samples = len(pcm) // SAMPLE
    head = bytes([0xFF, 0xF8, 0xC9 if samples == BLOCK else 0x79, 0x18]) + _coded(n)
    if samples != BLOCK:
        head += (samples - 1).to_bytes(2)
    out = bytearray(head)
    out.append(crc8(head))
    for channel in range(0, SAMPLE, 2):
        one = bytearray(1 + samples * 2)
        one[0] = 0x02
        one[1::2], one[2::2] = pcm[channel::SAMPLE], pcm[channel + 1::SAMPLE]
        out += one
    out += crc16(bytes(out)).to_bytes(2)
    return bytes(out)


def _comments(tags: tuple[tuple[str, str], ...]) -> bytes:
    def text(value: str) -> bytes:
        data = value.encode("utf-8", "replace")
        return len(data).to_bytes(4, "little") + data
    return text("discfs") + len(tags).to_bytes(4, "little") + b"".join(text(f"{k}={v}") for k, v in tags)


@dataclass(frozen=True)
class Song:
    source: str
    first: int                            # sample where it starts on the disc
    samples: int
    tags: tuple[tuple[str, str], ...]
    picture: tuple[int, int] | None       # where the source's picture block is
    mtime: float

    @property
    def frames(self) -> int:
        return -(-self.samples // BLOCK)

    def _audio_offset(self, n: int) -> int:
        """Where frame n starts in the audio. n can be one past the last."""
        if n < self.frames:
            return frame_offset(n)
        last = self.samples - (self.frames - 1) * BLOCK
        size = 4 + len(_coded(self.frames - 1)) + (2 if last != BLOCK else 0) + 1 \
            + CHANNELS * (1 + last * BITS // 8) + 2
        return frame_offset(self.frames - 1) + size

    @property
    def _seek_points(self) -> range:
        return range(0, self.frames, SEEK_EVERY)

    @property
    def header_size(self) -> int:
        return 4 + 4 + 34 + 4 + 18 * len(self._seek_points) + 4 + len(_comments(self.tags)) \
            + (4 + self.picture[1] if self.picture else 0)

    @property
    def size(self) -> int:
        return self.header_size + self._audio_offset(self.frames)

    def header(self) -> bytes:
        """Everything before the audio."""
        last = self._audio_offset(self.frames) - self._audio_offset(self.frames - 1)
        sizes = [last] + [self._audio_offset(n + 1) - self._audio_offset(n)
                          for n in (0, self.frames - 2) if self.frames > 1]
        packed = RATE << 44 | CHANNELS - 1 << 41 | BITS - 1 << 36 | self.samples
        info = BLOCK.to_bytes(2) * 2 + min(sizes).to_bytes(3) + max(sizes).to_bytes(3) \
            + packed.to_bytes(8) + bytes(16)
        seek = b"".join((n * BLOCK).to_bytes(8) + self._audio_offset(n).to_bytes(8)
                        + min(BLOCK, self.samples - n * BLOCK).to_bytes(2) for n in self._seek_points)
        blocks = [(0, info), (3, seek), (4, _comments(self.tags))]
        if self.picture:
            with open(self.source, "rb") as f:
                f.seek(self.picture[0])
                block = f.read(self.picture[1])
            if len(block) != self.picture[1]:
                raise OSError(errno.EIO, "the picture is cut short")
            blocks.append((6, block))
        return b"fLaC" + b"".join(
            bytes([kind | (0x80 if i == len(blocks) - 1 else 0)]) + len(data).to_bytes(3) + data
            for i, (kind, data) in enumerate(blocks))


class ChunkCache:
    """The audio made last, shared by everything that's open. Players and
    the system ask for pieces slightly out of order."""

    def __init__(self, size: int = 48) -> None:
        self.size = size
        self._chunks: OrderedDict[tuple, bytes] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: tuple) -> bytes | None:
        with self._lock:
            if key in self._chunks:
                self._chunks.move_to_end(key)
            return self._chunks.get(key)

    def put(self, key: tuple, data: bytes) -> None:
        with self._lock:
            self._chunks[key] = data
            while len(self._chunks) > self.size:
                self._chunks.popitem(last=False)


class Reader:
    """An open song."""

    def __init__(self, song: Song, cache: ChunkCache, flac: str = "flac") -> None:
        self.song = song
        self._cache = cache
        self._flac = flac
        self._lock = threading.Lock()
        self._header: bytes | None = None
        self._decoder: subprocess.Popen | None = None
        self._next = 0      # the chunk the decoder gives next

    def read(self, offset: int, size: int) -> bytes:
        song = self.song
        end = min(offset + size, song.size)
        if offset >= end:
            return b""
        out = []
        start = song.header_size
        with self._lock:
            if offset < start:
                if self._header is None:
                    self._header = song.header()
                out.append(self._header[offset:end])
            at = max(0, offset - start)
            while start + at < end:
                n = self._chunk_at(at)
                begin = song._audio_offset(n * CHUNK)
                piece = self._chunk(n)[at - begin:end - start - begin]
                out.append(piece)
                at += len(piece)
        return b"".join(out)

    def _chunk_at(self, at: int) -> int:
        n = at // frame_offset(CHUNK)     # never too low by more than one or two
        while (n + 1) * CHUNK < self.song.frames and frame_offset((n + 1) * CHUNK) <= at:
            n += 1
        while n and frame_offset(n * CHUNK) > at:
            n -= 1
        return n

    def _chunk(self, n: int) -> bytes:
        key = (self.song.source, self.song.mtime, self.song.first, n)
        data = self._cache.get(key)
        if data is None:
            pcm = self._pcm(n)
            data = b"".join(frame(n * CHUNK + i, pcm[at:at + BLOCK * SAMPLE])
                            for i, at in enumerate(range(0, len(pcm), BLOCK * SAMPLE)))
            self._cache.put(key, data)
        return data

    def _pcm(self, n: int) -> bytes:
        song = self.song
        if self._decoder is not None and not 0 <= n - self._next <= 4:
            self.close()
        if self._decoder is None:
            self._decoder = subprocess.Popen(
                [self._flac, "-d", "-s", "-c", "--force-raw-format", "--endian=big", "--sign=signed",
                 f"--skip={song.first + n * CHUNK * BLOCK}", f"--until={song.first + song.samples}",
                 "--", song.source],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self._next = n
        while True:
            want = min(CHUNK * BLOCK, song.samples - self._next * CHUNK * BLOCK) * SAMPLE
            pcm = self._decoder.stdout.read(want)
            if len(pcm) != want:
                self.close()
                raise OSError(errno.EIO, f"couldn't read the audio in {song.source}")
            self._next += 1
            if self._next > n:
                return pcm

    def close(self) -> None:
        if self._decoder is not None:
            self._decoder.kill()
            self._decoder.stdout.close()
            self._decoder.wait()
            self._decoder = None
