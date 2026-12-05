import argparse
import os
import secrets
import sys
from pathlib import Path

from cryptography.fernet import Fernet

KEY_BYTES = 48
WEB_ALIASES = {
    "API_JWT_SECRET": "TESSA_API_JWT_SECRET",
    "API_SERVICE_KEY": "TESSA_SERVICE_KEY",
}


def generate_lines() -> list[str]:
    return [
        f"TESSA_VAULT_KEY={Fernet.generate_key().decode()}",
        f"TESSA_API_JWT_SECRET={secrets.token_urlsafe(KEY_BYTES)}",
        f"TESSA_SIGNING_KEY={secrets.token_urlsafe(KEY_BYTES)}",
        f"TESSA_SERVICE_KEY={secrets.token_urlsafe(KEY_BYTES)}",
    ]


def generate_stack_lines() -> list[str]:
    """The four API values plus the three the web app needs: the same JWT secret and service
    key under the names the web app reads, and its own session secret."""
    lines = generate_lines()
    values = dict(line.split("=", 1) for line in lines)
    aliases = [f"{alias}={values[source]}" for alias, source in WEB_ALIASES.items()]
    return [*lines, *aliases, f"AUTH_SECRET={secrets.token_urlsafe(KEY_BYTES)}"]


def write_file(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(temporary, 0o644)
    temporary.replace(path)


def main() -> int:
    parser = argparse.ArgumentParser(description="Print fresh secrets for a Tessa stack")
    parser.add_argument(
        "--stack",
        action="store_true",
        help="also print the web app's AUTH_SECRET and the names it reads for the shared keys",
    )
    parser.add_argument(
        "--write",
        type=Path,
        help="write the lines to this file instead of printing them (implies --stack)",
    )
    parser.add_argument(
        "--if-missing",
        action="store_true",
        help="with --write: keep the file as it is when it already exists",
    )
    arguments = parser.parse_args()
    if arguments.write is None:
        for line in generate_stack_lines() if arguments.stack else generate_lines():
            print(line)
        return 0
    if arguments.if_missing and arguments.write.exists():
        print(f"{arguments.write} exists, secrets kept", file=sys.stderr)
        return 0
    write_file(arguments.write, generate_stack_lines())
    print(f"secrets written to {arguments.write}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
