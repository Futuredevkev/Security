"""Provision private configuration and recover an owner from the local console."""

import argparse
import getpass
import json
import os
import secrets
import sqlite3
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from .db import Database, DatabaseBusy, InvalidDatabase
from .models import Password, Settings
from .service import password_hasher
from .store import Store


def initialize(destination: Path, database: Path, origin: str) -> None:
    """Create a new file exclusively. Never send its secrets to standard output."""
    if database.exists() or destination.resolve() == database.resolve():
        raise FileExistsError("Use a fresh database location")
    payload = json.dumps(
        {
            "origin": origin,
            "database": str(database.resolve()),
            "secret": secrets.token_urlsafe(48),
            "setup_token": secrets.token_urlsafe(36),
        },
        indent=2,
    )
    Settings.model_validate_json(payload)
    with os.fdopen(
        os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
        "w",
        encoding="utf-8",
    ) as file:
        file.write(payload + "\n")


def reset_owner(
    database: Path, organization: str, username: str, password: str
) -> None:
    """Replace an owner password and revoke all sessions for that account."""
    validated = TypeAdapter(Password).validate_python(password)
    hashed = password_hasher().hash(validated.get_secret_value())
    with Database(database).transaction(write=True) as conn:
        store = Store(conn)
        owner = store.credentials(organization, username)
        if not owner or owner["role"] != "owner":
            raise ValueError("Unknown owner")
        store.update(
            "users",
            organization,
            owner["id"],
            owner["version"],
            {"password_hash": hashed},
        )
        store.audit(owner, "owner.console_reset", owner["id"])


def main() -> None:
    """Run on a trusted console with the service stopped."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    create = commands.add_parser("init")
    create.add_argument("config", type=Path)
    create.add_argument("database", type=Path)
    create.add_argument("origin")
    reset = commands.add_parser("reset-owner")
    reset.add_argument("database", type=Path)
    reset.add_argument("organization")
    reset.add_argument("username")
    args = parser.parse_args()
    try:
        if args.operation == "init":
            initialize(args.config, args.database, args.origin)
        else:
            password = getpass.getpass("New owner password: ")
            if password != getpass.getpass("Confirm owner password: "):
                parser.error("Passwords did not match")
            reset_owner(args.database, args.organization, args.username, password)
    except (
        OSError,
        sqlite3.Error,
        DatabaseBusy,
        InvalidDatabase,
        ValidationError,
        ValueError,
    ) as exc:
        parser.exit(1, f"Administration failed ({type(exc).__name__})\n")


if __name__ == "__main__":
    main()
