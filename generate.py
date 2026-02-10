#!/usr/bin/env python3
"""
Voxcan - Static Audiobook RSS Feed Generator
Generates static RSS feeds and HTML index for audiobooks.
Designed to be served by Caddy/Nginx as static files.
"""

import argparse
import json
import os
import re
import shutil
import sys
import urllib.parse
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import List, Optional, Dict, Tuple

# Optional dependency for metadata extraction
try:
    from mutagen import File as MutagenFile
    from mutagen.mp3 import MP3
    from mutagen.mp4 import MP4
    from mutagen.flac import FLAC
    HAS_MUTAGEN = True
except ImportError:
    HAS_MUTAGEN = False

# Default configuration
DEFAULT_CONFIG = {
    "scan_path": "/var/audiobooks",
    "output_path": "./out",
    "files_url_path": "/files",  # URL path where Caddy serves audio files
    "base_url": "",  # Base URL for RSS feeds (e.g., "https://audiobooks.example.com")
    "cover_names": ["cover.jpg", "cover.png", "folder.jpg", "folder.png",
                    "artwork.jpg", "artwork.png", "front.jpg", "front.png"],
}

# Audio file extensions
AUDIO_EXTS: set = {'.mp3', '.m4b', '.m4a', '.aac', '.ogg', '.flac', '.wav', '.wma'}


class Book:
    """Represents an audiobook (single file or folder with multiple files)"""

    def __init__(self, title: str, path: Path, files: List[Path], scan_root: Path):
        self.title = title
        self.path = path  # Path to book (file or directory)
        self.files = files  # List of audio files, sorted
        self.scan_root = scan_root
        self.cover_data: Optional[bytes] = None
        self.cover_ext: str = ".jpg"
        self._find_cover()

    def _find_cover(self):
        """Find cover art - external file first, then embedded in first audio file"""
        # 1. Look for external cover files
        search_dir = self.path.parent if self.path.is_file() else self.path

        for cover_name in self.config["cover_names"]:
            cover_path = search_dir / cover_name
            if cover_path.exists():
                try:
                    self.cover_data = cover_path.read_bytes()
                    self.cover_ext = ".png" if cover_name.endswith(".png") else ".jpg"
                    return
                except Exception:
                    pass

        # 2. Try to extract embedded cover from first audio file
        if HAS_MUTAGEN and self.files:
            self._extract_embedded_cover(self.files[0])

    def _extract_embedded_cover(self, audio_path: Path):
        """Extract cover art from audio file metadata"""
        try:
            audio = MutagenFile(str(audio_path))
            if audio is None:
                return

            # MP3/ID3
            if isinstance(audio, MP3) and audio.tags:
                for tag in audio.tags.values():
                    if tag.FrameID == "APIC":
                        self.cover_data = tag.data
                        self.cover_ext = ".png" if "png" in tag.mime else ".jpg"
                        return

            # MP4/M4B/M4A
            elif isinstance(audio, MP4) and audio.tags:
                covr = audio.tags.get("covr")
                if covr:
                    cover = covr[0]
                    self.cover_data = cover
                    # Check magic bytes to determine format
                    if cover.startswith(b'\x89PNG'):
                        self.cover_ext = ".png"
                    else:
                        self.cover_ext = ".jpg"
                    return

            # FLAC
            elif isinstance(audio, FLAC):
                if audio.pictures:
                    pic = audio.pictures[0]
                    self.cover_data = pic.data
                    self.cover_ext = ".png" if "png" in pic.mime else ".jpg"
                    return

        except Exception as e:
            print(f"  Warning: Could not extract cover from {audio_path}: {e}", file=sys.stderr)

    @property
    def slug(self) -> str:
        """URL-safe filename for this book's feed"""
        if self.path.is_file():
            name = self.path.stem
        else:
            name = self.path.name
        # URL-safe slug: replace spaces with dashes, keep alphanumeric
        slug = re.sub(r'[^\w\s-]', '', name).strip()
        slug = re.sub(r'[-\s]+', '-', slug)
        return slug

    @property
    def cover_filename(self) -> str:
        """Filename for extracted cover"""
        return f"{self.slug}{self.cover_ext}"

    @property
    def config(self) -> Dict:
        """Access global config (stored as class attr)"""
        return Book._config


# Attach config to class for easy access
Book._config = DEFAULT_CONFIG


def natural_sort_key(path: Path) -> List:
    """
    Natural sort key for filenames.
    'Chapter 10' comes after 'Chapter 9', not after 'Chapter 1'
    """
    name = path.name
    # Split into parts of digits and non-digits
    parts = re.split(r'(\d+)', name.lower())
    # Convert digit parts to integers for numeric sorting
    result = []
    for part in parts:
        if part.isdigit():
            result.append(int(part))
        else:
            result.append(part)
    return result


def is_audio_file(path: Path) -> bool:
    """Check if path is an audio file we support"""
    return path.suffix.lower() in AUDIO_EXTS


def scan_books(root_path: Path, config: Dict) -> List[Book]:
    """
    Scan directory for audiobooks.

    A book is either:
    - A single audio file
    - A directory containing one or more audio files (recursively gathered)
    """
    if not root_path.exists():
        print(f"Error: Scan path does not exist: {root_path}", file=sys.stderr)
        return []

    Book._config = config  # Set config for Book instances
    books = []

    def scan_directory(dir_path: Path) -> List[Path]:
        """Recursively find all audio files in directory"""
        audio_files = []
        try:
            for entry in dir_path.iterdir():
                if entry.is_file() and is_audio_file(entry):
                    audio_files.append(entry)
                elif entry.is_dir():
                    audio_files.extend(scan_directory(entry))
        except PermissionError:
            pass
        return audio_files

    # Scan root level
    try:
        for entry in root_path.iterdir():
            if entry.is_file() and is_audio_file(entry):
                books.append(Book(
                    title=entry.stem,
                    path=entry,
                    files=[entry],
                    scan_root=root_path
                ))
            elif entry.is_dir():
                audio_files = scan_directory(entry)
                if audio_files:
                    audio_files.sort(key=natural_sort_key)
                    books.append(Book(
                        title=entry.name,
                        path=entry,
                        files=audio_files,
                        scan_root=root_path
                    ))
    except Exception as e:
        print(f"Error scanning {root_path}: {e}", file=sys.stderr)

    books.sort(key=lambda b: b.title.lower())
    return books


def get_mime_type(path: Path) -> str:
    """Get MIME type for audio file"""
    ext = path.suffix.lower()
    mime_types = {
        '.mp3': 'audio/mpeg',
        '.m4b': 'audio/mp4',
        '.m4a': 'audio/mp4',
        '.aac': 'audio/aac',
        '.ogg': 'audio/ogg',
        '.flac': 'audio/flac',
        '.wav': 'audio/wav',
        '.wma': 'audio/x-ms-wma',
    }
    return mime_types.get(ext, 'audio/mpeg')


def format_duration(seconds: int) -> str:
    """Format seconds as HH:MM:SS for iTunes duration tag"""
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    secs = seconds % 60
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def escape_xml(text: str) -> str:
    """Escape XML special characters"""
    return (text
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;"))


def escape_html(text: str) -> str:
    """Escape HTML special characters"""
    return (text
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;"))


def generate_rss(book: Book, files_url_path: str, base_url: str = "") -> str:
    """Generate podcast RSS feed XML for a book"""

    # Build URLs - use absolute URLs if base_url is provided, otherwise relative
    if base_url:
        # Ensure base_url has protocol (default to https:// if missing)
        base = base_url.rstrip('/')
        if not base.startswith(('http://', 'https://')):
            base = f"https://{base}"
        feed_url = f"{base}/feeds/{book.slug}.xml"
        cover_url = f"{base}/covers/{book.cover_filename}" if book.cover_data else ""
        file_url_prefix = f"{base}{files_url_path.rstrip('/')}/"
    else:
        # Fallback to relative URLs for subdirectory hosting support
        base = ""
        feed_url = f"{book.slug}.xml"
        cover_url = f"../covers/{book.cover_filename}" if book.cover_data else ""
        file_url_prefix = "../files/"

    # Use the first file's mtime as base time, then offset by index for ordering
    # This ensures items are sorted by filename order, not modification time
    base_mtime = 0
    if book.files:
        try:
            base_mtime = book.files[0].stat().st_mtime
        except:
            base_mtime = datetime.now(timezone.utc).timestamp()

    base_datetime = datetime.fromtimestamp(base_mtime, tz=timezone.utc)
    pub_date = base_datetime.strftime("%a, %d %b %Y %H:%M:%S GMT")

    items_xml = []
    for i, file_path in enumerate(book.files, 1):
        # Calculate relative path from scan root for file URL
        try:
            rel_path = file_path.relative_to(book.scan_root)
        except ValueError:
            rel_path = file_path.name

        # Build file URL - encode the path but not the full URL
        rel_path_quoted = urllib.parse.quote(str(rel_path), safe='/')
        file_url = f"{file_url_prefix}{rel_path_quoted}"
        file_size = file_path.stat().st_size if file_path.exists() else 0
        mime_type = get_mime_type(file_path)
        episode_title = file_path.stem

        # Generate a stable GUID (doesn't change if file URL changes)
        # Use book slug + file index for stability
        guid = f"{book.slug}-{i}"

        # Try to get duration
        duration_secs = 0
        if HAS_MUTAGEN:
            try:
                audio = MutagenFile(str(file_path))
                if audio and audio.info:
                    duration_secs = int(audio.info.length)
            except:
                pass

        # Format item pub date - offset by index from base time to maintain filename order
        # This ensures chapters appear in filename order regardless of file modification times
        item_datetime = base_datetime + timedelta(minutes=i-1)
        item_pub_date = item_datetime.strftime("%a, %d %b %Y %H:%M:%S GMT")

        duration_tag = f"\n      <itunes:duration>{format_duration(duration_secs)}</itunes:duration>" if duration_secs else ""

        # Build episode link (same as file URL)
        episode_link = file_url

        items_xml.append(f"""    <item>
      <title>{escape_xml(episode_title)}</title>
      <link>{episode_link}</link>
      <enclosure url="{file_url}" length="{file_size}" type="{mime_type}" />{duration_tag}
      <guid isPermaLink="false">{guid}</guid>
      <pubDate>{item_pub_date}</pubDate>
    </item>""")

    cover_tag = f'\n    <itunes:image href="{cover_url}" />' if cover_url else ""

    # Build atom:self link (required for podcast apps)
    atom_self_link = f'<atom:link href="{feed_url}" rel="self" type="application/rss+xml" />'

    rss = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" xmlns:atom="http://www.w3.org/2005/Atom" version="2.0">
  <channel>
    <title>{escape_xml(book.title)}</title>
    <link>{feed_url}</link>
    {atom_self_link}
    <description>Audiobook: {escape_xml(book.title)}</description>
    <language>en</language>
    <itunes:category text="Arts" />
    <itunes:explicit>false</itunes:explicit>{cover_tag}
    <pubDate>{pub_date}</pubDate>
{chr(10).join(items_xml)}
  </channel>
</rss>
"""
    return rss


def generate_index(books: List[Book]) -> str:
    """Generate HTML index page"""

    book_cards = []
    for book in books:
        feed_url = f"feeds/{book.slug}.xml"
        cover_url = f"covers/{book.cover_filename}" if book.cover_data else ""

        cover_html = f'<img src="{cover_url}" alt="" loading="lazy">' if cover_url else '<div class="no-cover">📖</div>'

        book_cards.append(f"""
    <div class="book" data-title="{escape_html(book.title.lower())}">
      <div class="cover">{cover_html}</div>
      <div class="info">
        <h3>{escape_html(book.title)}</h3>
        <div class="actions">
          <button class="btn-copy" data-feed="{escape_html(feed_url)}">Copy Feed URL</button>
          <a href="{feed_url}" class="btn-view" target="_blank">View RSS</a>
        </div>
      </div>
    </div>
""")

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Audiobooks</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #1a1a2e;
      color: #eee;
      padding: 2rem 1rem;
      max-width: 1200px;
      margin: 0 auto;
    }}
    h1 {{ margin-bottom: 1.5rem; color: #fff; }}
    .search {{
      width: 100%;
      padding: 0.75rem 1rem;
      font-size: 1rem;
      border: 1px solid #333;
      border-radius: 8px;
      background: #16213e;
      color: #fff;
      margin-bottom: 1.5rem;
    }}
    .search:focus {{ outline: none; border-color: #e94560; }}
    .books {{
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
      gap: 1.5rem;
    }}
    .book {{
      background: #16213e;
      border-radius: 12px;
      overflow: hidden;
      transition: transform 0.2s;
    }}
    .book:hover {{ transform: translateY(-4px); }}
    .cover {{
      aspect-ratio: 1;
      background: #0f3460;
      display: flex;
      align-items: center;
      justify-content: center;
    }}
    .cover img {{ width: 100%; height: 100%; object-fit: cover; }}
    .no-cover {{ font-size: 4rem; }}
    .info {{ padding: 1rem; }}
    .info h3 {{
      font-size: 1rem;
      margin-bottom: 0.75rem;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}
    .actions {{ display: flex; gap: 0.5rem; }}
    .btn-copy, .btn-view {{
      flex: 1;
      padding: 0.5rem;
      border: none;
      border-radius: 6px;
      font-size: 0.875rem;
      cursor: pointer;
      text-decoration: none;
      text-align: center;
    }}
    .btn-copy {{
      background: #e94560;
      color: #fff;
    }}
    .btn-copy:hover {{ background: #c73e54; }}
    .btn-copy.copied {{ background: #4caf50; }}
    .btn-view {{
      background: #0f3460;
      color: #fff;
    }}
    .btn-view:hover {{ background: #1a4a7a; }}
    .stats {{
      margin-top: 2rem;
      padding-top: 1rem;
      border-top: 1px solid #333;
      color: #888;
      font-size: 0.875rem;
    }}
  </style>
</head>
<body>
  <h1>📚 Audiobooks</h1>
  <input type="search" class="search" placeholder="Search books..." id="search">
  <div class="books" id="books">
    {''.join(book_cards)}
  </div>
  <div class="stats">
    {len(books)} books found
    {' • Cover extraction: mutagen available' if HAS_MUTAGEN else ' • Cover extraction: external files only (pip install mutagen for embedded)'}
  </div>
  <script>
    // Copy to clipboard
    document.querySelectorAll('.btn-copy').forEach(btn => {{
      btn.addEventListener('click', async () => {{
        const feedUrl = new URL(btn.dataset.feed, location.href).href;
        try {{
          await navigator.clipboard.writeText(feedUrl);
          btn.textContent = 'Copied!';
          btn.classList.add('copied');
          setTimeout(() => {{
            btn.textContent = 'Copy Feed URL';
            btn.classList.remove('copied');
          }}, 2000);
        }} catch (err) {{
          const input = document.createElement('input');
          input.value = feedUrl;
          document.body.appendChild(input);
          input.select();
          document.execCommand('copy');
          document.body.removeChild(input);
          btn.textContent = 'Copied!';
          setTimeout(() => btn.textContent = 'Copy Feed URL', 2000);
        }}
      }});
    }});

    // Search filter
    const search = document.getElementById('search');
    const booksContainer = document.getElementById('books');
    const allBooks = Array.from(booksContainer.children);

    search.addEventListener('input', (e) => {{
      const term = e.target.value.toLowerCase();
      allBooks.forEach(book => {{
        const title = book.dataset.title;
        book.style.display = title.includes(term) ? '' : 'none';
      }});
    }});
  </script>
</body>
</html>
"""
    return html


def main():
    """Main entry point"""
    # Parse command line arguments
    parser = argparse.ArgumentParser(
        description="Voxcan - Static Audiobook RSS Feed Generator",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Configuration priority (highest to lowest):
  1. Command line arguments
  2. Environment variables (VOXCAN_SCAN_PATH, VOXCAN_OUTPUT_PATH, VOXCAN_FILES_URL_PATH, VOXCAN_BASE_URL)
  3. config.json file
  4. Default values
"""
    )
    parser.add_argument(
        "-s", "--scan-path",
        help="Path to scan for audiobooks (default: /var/audiobooks)"
    )
    parser.add_argument(
        "-o", "--output-path",
        help="Output directory for generated files (default: ./out)"
    )
    parser.add_argument(
        "-u", "--files-url-path",
        help="URL path where audio files are served (default: /files)"
    )
    parser.add_argument(
        "-b", "--base-url",
        help="Base URL for RSS feeds (e.g., https://audiobooks.example.com)"
    )
    parser.add_argument(
        "-c", "--config",
        default="config.json",
        help="Path to config file (default: config.json)"
    )
    args = parser.parse_args()

    # Load config
    config = DEFAULT_CONFIG.copy()

    # Load from config file if exists
    config_file = Path(args.config)
    if config_file.exists():
        try:
            with open(config_file) as f:
                config.update(json.load(f))
        except Exception as e:
            print(f"Warning: Could not load {config_file}: {e}", file=sys.stderr)

    # Override with environment variables
    if "VOXCAN_SCAN_PATH" in os.environ:
        config["scan_path"] = os.environ["VOXCAN_SCAN_PATH"]
    if "VOXCAN_OUTPUT_PATH" in os.environ:
        config["output_path"] = os.environ["VOXCAN_OUTPUT_PATH"]
    if "VOXCAN_FILES_URL_PATH" in os.environ:
        config["files_url_path"] = os.environ["VOXCAN_FILES_URL_PATH"]
    if "VOXCAN_BASE_URL" in os.environ:
        config["base_url"] = os.environ["VOXCAN_BASE_URL"]

    # Override with command line arguments
    if args.scan_path:
        config["scan_path"] = args.scan_path
    if args.output_path:
        config["output_path"] = args.output_path
    if args.files_url_path:
        config["files_url_path"] = args.files_url_path
    if args.base_url:
        config["base_url"] = args.base_url

    scan_path = Path(config["scan_path"])
    output_path = Path(config["output_path"])

    # Validate
    if not scan_path.exists():
        print(f"Error: Scan path does not exist: {scan_path}", file=sys.stderr)
        print("Set --scan-path, VOXCAN_SCAN_PATH, or edit config.json", file=sys.stderr)
        sys.exit(1)

    # Create output directories
    feeds_dir = output_path / "feeds"
    covers_dir = output_path / "covers"
    feeds_dir.mkdir(parents=True, exist_ok=True)
    covers_dir.mkdir(parents=True, exist_ok=True)

    print(f"Scanning {scan_path}...")
    books = scan_books(scan_path, config)
    print(f"Found {len(books)} audiobooks")

    # Generate RSS feeds
    print("Generating RSS feeds...")
    for book in books:
        rss = generate_rss(book, config["files_url_path"], config.get("base_url", ""))
        feed_path = feeds_dir / f"{book.slug}.xml"
        with open(feed_path, 'w', encoding='utf-8') as f:
            f.write(rss)

    # Generate covers
    print("Extracting covers...")
    cover_count = 0
    for book in books:
        if book.cover_data:
            cover_path = covers_dir / book.cover_filename
            with open(cover_path, 'wb') as f:
                f.write(book.cover_data)
            cover_count += 1

    # Generate index
    print("Generating index...")
    html = generate_index(books)
    index_path = output_path / "index.html"
    with open(index_path, 'w', encoding='utf-8') as f:
        f.write(html)

    # Summary
    print(f"\nGenerated:")
    print(f"  - {len(books)} RSS feeds in {feeds_dir}/")
    print(f"  - {cover_count} cover images in {covers_dir}/")
    print(f"  - Index: {index_path}")
    print(f"\nCaddy config:")
    print(f"  root * {output_path.absolute()}")
    print(f"  file_server")

    if not HAS_MUTAGEN:
        print(f"\nNote: mutagen not installed. Install with: pip install mutagen")
        print("This enables embedded cover art and duration extraction.")


if __name__ == "__main__":
    main()
