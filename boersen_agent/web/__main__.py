"""Command line for the web view.

    python -m boersen_agent.web hash-password            # prints a password hash for BOERSEN_WEB_PASSWORD_HASH
    python -m boersen_agent.web serve --config config.toml --host <LAN-address> --port 8080
"""
from __future__ import annotations

import argparse
import getpass
import ipaddress
import socket
import sys

from .. import config
from . import auth


def refusal(host: str) -> str | None:
    """Why `serve` must not bind to this host, or None when it may.

    An empty host, or one that means all network interfaces (0.0.0.0, ::, and other spellings of them),
    would expose the web view beyond the LAN. No DNS lookup is done.
    """
    text = host.strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    if not text:
        return "the host is empty"
    if _all_interfaces(text):
        return "it listens on all network interfaces"
    return None


def _all_interfaces(text: str) -> bool:
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        addr = None
    if addr is not None:
        mapped = addr.ipv4_mapped if isinstance(addr, ipaddress.IPv6Address) else None
        return addr.is_unspecified or (mapped is not None and mapped.is_unspecified)
    try:  # inet_aton also reads short forms such as "0" as 0.0.0.0
        return socket.inet_aton(text) == bytes(4)
    except OSError:
        return False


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
    problem = refusal(args.host)
    if problem:
        print(f"Refusing to start the web view on host {args.host!r}: {problem}. "
              "Pass a LAN address (for example 192.168.1.20) or 127.0.0.1 with --host.", file=sys.stderr)
        return 1
    import uvicorn  # imported here so the rest of the package works without the server installed
    from .app import create_app
    cfg = config.load(args.config)
    uvicorn.run(create_app(cfg), host=args.host, port=args.port, proxy_headers=False, server_header=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
