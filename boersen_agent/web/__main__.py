"""Command line for the web view.

    python -m boersen_agent.web hash-password            # prints a password hash for BOERSEN_WEB_PASSWORD_HASH
    python -m boersen_agent.web serve --config config.toml --host <LAN-address> --port 8080
"""
from __future__ import annotations

import argparse
import getpass
import sys

from .. import config
from . import auth


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="boersen_agent.web")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hash-password", help="print a password hash for BOERSEN_WEB_PASSWORD_HASH")
    s = sub.add_parser("serve", help="serve the web view on the LAN (read-only)")
    s.add_argument("--config", default="config.toml")
    s.add_argument("--host", default="127.0.0.1", help="LAN address to bind; 127.0.0.1 by default")
    s.add_argument("--port", type=int, default=8080)
    args = p.parse_args(argv)
    if args.cmd == "hash-password":
        password = getpass.getpass("New web password: ")
        if password != getpass.getpass("Repeat: "):
            print("The passwords do not match.", file=sys.stderr)
            return 1
        print(auth.hash_password(password))
        return 0
    import uvicorn  # imported here so the rest of the package works without the server installed
    from .app import create_app
    cfg = config.load(args.config)
    uvicorn.run(create_app(cfg), host=args.host, port=args.port, proxy_headers=False, server_header=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
