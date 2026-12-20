"""Run the personal app's WebKit host against an isolated temporary profile.

Use `python3 macos/check_onboarding.py /path/to/Splash.app`. The check
never launches the user's app or opens a visible window. It requires the
installed Swift toolchain, a macOS GUI session and the local models.
"""

import argparse
import plistlib
import subprocess
import tempfile
from pathlib import Path


def check(bundle: Path) -> None:
    contents = bundle.resolve() / "Contents"
    resources = contents / "Resources"
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    if (
        info.get("SplashPersonal") is not True
        or not (resources / "launcher/personal.py").is_file()
    ):
        raise SystemExit("Choose a personal Splash.app bundle.")
    here = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix="splash-webkit-") as directory:
        root = Path(directory)
        binary = root / "check"
        subprocess.run(
            [
                "swiftc",
                "-D",
                "SPLASH_ONBOARDING_CHECK",
                "-module-cache-path",
                root / "swift-cache",
                here / "main.swift",
                here / "check_onboarding.swift",
                "-o",
                binary,
            ],
            check=True,
        )
        subprocess.run([binary, resources], cwd=root, check=True, timeout=450)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    check(parser.parse_args().bundle)
