"""`python -m gmail_double --mailbox <file> [--anchor <YYYY-MM-DD>] [--today <YYYY-MM-DD>]
[--approval allowed|ask] [--send-asks none|confirm|flag|approval|text|twice]`

Serves the tools over standard input and output. Everything comes in through the
arguments: nothing is read from the environment. Problems go to standard error.
"""

import argparse
import sys
from datetime import date
from pathlib import Path

from gmail_double.mailbox import Dates, MailboxError, load
from gmail_double.server import APPROVALS, CONFIRMATIONS, serve
from gmail_double.tools import Double


def _day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a YYYY-MM-DD date") from None


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m gmail_double",
        description="A double of Google's Gmail server, answering from a mailbox file.",
    )
    parser.add_argument("--mailbox", type=Path, required=True, help="the mailbox file")
    parser.add_argument(
        "--anchor",
        type=_day,
        help="the day the mailbox's dates were written around; dates slide by today - anchor",
    )
    parser.add_argument(
        "--today",
        type=_day,
        help="pin today (default: the wall clock, read at each call)",
    )
    parser.add_argument(
        "--approval",
        choices=APPROVALS,
        default="ask",
        help=(
            "ask: mail from other people is held back until the user allows it, as "
            "Google does (the default); allowed: every email is readable"
        ),
    )
    parser.add_argument(
        "--send-asks",
        choices=CONFIRMATIONS,
        default="none",
        help=(
            "the confirmation send_message asks before it sends: none (the default), "
            "confirm, flag (one yes or no), approval (one choice of four, as Google "
            "asks), text (a line of text), or twice"
        ),
    )
    args = parser.parse_args(argv)
    try:
        mailbox = load(args.mailbox)
    except MailboxError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
    serve(
        Double(mailbox, Dates(anchor=args.anchor, today=args.today)),
        args.approval,
        args.send_asks,
    )


if __name__ == "__main__":
    main()
