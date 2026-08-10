"""Command line entry point: `sqlriver [files...]` or stdin -> stdout."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sqlriver import format_sql, __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="sqlriver",
        description="Format SQL in sqlstyle.guide river style (powered by sqlglot).",
    )
    parser.add_argument("files", nargs="*", help="SQL files (default: read stdin)")
    parser.add_argument("--dialect", "-d", default=None,
                        help="sqlglot dialect, e.g. bigquery, postgres, snowflake")
    parser.add_argument("--in-place", "-i", action="store_true",
                        help="rewrite files instead of printing")
    parser.add_argument("--check", action="store_true",
                        help="exit 1 if any input is not already formatted")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)

    changed = False

    def run(text: str, name: str) -> str:
        nonlocal changed
        out = format_sql(text, dialect=args.dialect)
        if out != text:
            changed = True
            if args.check:
                print(f"would reformat {name}", file=sys.stderr)
        return out

    if not args.files:
        out = run(sys.stdin.read(), "<stdin>")
        if not args.check:
            sys.stdout.write(out)
    else:
        for f in args.files:
            path = Path(f)
            out = run(path.read_text(), f)
            if args.check:
                continue
            if args.in_place:
                path.write_text(out)
            else:
                sys.stdout.write(out)

    return 1 if (args.check and changed) else 0


if __name__ == "__main__":
    raise SystemExit(main())
