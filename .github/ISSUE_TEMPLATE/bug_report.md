---
name: Something's wrong
about: A disc is missing, a song won't play, or discfs won't start
---

**What happened, and what did you expect?**

**Which version?** `sudo docker run --rm ghcr.io/ctrimble/discfs --version`

**What `sudo docker logs discfs` says**

```

```

**Your setup:** the server or NAS and its system, and Plex, Jellyfin or
something else. Does that run in a container?

**If it's about one disc:** what `metaflac --list --block-type=STREAMINFO disc.flac`
and `metaflac --show-tag=CUESHEET disc.flac` print, and its `.cue` file if it has one.
