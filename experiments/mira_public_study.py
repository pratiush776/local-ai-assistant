"""One explicitly authorized investigation on an isolated fictional week.

Run after mira_morning.py --discovery --prepare or --persona rowan --prepare.
Stop the preview first.
Use --allow-public-search for one run, or --forget to revoke the cached result.
Pass --projects for an owner goal from the fictional project notebook. With
--projects --assess-only the decision runs locally, with no search permission.
The normal launcher retains its original network restrictions.
"""

import argparse
import os
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    parser.add_argument("--model")
    parser.add_argument("--projects", action="store_true")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--allow-public-search", action="store_true")
    group.add_argument("--forget", action="store_true")
    group.add_argument("--assess-only", action="store_true")
    args = parser.parse_args()
    if args.assess_only and not args.projects:
        parser.error("Local assessment is available with --projects.")
    work = args.profile.resolve()
    path = work / "data/assistant.db"
    if (
        not (work / ".splash-mira").is_file()
        or (work / "connections.json").exists()
        or not path.resolve().is_relative_to(work)
        or not path.is_file()
    ):
        parser.error("Use only an isolated prepared fictional profile.")
    for name in list(os.environ):
        if name.startswith(("ASSISTANT_", "GOOGLE_", "AWS_", "OPENAI_", "ANTHROPIC_")):
            del os.environ[name]
    os.environ.update(
        ASSISTANT_DB_PATH=str(path),
        ASSISTANT_MODEL_SERVER_URL="http://127.0.0.1:11434",
        PYTHON_KEYRING_BACKEND="keyring.backends.fail.Keyring",
        HF_HUB_OFFLINE="1",
    )
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    os.chdir(work)
    from assistant.today import investigation, public_study

    if args.projects:
        status = investigation.prepare(
            path,
            model=args.model,
            allow_public_search=args.allow_public_search,
            forget_only=args.forget,
        )
        print("Project check · " + status)
        return

    ok = public_study.prepare(path, model=args.model, forget_only=args.forget)
    if args.forget:
        print("Public study result removed." if ok else "No prepared week.")
    elif ok:
        print("Saved a checked public example for Today.")
    else:
        print("No new public example saved.")


if __name__ == "__main__":
    main()
