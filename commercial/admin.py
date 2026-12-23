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
from .private_crypto import (
    CryptoError,
    add_key_to_file,
    init_keyring_file,
    retire_key_from_file,
    rotate_database_keys,
)
from .private_photo import prune_photo_orphans
from .reward_email import (
    SmtpCredentialsError,
    validate_smtp_config,
    write_smtp_credentials_file,
)
from .reward_push import (
    PushCredentialsError,
    validate_push_config,
    write_push_credentials_file,
)
from .reward_sms import (
    SmsCredentialsError,
    validate_sms_config,
    write_sms_credentials_file,
)
from .reward_whatsapp import (
    WhatsAppCredentialsError,
    validate_whatsapp_config,
    write_whatsapp_credentials_file,
)
from .sales_verification import inspect_failed_outbox, reverify_failed_outbox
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
    init_keys = commands.add_parser("init-private-keyring")
    init_keys.add_argument("keyring", type=Path)
    init_keys.add_argument("--key-id", default="k1")
    add_key = commands.add_parser("add-private-key")
    add_key.add_argument("keyring", type=Path)
    add_key.add_argument("key_id")
    add_key.add_argument("--activate", action="store_true")
    rotate = commands.add_parser("rotate-private-keys")
    rotate.add_argument("database", type=Path)
    rotate.add_argument("keyring", type=Path)
    rotate.add_argument("--photos-dir", type=Path, default=None)
    retire = commands.add_parser("retire-private-key")
    retire.add_argument("keyring", type=Path)
    retire.add_argument("database", type=Path)
    retire.add_argument("key_id")
    prune = commands.add_parser("prune-private-photos")
    prune.add_argument("database", type=Path)
    prune.add_argument("photos_dir", type=Path)
    push_init = commands.add_parser("init-push-vapid-keys")
    push_init.add_argument("credentials", type=Path)
    push_init.add_argument("--credential-id", default="v1")
    push_init.add_argument("--force", action="store_true")
    push_check = commands.add_parser("check-push-config")
    push_check.add_argument("config", type=Path)
    smtp_creds = commands.add_parser("set-smtp-credentials")
    smtp_creds.add_argument("credentials", type=Path)
    smtp_creds.add_argument("username")
    smtp_creds.add_argument("--credential-id", default="c1")
    smtp_check = commands.add_parser("check-smtp-config")
    smtp_check.add_argument("config", type=Path)
    sms_creds = commands.add_parser("set-sms-credentials")
    sms_creds.add_argument("credentials", type=Path)
    sms_creds.add_argument("--auth-username", default=None)
    sms_creds.add_argument("--credential-id", default="c1")
    sms_creds.add_argument("--with-webhook-secret", action="store_true")
    sms_check = commands.add_parser("check-sms-config")
    sms_check.add_argument("config", type=Path)
    wa_creds = commands.add_parser("set-whatsapp-credentials")
    wa_creds.add_argument("credentials", type=Path)
    wa_creds.add_argument("--credential-id", default="c1")
    wa_creds.add_argument("--with-app-secret", action="store_true")
    wa_check = commands.add_parser("check-whatsapp-config")
    wa_check.add_argument("config", type=Path)
    outbox_inspect = commands.add_parser("inspect-sales-outbox")
    outbox_inspect.add_argument("database", type=Path)
    outbox_inspect.add_argument("--organization", default=None)
    outbox_reverify = commands.add_parser("reverify-sales-outbox")
    outbox_reverify.add_argument("database", type=Path)
    outbox_reverify.add_argument("organization")
    outbox_reverify.add_argument("--confirm", action="store_true")
    args = parser.parse_args()
    try:
        if args.operation == "init":
            initialize(args.config, args.database, args.origin)
        elif args.operation == "reset-owner":
            password = getpass.getpass("New owner password: ")
            if password != getpass.getpass("Confirm owner password: "):
                parser.error("Passwords did not match")
            reset_owner(args.database, args.organization, args.username, password)
        elif args.operation == "init-private-keyring":
            key_id = init_keyring_file(args.keyring, args.key_id)
            print(f"Initialized private keyring with active key {key_id}")
        elif args.operation == "add-private-key":
            active = add_key_to_file(args.keyring, args.key_id, activate=args.activate)
            print(f"Updated private keyring (active key {active})")
        elif args.operation == "rotate-private-keys":
            counts = rotate_database_keys(
                args.database, args.keyring, photos_dir=args.photos_dir
            )
            print(
                f"Rotated {counts['rotated']} profiles ({counts['already_current']} already current) "
                f"and {counts['photos_rotated']} photos ({counts['photos_already_current']} already current) "
                f"({counts['verifications_rotated']} verifications, "
                f"{counts['suppressions_rotated']} suppressions, "
                f"{counts['push_subscriptions_rotated']} push subscriptions)"
            )
        elif args.operation == "prune-private-photos":
            counts = prune_photo_orphans(
                args.database, args.photos_dir, max_tmp_age_seconds=0
            )
            print(
                f"Active photos: {counts['active']}, removed orphans: {counts['removed_orphans']}, "
                f"removed temp files: {counts['removed_tmp']}, missing files: {counts['missing_files']}"
            )
        elif args.operation == "init-push-vapid-keys":
            cred_id, pub_key = write_push_credentials_file(
                args.credentials,
                credential_id=args.credential_id,
                force=args.force,
            )
            print(
                f"Initialized Web Push VAPID keypair (credential_id {cred_id}, "
                f"public_key_length {len(pub_key)})"
            )
        elif args.operation == "check-push-config":
            cfg = Settings.model_validate_json(args.config.read_bytes())
            summary = validate_push_config(cfg)
            print(json.dumps(summary, indent=2, sort_keys=True))
        elif args.operation == "set-smtp-credentials":
            smtp_password = getpass.getpass("SMTP password: ")
            if not smtp_password:
                parser.error("SMTP password cannot be empty")
            if smtp_password != getpass.getpass("Confirm SMTP password: "):
                parser.error("SMTP passwords did not match")
            cred_id = write_smtp_credentials_file(
                args.credentials,
                args.username,
                smtp_password,
                credential_id=args.credential_id,
            )
            print(f"Updated SMTP credentials (credential_id {cred_id})")
        elif args.operation == "check-smtp-config":
            cfg = Settings.model_validate_json(args.config.read_bytes())
            summary = validate_smtp_config(cfg)
            print(json.dumps(summary, indent=2, sort_keys=True))
        elif args.operation == "set-sms-credentials":
            sms_secret = getpass.getpass("SMS auth secret: ")
            if not sms_secret:
                parser.error("SMS auth secret cannot be empty")
            if sms_secret != getpass.getpass("Confirm SMS auth secret: "):
                parser.error("SMS auth secrets did not match")
            webhook_secret: str | None = None
            if args.with_webhook_secret:
                webhook_secret = getpass.getpass("SMS webhook secret: ")
                if not webhook_secret:
                    parser.error("SMS webhook secret cannot be empty")
                if webhook_secret != getpass.getpass("Confirm SMS webhook secret: "):
                    parser.error("SMS webhook secrets did not match")
            cred_id = write_sms_credentials_file(
                args.credentials,
                sms_secret,
                auth_username=args.auth_username,
                webhook_secret=webhook_secret,
                credential_id=args.credential_id,
            )
            print(f"Updated SMS credentials (credential_id {cred_id})")
        elif args.operation == "check-sms-config":
            cfg = Settings.model_validate_json(args.config.read_bytes())
            summary = validate_sms_config(cfg)
            print(json.dumps(summary, indent=2, sort_keys=True))
        elif args.operation == "set-whatsapp-credentials":
            access_token = getpass.getpass("WhatsApp Cloud API access token: ")
            if not access_token:
                parser.error("WhatsApp access token cannot be empty")
            if access_token != getpass.getpass("Confirm WhatsApp access token: "):
                parser.error("WhatsApp access tokens did not match")
            app_secret: str | None = None
            if args.with_app_secret:
                app_secret = getpass.getpass("Meta App Secret for webhooks: ")
                if not app_secret:
                    parser.error("Meta App Secret cannot be empty")
                if app_secret != getpass.getpass("Confirm Meta App Secret: "):
                    parser.error("Meta App Secrets did not match")
            cred_id = write_whatsapp_credentials_file(
                args.credentials,
                access_token,
                app_secret=app_secret,
                credential_id=args.credential_id,
            )
            print(f"Updated WhatsApp credentials (credential_id {cred_id})")
        elif args.operation == "check-whatsapp-config":
            cfg = Settings.model_validate_json(args.config.read_bytes())
            summary = validate_whatsapp_config(cfg)
            print(json.dumps(summary, indent=2, sort_keys=True))
        elif args.operation == "inspect-sales-outbox":
            items = inspect_failed_outbox(args.database, args.organization)
            print(
                json.dumps(
                    {"count": len(items), "items": items},
                    indent=2,
                    sort_keys=True,
                )
            )
        elif args.operation == "reverify-sales-outbox":
            summary = reverify_failed_outbox(
                args.database, args.organization, confirm=args.confirm
            )
            print(json.dumps(summary, indent=2, sort_keys=True))
            if args.confirm and not summary["ready_to_resume"]:
                parser.exit(1, "Sales outbox re-verification failed closed\n")
        else:
            retire_key_from_file(args.keyring, args.database, args.key_id)
            print(f"Retired private key {args.key_id}")
    except (
        OSError,
        sqlite3.Error,
        CryptoError,
        PushCredentialsError,
        SmsCredentialsError,
        SmtpCredentialsError,
        WhatsAppCredentialsError,
        DatabaseBusy,
        InvalidDatabase,
        ValidationError,
        ValueError,
    ) as exc:
        parser.exit(1, f"Administration failed ({type(exc).__name__})\n")


if __name__ == "__main__":
    main()
