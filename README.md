# discfs

Shows CDs ripped to one FLAC file each as folders of songs, for Plex and other
music servers that want one file per song. The rips stay exactly as they are.

What you have:

```
CDs/Example Band - Long Album - Morning (Disc 1).flac
CDs/Example Band - Long Album - Evening (Disc 2).flac
```

What the music server sees:

```
Example Band/Long Album/cover.jpg
Example Band/Long Album/101 - First Song.flac
Example Band/Long Album/102 - Second Song.flac
...
Example Band/Long Album/201 - First Song of Disc Two.flac
```

The songs don't exist on disk. discfs is a read-only
[FUSE](https://en.wikipedia.org/wiki/Filesystem_in_Userspace) filesystem that
makes them from the rip as something reads them.

- **The same audio,** sample for sample. `discfs check` proves it for your discs.
- **Quick scans.** Sizes are exact, and tags and covers are read without
  decoding any audio.
- **Sets in one folder,** with the disc number in each song's number and tags.
- **New discs show up by themselves,** within about two minutes.
- **It never writes to the rips.** Wrong names can be corrected in a separate file.

It has been used on a Synology NAS, in front of Plex. The layout is
meant to suit Jellyfin too, but nobody has tried that yet.

## What it needs

- Rips of whole CDs as FLAC: 44.1 kHz, 16 bits, stereo. Other files are skipped,
  and the log says why.
- The cue sheet inside each file, in a tag called `CUESHEET`. XLD can put it
  there. For a rip with only a `.cue` file next to it, this adds it:
  `metaflac --set-tag-from-file=CUESHEET=disc.cue disc.flac`.
  A disc without one shows up as a single long song.
- Linux with FUSE (`/dev/fuse`) and Docker.

## Setting it up

These use `/path/to/rips` for the folder with the rips, and two folders of
discfs's own. Copy this project to the server, and in its folder:

```sh
sudo docker build -t discfs .
```

Look at the folders it would make, and compare the audio of a few discs with
the rips. Neither changes anything:

```sh
sudo docker run --rm -v /path/to/rips:/discs:ro discfs list /discs
sudo docker run --rm -v /path/to/rips:/discs:ro discfs check /discs --only "Example Band*"
```

Then start it. The songs appear in `/path/to/songs/CDs`:

```sh
sudo mkdir -p /path/to/songs /path/to/state
sudo docker run -d --name discfs --restart unless-stopped \
  --device /dev/fuse --cap-add SYS_ADMIN --security-opt apparmor:unconfined \
  -v /path/to/rips:/discs:ro \
  -v /path/to/songs:/shelf:rshared \
  -v /path/to/state:/state \
  discfs
sudo docker logs discfs
```

The extra `CDs` folder is on purpose. If discfs is killed, its mount stays
behind, broken. One level down, discfs can clear that away when it starts.

### Plex

Make a Music library with the folder `/path/to/songs/CDs`, as Plex sees it.

If Plex runs in a container, it only notices a mount that was there when it
started. So restart Plex after discfs has started or restarted. To avoid that,
give Plex's own media volume `rslave`, as in `-v /path/to/media:/media:rslave`.

Leave the folder with the rips themselves out of the library, or every disc
shows up twice.

### Updating

Build it again, then `sudo docker rm -f discfs` and the same `docker run`.

### Removing it

```sh
sudo docker rm -f discfs
sudo umount /path/to/songs/CDs
sudo rmdir /path/to/songs/CDs /path/to/songs
```

`umount` may say it isn't mounted, which is fine.

## Where names come from

| | First of these that's there |
|---|---|
| Album artist | `ALBUMARTIST` tag, cue sheet, `ARTIST` tag, file name |
| Album | `ALBUM` tag, cue sheet, file name |
| Song title and artist | cue sheet (then the album artist) |
| Disc number | `DISCNUMBER` tag, "(Disc 2)" in the file name |
| Cover | picture in the FLAC file, front cover first |

File names are read as `Artist - Album (Disc 1).flac`. Year, genre,
MusicBrainz IDs and other tags about the whole disc are passed on to every song.

Discs are a set if they have the same artist, different disc numbers, and the
same album name, or the same name before a " - subtitle". Two discs with one
name that aren't a set get "(2)" after the second.

### Correcting names

The best place to fix a name is the rip's own tags. To leave the rip alone, put
it in `fixes.toml` in the state folder (`/path/to/state` above), by file
name. It's picked up within about a minute.

```toml
["Artist - Album.flac"]
artist = "The Artist"
album = "The Album"
year = 1997
disc = 1
musicbrainz = "the release's MusicBrainz ID"
songs = ["First song", "Second song"]
```

Every line is optional.

## If something's wrong

| | |
|---|---|
| A disc is missing | `sudo docker logs discfs` says what was skipped, and why |
| "Transport endpoint is not connected" | discfs was killed: `sudo docker restart discfs` |
| Plex shows the folder as empty or unavailable | Restart Plex, see above |
| A song stops with an error | The rip may be damaged: run `check` on that disc |
| New discs don't appear in Plex | discfs shows them on its own, but Plex still has to scan |

If the folder with the rips goes away (a drive that isn't mounted, say),
discfs keeps showing the albums, so a server doesn't forget them. Playing them
fails until it's back.

## Command line

```
discfs list  SOURCE            the folders and songs it would make
discfs check SOURCE            puts each disc's songs back together, and compares them with the rip
discfs mount SOURCE WHERE      mounts it

--only PATTERN    only these files, as in "Example Band*"; can be given more than once
--index FILE      remembers what's on the discs, for a quicker start
--fixes FILE      corrected names
--every SECONDS   between looks for new discs (60)
```

## How it works

Every song is a real FLAC file, with its audio stored uncompressed ("verbatim"
subframes). It takes more room than a normal FLAC, about 1.4 Mbit/s, but only on
the network. In return, the place of every byte is known beforehand. So the size
is right before any audio is read, and a player can jump anywhere: discfs
decodes only that part of the rip, with the `flac` program.

The songs have no MD5 sum of their audio, since that would mean decoding all of
it first. `flac -t` warns about that. Each frame still has its own checksum.

| | |
|---|---|
| `discs.py` | Reads a rip: cue sheet, tags, where the picture is |
| `layout.py` | Decides the folders, names, tags and sets |
| `song.py` | Makes the FLAC file of one song, any part of it |
| `library.py` | Looks for new discs, remembers them, applies the fixes |
| `fs.py` | Answers FUSE |

## Tests

```sh
python3 -m unittest discover -s tests -t .
```

They need Python 3.11+ and the `flac` tools, and make their own discs of noise.
GitHub also builds the container, mounts it, and kills it to see that it comes
back. [mfusepy](https://github.com/mxmlnkn/mfusepy) (ISC) is only needed to mount.

## Licence

[MIT](LICENSE)
