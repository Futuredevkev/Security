"""Serve commercial administration through TLS or a local HTTPS gateway."""

import argparse
import logging
import os
from pathlib import Path

import uvicorn
from pydantic import ValidationError

from .api import create_app
from .models import Settings


def main() -> None:
    """Load a private JSON file and run one bounded local worker."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("settings", type=Path)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--cert", type=Path)
    parser.add_argument("--key", type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    if bool(args.cert) != bool(args.key) or (
        not args.cert and args.host != "127.0.0.1"
    ):
        parser.error("Direct network access requires a TLS certificate and private key")
    if not 1 <= args.port <= 65535:
        parser.error("Invalid port")
    logging.basicConfig(level=logging.INFO)
    if not (Path(__file__).parent / "web" / "dist" / "index.html").is_file():
        parser.error("Build the commercial web application before starting")
    if os.name == "posix":
        os.umask(0o077)
    try:
        config = Settings.model_validate_json(args.settings.read_bytes())
    except (OSError, ValidationError):
        parser.error("Unreadable or invalid commercial configuration")
    uvicorn.run(
        create_app(config),
        host=args.host,
        ssl_certfile=args.cert,
        ssl_keyfile=args.key,
        server_header=False,
        backlog=64,
        port=args.port,
        proxy_headers=False,
        access_log=False,
        limit_concurrency=32,
        timeout_keep_alive=5,
        timeout_graceful_shutdown=10,
    )


if __name__ == "__main__":
    main()
