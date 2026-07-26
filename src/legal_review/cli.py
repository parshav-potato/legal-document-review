from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .analysis import ReviewEngine
from .reports import write_report_bundle


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Analyse related legal DOCX files locally.")
    parser.add_argument("documents", nargs="+", help="DOCX documents to analyse")
    parser.add_argument("-o", "--output", default="review-output", help="Output directory")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = ReviewEngine().analyse_paths([Path(path) for path in args.documents])
        html_path, json_path, reviewed_paths = write_report_bundle(result, args.output)
    except (OSError, ValueError) as exc:
        print(f"Analysis failed: {exc}", file=sys.stderr)
        return 2
    summary = result.summary()
    print(f"Analysed {summary['documents']} documents; found {summary['findings']} review items.")
    print(f"HTML: {html_path}")
    print(f"JSON: {json_path}")
    print(f"Reviewed DOCX copies: {len(reviewed_paths)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
