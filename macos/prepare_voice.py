"""Fetch only the three pinned files used for Splash's optional English CPU voice."""

from assistant.voice.pocket import assets

if __name__ == "__main__":
    if paths := assets(prepare=True):
        print("Alba is ready.", sum(path.stat().st_size for path in paths), "bytes")
