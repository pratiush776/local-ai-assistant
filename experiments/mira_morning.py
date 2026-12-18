"""Run the fictional morning independently of any existing Splash profile.

From the checkout (using its Python environment), build web/ first. Then run
    python experiments/mira_morning.py /tmp/my-new-mira --prepare
    python experiments/mira_morning.py /tmp/my-new-mira
    python experiments/mira_morning.py /tmp/new-parent --persona rowan --prepare
    python experiments/mira_morning.py /tmp/new-parent --persona rowan
    python experiments/mira_morning.py /tmp/new-film --persona imani --local-project --prepare
    python experiments/mira_morning.py /tmp/new-film --persona imani --local-project
    python experiments/mira_morning.py /tmp/new-swap --persona sol --local-project --prepare
    python experiments/mira_morning.py /tmp/new-swap --persona sol --local-project
    python experiments/mira_morning.py /tmp/new-jules --persona jules --local-project --prepare
    python experiments/mira_morning.py /tmp/new-jules --persona jules --local-project
    python experiments/mira_morning.py /tmp/new-tavi --persona tavi --local-project --prepare
    python experiments/mira_morning.py /tmp/new-tavi --persona tavi --local-project
    python experiments/mira_morning.py /tmp/new-ren --persona ren --local-project --prepare
    python experiments/mira_morning.py /tmp/new-ren --persona ren --local-project
    python experiments/mira_morning.py /tmp/new-maya --persona maya --local-project --product --prepare
    python experiments/mira_morning.py /tmp/new-maya --persona maya --local-project --product
Preparation can use a different installed local model via --model. Serving the
cached exercise is independent of that server. Stop with Control-C.
"""

import argparse
import os
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def product_machine(model):
    from assistant import machine

    installed = machine.load_or_exit()
    if model:
        return replace(installed, chat=replace(installed.chat, default=model))
    return installed


def configure_profile(args, db, connections):
    """Choose profile storage and network policy before importing the app."""
    serving_product = args.product and not args.prepare
    if serving_product:
        # Direct --product runs must have the same isolated home and credentials
        # as runs through the launcher. Python -I omits the script directory.
        sys.path.insert(0, str(ROOT / "experiments"))
        try:
            from splash_demo import profile_environment
        finally:
            sys.path.pop(0)
        env = profile_environment(connections.parent, serving_product=True)
        os.environ.clear()
        os.environ.update(env)
        # Explicit web tools may go online, but keep inference on this Mac.
        os.environ["ASSISTANT_LOCAL_MODELS_ONLY"] = "1"
    else:
        for name in list(os.environ):
            if name.startswith(
                ("ASSISTANT_", "GOOGLE_", "AWS_", "OPENAI_", "ANTHROPIC_")
            ):
                del os.environ[name]
        os.environ["ASSISTANT_OFFLINE"] = "1"
    os.environ.update(
        ASSISTANT_DB_PATH=str(db),
        ASSISTANT_TODAY="2026-12-16",
        ASSISTANT_CLOCK="us",
        ASSISTANT_REMINDER_ALERTS="0",
        ASSISTANT_CONNECTIONS=str(connections),
        ASSISTANT_MODEL_SERVER_URL="http://127.0.0.1:11434",
        PYTHON_KEYRING_BACKEND="keyring.backends.fail.Keyring",
        HF_HUB_OFFLINE="1",
        NO_PROXY="*",
    )

    def local_only(event, fields):
        if event in ("socket.connect", "socket.getaddrinfo"):
            addr = fields[1] if event == "socket.connect" else fields
            if (
                not (args.prepare or args.week)
                or addr[0] != "127.0.0.1"
                or addr[1] != 11434
            ):
                raise PermissionError(
                    "This morning preview has no outbound connections."
                )

    if not serving_product:
        sys.addaudithook(local_only)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "profile", type=Path, help="new directory dedicated to the demo"
    )
    parser.add_argument(
        "--prepare",
        action="store_true",
        help="seed if needed and prepare once, then exit",
    )
    parser.add_argument("--model", help="installed local model to use for preparation")
    parser.add_argument(
        "--persona",
        choices=(
            "mira",
            "rowan",
            "nell",
            "imani",
            "sol",
            "jules",
            "tavi",
            "ren",
            "maya",
        ),
        default="mira",
        help="Choose a separate reviewed fictional week on a new profile.",
    )
    parser.add_argument(
        "--week",
        action="store_true",
        help="Step through a fictional week with on-demand local inference for investigations and questions.",
    )
    parser.add_argument(
        "--research",
        action="store_true",
        help="Use a fresh fictional week with independent local publications and workshop guides.",
    )
    parser.add_argument("--port", type=int, default=8072)
    parser.add_argument(
        "--product",
        action="store_true",
        help="Serve the full app with the isolated Ren profile.",
    )
    parser.add_argument(
        "--decision",
        action="store_true",
        help="Use Mira’s separate Knowledge comparison and a chat scoped to this decision.",
    )
    parser.add_argument(
        "--initiative",
        action="store_true",
        help="Discover questions from Mira’s approved conversation and Knowledge.",
    )
    parser.add_argument(
        "--practical",
        action="store_true",
        help="Check a changing deadline and a possible alternative in the fictional week.",
    )
    parser.add_argument(
        "--equipment",
        action="store_true",
        help="Seed the practical trial with a pickup conflict and a revised delivery cutoff on a fresh profile.",
    )
    parser.add_argument(
        "--continuity",
        action="store_true",
        help="Follow personal projects across days on a fresh fictional profile.",
    )
    parser.add_argument(
        "--discovery",
        action="store_true",
        help="Try the alternate personal week with mixed evidence and missing inputs.",
    )
    parser.add_argument(
        "--local-project",
        action="store_true",
        help="Check projects against approved notes during preparation and clock steps, without web searches.",
    )
    parser.add_argument("--web", type=Path, default=ROOT / "web/dist")
    args = parser.parse_args()
    if args.product and (args.persona not in {"ren", "maya"} or not args.local_project):
        parser.error(
            "Use --persona maya or ren with --local-project for the product demo."
        )
    args.discovery = args.discovery or args.persona != "mira"
    if args.local_project and not args.discovery:
        parser.error("Use --local-project with --discovery or a separate persona.")
    args.continuity = args.continuity or args.discovery
    args.practical = args.practical or args.equipment
    args.initiative = args.initiative or args.practical
    if sum([args.initiative, args.decision, args.continuity]) > 1:
        parser.error("Choose one trial for this profile.")
    args.research = args.research or args.decision or args.initiative or args.continuity
    args.week = args.week or args.research
    work = args.profile.resolve()
    web = args.web.resolve()
    marker = work / ".splash-mira"
    if args.prepare and not work.exists():
        work.mkdir(mode=0o700, parents=True)
        marker.touch(mode=0o600, exist_ok=False)
    if not marker.is_file():
        parser.error("Use --prepare with a new directory for this demo.")
    db = work / "data/assistant.db"
    connections = work / "connections.json"
    if not db.resolve().is_relative_to(work) or connections.exists():
        parser.error("Use an isolated demo profile with no connected accounts.")
    configure_profile(args, db, connections)
    os.chdir(work)
    sys.path.insert(0, str(ROOT / "src"))
    from datetime import datetime

    from assistant.conversations import store as conversations
    from assistant.today import (
        continuity,
        daily,
        decision,
        decision_notes,
        demo_profiles,
        initiative,
        initiative_chat,
        investigation,
        mira,
        morning,
        practical,
        research,
        week,
    )
    from assistant.tools import store

    if store.DB_PATH.resolve() != db:
        parser.error("The demo requires its own database.")
    if db.exists():
        with store.connect() as con:
            if (
                demo_profiles.identity(con) != "demo-" + args.persona
                or decision_notes.product_enabled(con) != args.product
                or decision.enabled(con) != args.decision
                or initiative.enabled(con) != args.initiative
                or continuity.enabled(con) != args.continuity
                or continuity.discovery_enabled(con) != args.discovery
                or practical.enabled(con) != args.practical
            ):
                parser.error("Use a fresh profile or the original profile’s mode.")

    def sample_preparation():
        # Seed only the offline inputs. The same worker reads ordinary
        # conversations and the sample evidence, including on resumed demos.
        with conversations.connect(db) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if daily.read(conn):
                return
            if not decision_notes.product_enabled(conn):
                raise ValueError("Expected the disconnected sample profile.")
            if args.persona == "maya":
                demo_profiles.seed_chat(conn)
            investigation.seed(conn, morning.sample_now(conn))
            daily.configure(conn, daily.Preferences(enabled=True, knowledge=True))
        daily.Worker(db, lambda: args.model).run()

    if args.prepare:
        if not db.exists():
            mira.seed(profile="demo-" + args.persona)
        if args.week:
            week.seed(db, deeper=args.research)
            if args.continuity:
                continuity.seed(
                    db,
                    datetime.combine(week.FIRST, week.OPENING),
                    discovery=args.discovery,
                    product=args.product,
                )
            if args.decision:
                decision.seed(db, datetime.combine(week.FIRST, week.OPENING))
            if args.initiative:
                initiative.seed(db, datetime.combine(week.FIRST, week.OPENING))
            if args.practical:
                practical.seed(db, equipment=args.equipment)
        if args.product:
            sample_preparation()
            return
        # Establish the profile mode before the first interruptible model call.
        ready = mira.prepare(db, model=args.model)
        if args.week:
            at = datetime.fromisoformat(morning.access(db).morning.at)
            week.prepare(db, at.date(), model=args.model)
            if args.continuity and at.date() != week.MISSED:
                continuity.prepare(db, at, model=args.model)
            if args.decision and at.date() != week.MISSED:
                decision.prepare(db, at, model=args.model)
            if args.initiative and at.date() != week.MISSED:
                initiative.prepare(db, at, model=args.model)
                if args.practical:
                    practical.prepare(db, at, model=args.model)
            if args.local_project:
                decision_kind = investigation.prepare(
                    db, model=args.model, publish_local=True
                )
                print("Local project", decision_kind)
            trial = morning.access(db).morning
            print(
                "Overnight checks",
                trial.night_status,
                [f.kind for f in trial.findings or []],
            )
        if args.persona == "mira":
            print(
                "Practice ready."
                if ready
                else "Only the brief is available. Retry preparation when the model is available."
            )
        return
    if not db.is_file() or not (web / "index.html").is_file():
        parser.error("Prepare the demo and build the web app first.")
    import uvicorn

    from assistant import machine
    from assistant.api import app

    if args.product:
        sample_preparation()
    current = morning.access(db, product=args.product)
    if bool(current.morning.night_status) != args.week:
        parser.error("Use the same --week option for preparation and serving.")
    if args.week:
        with store.connect() as con:
            if research.enabled(con) != args.research:
                parser.error(
                    "Use the same --research option for preparation and serving."
                )

    def reply(text: str) -> str:
        return morning.decision_answer(db, text, model=args.model)

    def discuss(thread_id: str, text: str) -> str:
        return initiative_chat.answer(db, thread_id, text, model=args.model)

    def pin_morning(at: str) -> None:
        moment = datetime.fromisoformat(at)
        os.environ["ASSISTANT_TODAY"] = moment.date().isoformat()
        if args.product:
            os.environ["ASSISTANT_LOCAL_TIME"] = moment.time().isoformat()

    if args.week:
        pin_morning(current.morning.at)
    installed = product_machine(args.model) if args.product else machine.Machine()
    if args.product:
        from assistant.today import demo_mail

        sys.path.insert(0, str(ROOT / "experiments"))
        try:
            import demo_media
        finally:
            sys.path.pop(0)
        demo_mail.seed(work, current.morning)
        demo_media.seed(work, installed)

    api = app.create_app(
        db_path=db,
        web_dist=web,
        machine=installed,
        morning_demo=True,
        product_demo=args.product,
        decision_answer=reply if args.decision else None,
        initiative_answer=discuss
        if not args.product and (args.initiative or args.continuity)
        else None,
    )
    # The full app follows model changes made in Settings.
    api.state.week_model = None if args.product else args.model
    api.state.shared_preparation = args.product
    api.state.local_project = args.local_project
    if args.week:
        # This launcher owns a single fictional profile in its own process.
        api.state.pin_morning = pin_morning
    print(f"Open http://127.0.0.1:{args.port}/today · fictional data")
    uvicorn.run(
        api,
        host="127.0.0.1",
        port=args.port,
        lifespan="on" if args.product else "off",
        timeout_graceful_shutdown=1,
        access_log=False,
    )


if __name__ == "__main__":
    main()
