"""Print a bcrypt hash for ADMIN_PASSWORD_HASH.

Usage: python -m scripts.hash_password
"""

from __future__ import annotations

import getpass
import sys

import bcrypt

MIN_LENGTH = 12
MAX_BYTES = 72  # bcrypt ignores anything after this


def main() -> None:
    """Ask for a password twice and print its hash."""
    password = getpass.getpass("Dashboard password: ")
    if len(password) < MIN_LENGTH or len(password.encode()) > MAX_BYTES:
        sys.exit(f"Use at least {MIN_LENGTH} characters and at most {MAX_BYTES} bytes.")
    if password != getpass.getpass("Repeat password: "):
        sys.exit("Passwords do not match.")
    hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
    # Single quotes stop docker compose from expanding the $ signs in the hash.
    sys.stdout.write(f"ADMIN_PASSWORD_HASH='{hashed}'\n")


if __name__ == "__main__":
    main()
