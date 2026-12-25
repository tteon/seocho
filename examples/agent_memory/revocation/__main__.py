"""Generate a self-contained report from the local recipient's committed jobs."""

import argparse
from pathlib import Path

from .recipient import encode
from .replay import replay


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--html", type=Path, help="Create an offline report in a new file"
    )
    args = parser.parse_args()
    data = replay()
    if args.html:
        template = Path(__file__).with_name("review.html").read_text(encoding="utf-8")
        with args.html.open("x", encoding="utf-8") as f:
            f.write(
                template.replace("/*RESULTS*/", encode(data).replace("<", r"\u003c"))
            )
        print(f"Open {args.html} in a browser.")
    else:
        print(encode(data))


if __name__ == "__main__":
    main()
