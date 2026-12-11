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

    An empty host, or one that makes the server listen on all network interfaces, would expose the web
    view beyond the LAN.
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
    """True when the server would bind an all-interfaces address for this host.

    The host is resolved the way asyncio resolves it for a bind (AI_PASSIVE, with a port), so `*`, fullwidth
    and other look-alikes, the ideographic full stop and short forms such as `0` are judged by the address
    they really bind.
    """
    try:
        infos = socket.getaddrinfo(text, 0, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE)
    except (OSError, ValueError):
        return False  # does not resolve: the server cannot start on it either
    return any(_unspecified(info[4][0]) for info in infos)


def _unspecified(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    mapped = ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) else None
    return ip.is_unspecified or (mapped is not None and mapped.is_unspecified)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="boersen_agent.web")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hash-password", help="print a password hash for BOERSEN_WEB_PASSWORD_HASH")
    s = sub.add_parser("serve", help="serve the web view on the LAN (read-only, except the Settings page)")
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
