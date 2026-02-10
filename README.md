# Voxcan

Poor man's audiobook server - static audiobook RSS feed generator. Creates podcast-compatible RSS feeds from your audiobook collection. Mostly created by Kimi.

## How It Works

1. Scan your audiobook directory
2. Generate RSS XML feed for each book (compatible with podcast apps)
3. Extract cover art (from external files or embedded metadata)
4. Generate HTML index page for browsing
5. Caddy serves the static files

## Installation

Just clone and run it. Install python3-mutagen for cover art extraction.

## Configuration

Argument `-c` takes json file which looks like:

```json
{
  "scan_path": "/var/audiobooks",
  "output_path": "./out",
  "files_url_path": "/files",
  "base_url": "https://audiobooks.example.com/path/"
}
```

Or, you use environment variables:
- `VOXCAN_SCAN_PATH` - Where your audiobooks are stored
- `VOXCAN_OUTPUT_PATH` - Where to write generated files
- `VOXCAN_FILES_URL_PATH` - URL path prefix for audio files in Caddy
- `VOXCAN_BASE_URL` - Base URL for absolute URLs in RSS feeds (recommended for podcast apps)

Or, explicitly pass commandline arguments.

## Usage

```bash
# Generate static files
python generate.py

# Output goes to ./out/ (or your configured output_path)
# - out/index.html      (browse books, copy feed URLs)
# - out/feeds/*.xml     (RSS feeds for podcast apps)
# - out/covers/*.jpg    (extracted cover art)
```

## Serving

Tested with Caddy server file_server, including with basicauth. (antennapod supports http basic auth)

## Supported Audiobook Structures

| Structure | Result |
|-----------|--------|
| `/books/Dune.m4b` | Single book with 1 chapter |
| `/books/Dune/*.mp3` | Book with multiple chapters (sorted naturally) |
| `/books/Dune/CD1/*.mp3, CD2/*.mp3` | Book with all files gathered recursively |

## Cover Art Detection

1. External files (checked in order):
   - `cover.jpg` / `cover.png`
   - `folder.jpg` / `folder.png`
   - `artwork.jpg` / `artwork.png`
   - `front.jpg` / `front.png`

2. Embedded metadata (requires `mutagen`):
   - MP3/ID3 `APIC` frames
   - MP4/M4B `covr` atoms
   - FLAC `PICTURE` blocks

## Podcast App Setup

1. Open your podcast app (AntennaPod, Podcast Addict, etc.)
2. Add podcast by URL
3. Paste the feed URL from the web interface
4. Example: `https://audiobooks.example.com/feeds/Dune.xml`

## License

MIT
