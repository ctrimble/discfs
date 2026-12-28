# discfs

Shows CDs ripped to one FLAC file each as folders of songs, for Plex, Jellyfin
and other music servers that want one file per song. The rips stay exactly as
they are.

> **Made with AI.** Claude Code, Anthropic's coding tool, wrote discfs for
> Christian Trimble, code and documentation both.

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

discfs is new. It has been used on a Synology NAS, in front of Plex. Jellyfin
12.4 has scanned and streamed a few made-up test discs through it, but not a
real collection yet. If you try it, [an issue](https://github.com/ctrimble/discfs/issues)
saying how it went is welcome.

**On this page:** [Will it work for you?](#will-it-work-for-you) ·
[Setting it up](#setting-it-up) · [Plex](#plex) · [Jellyfin](#jellyfin) ·
[Names](#where-names-come-from) · [Problems](#if-somethings-wrong) ·
[trackfs](#how-it-differs-from-trackfs)

## Will it work for you?

You need:

- **Rips of whole CDs as FLAC:** 44.1 kHz, 16 bits, stereo. Other files are
  skipped, and the log says why.
- **A cue sheet for each:** inside the FLAC file, or as a `.cue` file next to it.
  See [below](#where-should-the-cue-sheet-be).
- **Linux with FUSE** (`/dev/fuse`) **and Docker,** as on many NASes. Docker
  Desktop on a Mac or Windows PC should run `list` and `check`, but
  [can't pass the mounted folder on](https://docs.docker.com/engine/storage/bind-mounts/)
  to anything else.

It isn't for:

- **Albums that are already one file per song.** Keep them out of the folder you
  give discfs, or each song turns into an album of its own.
- **High-resolution audio, WAV, APE or other formats.**

### How should the rips be sorted?

Any way you like. They can all be in one folder, or in folders inside folders,
as deep as you want. What the music server sees is always `Artist/Album`, from
the tags and cue sheets. discfs doesn't look in folders whose names start with
`.`, `@` or `#`, like Synology's `@eaDir`, or follow links to other folders.

### Where should the cue sheet be?

discfs uses the first of these that's there:

1. **Inside the FLAC file,** in a tag called `CUESHEET`. XLD can put it there when
   it rips. `metaflac --show-tag=CUESHEET disc.flac` shows it.
2. **In a `.cue` file in the same folder.** For `disc.flac`, that's `disc.cue` or
   `disc.flac.cue`, or else the one file that names `disc` on its `FILE` line.
   It's fine if that says `disc.wav`.

A rip with neither shows up as a single long song. A `.cue` file that you add or
change later is picked up within about two minutes.

If a rip has both, `--preferred-cue` says which one to use: `tag` for the one
inside, which is the default, or `file` for the `.cue` file. A rip with only one
of them uses that one either way. To put `.cue` files first:

- **Installer:** `sudo sh install.sh --state /path/to/state --preferred-cue file`.
  Download it again first if yours is from before 0.2.0.
- **Docker Compose:** put `PREFERRED_CUE=file` in `.env`, then
  `sudo docker compose up -d`. With the older `docker-compose`, do a
  `sudo docker-compose down` before that.
- **`docker run`:** add `-e DISCFS_PREFERRED_CUE=file` before the image's name.
- **On the command line:** add `--preferred-cue file` to `list`, `check` or `mount`.

Some things to know about `.cue` files:

- One that covers several discs, with a `FILE` line for each, works too. One with
  a file for every song isn't about a whole-disc rip, and isn't used.
- Its text can be UTF-8, UTF-16, or what Windows uses for Western languages. For
  others, convert it, as in `iconv -f CP1251 -t UTF-8 old.cue > disc.cue`.
- If its times don't fit the rip, it isn't used, and the log says so.
- The year, genre and disc number on its `REM` lines aren't read. Those come from
  the rip's tags or name, or from your [corrections](#correcting-names).

FLAC files can also hold a cue sheet in a block of its own, which
`metaflac --import-cuesheet-from` makes. discfs doesn't read that one, as it has
no song titles.

## Setting it up

Three folders come up below. Change them to suit yours:

| | |
|---|---|
| `/path/to/rips` | Your rips. discfs can only read this |
| `/path/to/songs` | New and empty. The songs appear in `CDs` inside it |
| `/path/to/state` | New and empty. For what discfs remembers, and your [corrections](#correcting-names) |

### 1. Try it on your rips

Look at the folders it would make, and compare the audio of a few discs with
the rips. Neither changes anything. The first command also downloads discfs, for
Intel, AMD and 64-bit ARM servers:

```sh
sudo docker run --rm -v /path/to/rips:/discs:ro ghcr.io/ctrimble/discfs list /discs
sudo docker run --rm -v /path/to/rips:/discs:ro ghcr.io/ctrimble/discfs check /discs --only "Example Band*"
```

`check` should say `same audio` for each disc. Files changed in the last two
minutes are left out, since they may still be copying.

### 2. Start it

There are three ways, and they end up the same.

**With the installer.** It checks that the server has what discfs needs, asks for
the folders, shows what it's going to do, and only then does it. It uses Docker
Compose, also the older `docker-compose`. It runs as root, so have a look at it
first:

```sh
curl -fLO https://raw.githubusercontent.com/ctrimble/discfs/master/install.sh
less install.sh
sudo sh install.sh
```

**With Docker Compose.** Get [docker-compose.yml](docker-compose.yml) and its
settings, and put your folders in `.env`:

```sh
mkdir discfs && cd discfs
curl -fLO https://raw.githubusercontent.com/ctrimble/discfs/master/docker-compose.yml
curl -fL -o .env https://raw.githubusercontent.com/ctrimble/discfs/master/.env.example
vi .env
sudo docker compose up -d
```

On servers with the older Compose, as on some Synologys, that last one is
`sudo docker-compose up -d`.

**With `docker run`:**

```sh
sudo mkdir -p /path/to/songs /path/to/state
sudo docker run -d --name discfs --restart unless-stopped \
  --device /dev/fuse --cap-add SYS_ADMIN --security-opt apparmor:unconfined \
  -v /path/to/rips:/discs:ro \
  -v /path/to/songs:/shelf:rshared \
  -v /path/to/state:/state \
  ghcr.io/ctrimble/discfs
```

Then see how it went:

```sh
sudo docker logs discfs
ls /path/to/songs/CDs
```

Mounting a filesystem takes more rights than most containers have. That's what
`/dev/fuse`, `SYS_ADMIN` and `apparmor:unconfined` are for, and `SYS_ADMIN` is a
broad one. `:rshared` lets the mount reach the rest of the server.

The extra `CDs` folder is on purpose. If discfs is killed, its mount stays
behind, broken. One level down, discfs can clear that away when it starts.

### Plex

Make a Music library with the folder `/path/to/songs/CDs`, as Plex sees it.
Leave the folder with the rips themselves out of the library, or every disc
shows up twice.

If Plex runs in a container, give its media volume `rslave`:

```
-v /path/to/songs:/music:rslave
```

The library's folder is then `/music/CDs`. Without `rslave`, a container only
gets the mount that was there when it started, so Plex has to be restarted each
time discfs is.

### Jellyfin

The same goes for Jellyfin. Add a library of the type Music with
`/path/to/songs/CDs`. In a container, use `rslave` as above and pick `/music/CDs`.

In the test with Jellyfin 12.4, a two-disc set came out as one album with its
songs in order by disc, with titles, artists, years, genres and covers.

### Updating

- **Installer:** download it again, and run it.
- **Docker Compose:** `sudo docker compose pull`, then `sudo docker compose up -d`.
  With the older `docker-compose`, do a `sudo docker-compose down` in between.
- **`docker run`:** `sudo docker pull ghcr.io/ctrimble/discfs`, then
  `sudo docker rm -f discfs` and the same `docker run`.

To choose when you get a new version, use its number, as in
`ghcr.io/ctrimble/discfs:0.2.0`. With Compose, that goes in `.env`. [Releases](https://github.com/ctrimble/discfs/releases)
lists them.

### Building it yourself

```sh
git clone https://github.com/ctrimble/discfs.git
cd discfs
sudo docker build -t discfs .
```

Then use `discfs` in place of `ghcr.io/ctrimble/discfs`, in `.env` too, or give
the installer `--image discfs`. Without `git`, use
**Code > Download ZIP** on GitHub, and unpack that on the server.

### Removing it

With the installer:

```sh
sudo sh install.sh --uninstall --state /path/to/state
```

It leaves your rips and `fixes.toml`. For the other ways:

```sh
sudo docker rm -f discfs
sudo umount /path/to/songs/CDs
sudo rmdir /path/to/songs/CDs /path/to/songs
```

`umount` may say it isn't mounted, which is fine. Your rips are as they were.

## Where names come from

| | First of these that's there |
|---|---|
| Album artist | `ALBUMARTIST` tag, cue sheet, `ARTIST` tag, file name |
| Album | `ALBUM` tag, cue sheet, file name |
| Song title | cue sheet, then "Track 1" and so on |
| Song artist | cue sheet, then the album artist |
| Disc number | `DISCNUMBER` tag, "(Disc 2)" in the file name |
| Cover | picture in the FLAC file, front cover first |

File names are read as `Artist - Album (Disc 1).flac`. Year, genre,
MusicBrainz IDs and other tags about the whole disc are passed on to every song.
Covers have to be JPEG or PNG. A `cover.jpg` next to the rip isn't used.

Discs are a set if they have the same artist, different disc numbers, and the
same album name, or the same name before a " - subtitle". Two discs with one
name that aren't a set get "(2)" after the second.

### Correcting names

The best place to fix a name is the rip's own tags. To leave the rip alone, put
it in `fixes.toml` in the state folder (`/path/to/state` above), by file
name. It's picked up within about a minute. If two folders have a file with the
same name, use its place in the rips folder, as in `["Rock/Artist - Album.flac"]`.

```toml
["Artist - Album.flac"]
artist = "The Artist"
album = "The Album"
year = 1997
disc = 1
musicbrainz = "the release's MusicBrainz ID"
songs = ["First song", "Second song"]
```

Every line below the file name is optional.

## If something's wrong

| | |
|---|---|
| "is not a shared mount" when it starts | See [below](#not-a-shared-mount) |
| A disc is missing | `sudo docker logs discfs` says what was skipped, and why. A rip or `.cue` file changed in the last two minutes isn't in yet |
| A disc is one long song | discfs found no cue sheet for it, or the log says that its times don't fit. See [above](#where-should-the-cue-sheet-be) |
| Strange letters in the names | The `.cue` file isn't UTF-8, see [above](#where-should-the-cue-sheet-be) |
| Every song has its own album | Those files are one song each already. Keep them out of the rips folder |
| "Transport endpoint is not connected" | On the server, discfs was killed: `sudo docker restart discfs`. Only inside Plex's or Jellyfin's container: restart that one, and give it `rslave` |
| Plex shows the folder as empty or unavailable | Restart Plex, see [Plex](#plex) |
| A song stops with an error | The rip may be damaged: run `check` on that disc |
| New discs don't appear in Plex | discfs shows them on its own, but Plex still has to scan |

If the folder with the rips goes away (a drive that isn't mounted, say),
discfs keeps showing the albums, so a server doesn't forget them. Playing them
fails until it's back.

For anything else, [open an issue](https://github.com/ctrimble/discfs/issues)
with what `sudo docker logs discfs` says.

### Not a shared mount

Docker may refuse to start discfs with an error like this:

```
path /path/to/songs is mounted on /volume1 but it is not a shared mount
```

Make the place it names shared, and start discfs. The installer does this for you:

```sh
sudo mount --make-shared /volume1; sudo docker start discfs
```

That lasts until the server restarts. So have the same line, without the `sudo`,
run as root at every boot. On a Synology, that's in
**Control Panel > Task Scheduler > Create > Triggered Task**.

## How it differs from trackfs

[trackfs](https://github.com/andresch/trackfs) came first and does the same
basic job. This is about its version 0.2.6. The two share no code.

| | discfs | trackfs |
|---|---|---|
| Folders | Its own `Artist/Album`, from the tags and cue sheets | The ones you have |
| Song files | `101 - First Song.flac` | `Album.flac.#-#.001.First Song.flac` |
| Sets of discs | In one folder | Each disc on its own |
| Opening a song | Made piece by piece as it's read | The whole song is made first, as a temporary file |
| File size | Exact from the start | An estimate until the song has been opened |
| Audio it sends | Uncompressed inside FLAC, so more network traffic | Compressed FLAC |
| Kinds of rip | CD-quality FLAC only | FLAC in other qualities too, and WAV |
| Cue sheet | In the tags, or a `.cue` file with the rip's name or naming it | In the tags, or a `.cue` file with the rip's name |
| Other files | Left out | Shown as they are |

So trackfs is the better choice if you want to keep your own folders, mix rips
with ordinary albums, or have WAV or high-resolution rips.

## Command line

```
discfs list  SOURCE            the folders and songs it would make
discfs check SOURCE            puts each disc's songs back together, and compares them with the rip
discfs mount SOURCE WHERE      mounts it

--only PATTERN             only these files, as in "Example Band*"; can be given more than once
--index FILE               remembers what's on the discs, for a quicker start
--fixes FILE               corrected names
--every SECONDS            between looks for new discs (60)
--preferred-cue tag|file   for rips with a cue sheet inside and a .cue file: which to use (tag)
--version                  which version this is
```

In Docker, `discfs` stands for
`sudo docker run --rm -v /path/to/rips:/discs:ro ghcr.io/ctrimble/discfs`, and
SOURCE is `/discs`.

It also runs without Docker, with Python 3.11 or newer, the `flac` tools, FUSE
and [mfusepy](https://github.com/mxmlnkn/mfusepy) (`pip install mfusepy==3.2.0`).
From this folder, `discfs` is then `python3 -m discfs`. Only root can mount it,
unless `user_allow_other` is on in `/etc/fuse.conf`.

## How it works

Every song is a real FLAC file, with its audio stored uncompressed ("verbatim"
subframes). It takes more room than a normal FLAC, about 1.4 Mbit/s, but only on
the network. In return, the place of every byte is known beforehand. So the size
is right before any audio is read, and a player can jump anywhere: discfs
decodes only that part of the rip, with the `flac` program.

The songs have no MD5 sum of their audio, since that would mean decoding all of
it first. `flac -t` warns about that. Each frame still has its own checksum.

Nothing is cut out between songs. A gap before a song is at the end of the one
before it, and anything before the first song is at its start.

| | |
|---|---|
| `discs.py` | Reads a rip: cue sheet, tags, where the picture is |
| `cues.py` | Reads `.cue` files, and finds the one for a rip |
| `layout.py` | Decides the folders, names, tags and sets |
| `song.py` | Makes the FLAC file of one song, any part of it |
| `library.py` | Looks for new discs, remembers them, applies the fixes |
| `fs.py` | Answers FUSE |

## Tests

```sh
python3 -m unittest discover -s tests -t .
```

They need Python 3.11+ and the `flac` tools, and make their own discs of noise.
GitHub also builds the container for Intel and ARM, mounts it, kills it to see
that it comes back, and tries the installer with the new and the older Compose. [mfusepy](https://github.com/mxmlnkn/mfusepy) (ISC) is only needed to mount.

## Licence

[MIT](LICENSE)
