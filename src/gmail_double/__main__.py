"""`python -m gmail_double --mailbox <file> [--anchor <YYYY-MM-DD>] [--today <YYYY-MM-DD>]`

Serves the two tools over standard input and output. Everything comes in through the
arguments: nothing is read from the environment. Problems go to standard error.
"""

import argparse
import sys
from datetime import date
from pathlib import Path

from gmail_double.mailbox import Dates, MailboxError, load
from gmail_double.server import serve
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
    args = parser.parse_args(argv)
    try:
        emails = load(args.mailbox)
    except MailboxError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
    serve(Double(emails, Dates(anchor=args.anchor, today=args.today)))


if __name__ == "__main__":
    main()
