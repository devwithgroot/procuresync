"""Create a local .env with freshly generated demo bearer tokens.

    python scripts/generate_tokens.py            # writes .env from .env.example
    python scripts/generate_tokens.py --force    # overwrite an existing .env
    python scripts/generate_tokens.py --print-render
        # print TOKEN_* lines only, to paste into Render's environment settings

Tokens are random 256-bit values (secrets.token_urlsafe). The script never
prints them unless asked, and .env is git-ignored.
"""

import argparse
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IDENTITIES = [
    "alder_feed",
    "birch_feed",
    "alder_operations",
    "alder_finance",
    "birch_operations",
    "birch_finance",
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--print-render", action="store_true")
    args = parser.parse_args()

    tokens = {f"TOKEN_{name.upper()}": secrets.token_urlsafe(32) for name in IDENTITIES}

    if args.print_render:
        for key, value in tokens.items():
            print(f"{key}={value}")
        return 0

    target = ROOT / ".env"
    if target.exists() and not args.force:
        print(".env already exists; use --force to overwrite", file=sys.stderr)
        return 1

    lines = []
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        key = line.split("=", 1)[0]
        lines.append(f"{key}={tokens[key]}" if key in tokens else line)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {target.name} with {len(tokens)} new tokens (values not shown)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
