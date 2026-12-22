"""Build a local Apple silicon app from a production web build."""

import argparse
import importlib.util
import json
import os
import plistlib
import py_compile
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
from contextlib import closing
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "macos"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
sys.path[:0] = [str(HERE), str(ROOT / "experiments")]
import model_engine
import splash_demo as demo


def run(*args, **kwargs):
    subprocess.run(args, cwd=ROOT, check=True, **kwargs)


def install_metadata(folder):
    dist = metadata.distribution("assistant")
    if dist.version != VERSION:
        raise ValueError("Sync the local checkout before packaging.")
    info = folder / f"assistant-{VERSION}.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(dist.read_text("METADATA"))


def runtime(resources, scratch):
    """Keep app dependencies and Python self-contained. No editable install."""
    env = scratch / "dependencies"
    run(
        "uv",
        "sync",
        "--locked",
        "--offline",
        "--no-dev",
        "--extra",
        "voice",
        "--no-install-project",
        env={**os.environ, "UV_PROJECT_ENVIRONMENT": str(env)},
    )
    base = Path(
        subprocess.check_output(
            [env / "bin/python", "-I", "-c", "import sys;print(sys.base_prefix)"],
            text=True,
        ).strip()
    )
    dest = resources / "runtime"
    (dest / "bin").mkdir(parents=True)
    exe = dest / "bin/python3.13"
    shutil.copyfile(base / "bin/python3.13", exe)
    exe.chmod(0o755)
    shutil.copytree(
        base / "lib",
        dest / "lib",
        ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", "site-packages", "pkgconfig"
        ),
    )
    folder = Path("lib/python3.13/site-packages")
    shutil.copytree(
        env / folder,
        dest / folder,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "_virtualenv.*"),
    )
    # Copy distribution metadata without the editable .pth or direct URL.
    install_metadata(dest / folder)
    # The embedded mail server can start another Python from this interpreter.
    # Do not write bytecode into the signed app, including in child processes.
    (dest / folder / "sitecustomize.py").write_text(
        "import sys\nsys.dont_write_bytecode = True\n"
    )
    run(
        exe,
        "-IB",
        "-c",
        "from pathlib import Path;import sys,torch,fastapi,mlx.core;"
        "assert Path(sys.prefix).resolve() == Path(sys.argv[1]).resolve()",
        dest,
    )


def sample(resources, scratch):
    # Generate with the real installed model, then bundle only the new
    # disconnected profile. Never package a session that has been served.
    profile = scratch / "profile"
    cmd = [
        str(resources / "runtime/bin/python3.13"),
        "-IBu",
        str(resources / "experiments/mira_morning.py"),
        str(profile),
        "--persona",
        "maya",
        "--product",
        "--local-project",
        "--model",
        demo.DEFAULT_MODEL,
        "--prepare",
    ]
    with demo.child(cmd, scratch) as prep:
        if prep.wait():
            raise RuntimeError("Could not prepare the sample")
    if (
        not (profile / ".splash-mira").is_file()
        or (profile / "connections.json").exists()
    ):
        raise RuntimeError("Expected a disconnected sample")
    root = resources / "sample"
    (root / "data").mkdir(parents=True)
    (root / ".splash-mira").touch()
    with closing(sqlite3.connect(profile / "data/assistant.db")) as db:
        prefs, state, projects = db.execute(
            "SELECT preferences,state,projects FROM today_preparation WHERE id=1"
        ).fetchone()
        if (
            state != "ready"
            or json.loads(prefs)["topics"]
            or sorted(p["minutes"] for p in json.loads(projects)) != [7, 24]
        ):
            raise RuntimeError("Check the installed model and retry preparation")
        with closing(sqlite3.connect(root / "data/assistant.db")) as dest:
            db.backup(dest)


def build(path, test, personal=False):
    if path.exists() or path.suffix != ".app":
        raise ValueError("Choose a new .app path")
    if not (ROOT / "web/dist/index.html").is_file():
        raise ValueError("Build web/dist first")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".splash-build-", dir=path.parent) as temp:
        scratch = Path(temp)
        bundle = scratch / "Splash.app"
        contents = bundle / "Contents"
        resources = contents / "Resources"
        resources.mkdir(parents=True)
        (contents / "MacOS").mkdir()
        info = {
            "CFBundleIdentifier": "app.splash.local.personal"
            if personal
            else "app.splash.local.preview",
            "SplashPersonal": personal,
            "CFBundleExecutable": "Splash",
            "CFBundleName": "Splash",
            "CFBundleDisplayName": "Splash",
            "CFBundlePackageType": "APPL",
            "CFBundleVersion": "1",
            "CFBundleShortVersionString": VERSION,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "14.0",
            "LSApplicationCategoryType": "public.app-category.productivity",
            "CFBundleIconFile": "Splash.icns",
            "NSPrincipalClass": "NSApplication",
            "NSMicrophoneUsageDescription": "Use the microphone when you speak to Splash.",
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        }
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))
        run("node", HERE / "icon.cjs", scratch / "Splash.iconset")
        run(
            "iconutil",
            "-c",
            "icns",
            scratch / "Splash.iconset",
            "-o",
            resources / "Splash.icns",
        )
        run(
            "swiftc",
            "-O",
            "-target",
            "arm64-apple-macos14",
            "-module-cache-path",
            scratch / "swift-cache",
            HERE / "main.swift",
            "-o",
            contents / "MacOS/Splash",
        )
        shutil.copytree(ROOT / "web/dist", resources / "web/dist")
        for name in ("assistant",) if personal else ("assistant", "gmail_double"):
            shutil.copytree(
                ROOT / "src" / name,
                resources / "src" / name,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "evals"),
            )
        # The production honesty check shares the replay sentence parser.
        for rel in ("__init__.py", "replay/__init__.py", "replay/classify.py"):
            source = Path("src/assistant/evals") / rel
            (resources / source).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / source, resources / source)
        if personal:
            # No demo mail, prepared database, persona packs or sample media.
            for pack in (resources / "src/assistant/today").glob("*.json"):
                pack.unlink()
            files = resources / "launcher"
            files.mkdir()
            shutil.copyfile(HERE / "personal.py", files / "personal.py")
        else:
            files = resources / "experiments"
            shutil.copytree(ROOT / "experiments/demo-media", files / "demo-media")
            for f in ("demo_media.py", "mira_morning.py", "splash_demo.py"):
                shutil.copyfile(ROOT / "experiments" / f, files / f)
            shutil.copyfile(HERE / "session.py", files / "session.py")
        shutil.copyfile(HERE / "local_model.py", files / "local_model.py")
        shutil.copytree(model_engine.fetch(), resources / "engine")
        runtime(resources, scratch)
        if not personal:
            sample(resources, scratch)
        # Spawned helpers can start Python without -B. Cache the bootstrap
        # imports that occur before sitecustomize disables bytecode writes.
        # Include them in the signature and reject any later session writes.
        run(resources / "runtime/bin/python3.13", "-I", "-c", "pass")
        cache = list(resources.rglob("*.pyc"))
        for file in cache:
            source = Path(importlib.util.source_from_cache(str(file)))
            py_compile.compile(
                str(source),
                cfile=str(file),
                dfile=str(source.relative_to(resources)),
                doraise=True,
                invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH,
            )
        run("codesign", "--sign", "-", "--timestamp=none", bundle)
        if test:
            run(
                resources / "runtime/bin/python3.13",
                "-IB",
                HERE / "check.py",
                resources,
            )
        run("codesign", "--verify", "--strict", bundle)
        bundle.rename(path)
        print("Built", path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--check", action="store_true", help="Start and stop the packaged server"
    )
    parser.add_argument(
        "--personal",
        action="store_true",
        help="Build a persistent local workspace instead of a sample",
    )
    args = parser.parse_args()
    build(args.output.resolve(), args.check, args.personal)
