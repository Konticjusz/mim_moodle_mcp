"""Command-line interface for mim-moodle-mcp."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import logging
import secrets
import sys
import webbrowser
from pathlib import Path

import uvicorn

from mim_moodle_mcp import __version__
from mim_moodle_mcp.auth import build_mobile_launch_url, decode_mobile_token_input
from mim_moodle_mcp.config import DEFAULT_MOODLE_URL, Settings, save_token_config
from mim_moodle_mcp.moodle import READ_ONLY_FUNCTIONS, MoodleClient, MoodleError
from mim_moodle_mcp.server import build_http_app, build_mcp_server


async def _verify_token(moodle_url: str, token: str) -> tuple[dict, set[str]]:
    async with MoodleClient(base_url=moodle_url, token=token, cache_ttl=0) as client:
        info = await client.get_site_info(bypass_cache=True)
        enabled = await client.get_enabled_functions()
        return info, enabled


def _cmd_login(args: argparse.Namespace) -> int:
    settings = Settings.load()
    moodle_url = (args.moodle_url or settings.moodle_url or DEFAULT_MOODLE_URL).rstrip("/")
    launch_url, passport = build_mobile_launch_url(moodle_url)

    print(f"MIM Moodle SSO Login ({moodle_url})")
    print("-" * 60)
    print("  1. First sign in to Moodle in your browser via Konto centralne (CAS UW):")
    print(f"     {moodle_url}/login/index.php?authCAS=CAS")
    print("  2. Then open this URL in the same browser:")
    print(f"\n     {launch_url}\n")
    print("  3. On the confirmation page, right-click the 'Kliknij tutaj, aby uruchomić aplikację'")
    print("     ('Click here to launch the app') link -> Copy Link Address (`moodlemobile://token=...`).")
    print("-" * 60)

    if args.open:
        webbrowser.open(launch_url)

    raw_input = args.token_input
    if not raw_input:
        raw_input = getpass.getpass("Paste `moodlemobile://token=...` link (hidden): ")

    try:
        parsed = decode_mobile_token_input(
            raw_input,
            expected_moodle_url=moodle_url,
            expected_passport=passport if "://token=" in raw_input else None,
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print("Verifying token against Moodle...")
    try:
        info, enabled = asyncio.run(_verify_token(moodle_url, parsed.wstoken))
    except MoodleError as exc:
        print(f"Verification failed: {exc}", file=sys.stderr)
        return 1

    supported = READ_ONLY_FUNCTIONS & enabled
    print(
        f"Authenticated as: {info.get('fullname')} "
        f"(username={info.get('username')}, userid={info.get('userid')})"
    )
    print(f"Site: {info.get('sitename')} (Moodle {info.get('release')})")
    print(f"Read-only functions supported: {len(supported)}/{len(READ_ONLY_FUNCTIONS)}")

    if args.print_env:
        print("\nAdd this to your server's .env file (keep it secret!):")
        print(f"MOODLE_URL={moodle_url}")
        print(f"MOODLE_TOKEN={parsed.wstoken}")

    if not args.no_save:
        path = save_token_config(parsed.wstoken, moodle_url=moodle_url)
        print(f"Saved token securely to {path} (mode 0600).")

    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    dotenv_path = Path(args.env_file).expanduser() if args.env_file else None
    settings = Settings.load(dotenv_path=dotenv_path)
    if not settings.moodle_token:
        print(
            "Error: MOODLE_TOKEN is not set. Run `mim-moodle-mcp login` first.",
            file=sys.stderr,
        )
        return 1

    try:
        info, enabled = asyncio.run(_verify_token(settings.moodle_url, settings.moodle_token))
    except MoodleError as exc:
        print(f"Check failed: {exc}", file=sys.stderr)
        return 1

    supported = sorted(READ_ONLY_FUNCTIONS & enabled)
    missing = sorted(READ_ONLY_FUNCTIONS - enabled)

    print(f"Site:     {info.get('sitename')} ({info.get('siteurl')})")
    print(f"Release:  {info.get('release')}")
    print(f"User:     {info.get('fullname')} (userid={info.get('userid')})")
    print(f"Read-only functions available: {len(supported)}/{len(READ_ONLY_FUNCTIONS)}")
    for fn in supported:
        print(f"  [OK]   {fn}")
    for fn in missing:
        print(f"  [MISS] {fn}")
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    dotenv_path = Path(args.env_file).expanduser() if args.env_file else None
    settings = Settings.load(dotenv_path=dotenv_path)
    if args.host:
        settings.host = args.host
    if args.port:
        settings.port = args.port
    if args.path:
        settings.mcp_path = args.path if args.path.startswith("/") else f"/{args.path}"

    if not settings.moodle_token:
        print(
            "Error: MOODLE_TOKEN is not configured. Run `mim-moodle-mcp login` "
            "or set MOODLE_TOKEN in your environment / .env file.",
            file=sys.stderr,
        )
        return 1

    if args.transport == "stdio":
        mcp = build_mcp_server(settings)
        mcp.run(transport="stdio")
        return 0

    is_loopback = settings.host in {"127.0.0.1", "localhost", "::1"}
    exposed_via_tunnel = bool(settings.allowed_hosts)
    if (not is_loopback or exposed_via_tunnel) and not settings.mcp_api_key and not args.allow_unauthenticated:
        print(
            "Refusing to expose HTTP server to LAN/tunnel without MCP_API_KEY.\n"
            "Generate a key with `mim-moodle-mcp gen-key` and set MCP_API_KEY in .env,\n"
            "or pass `--allow-unauthenticated` if you explicitly want an open endpoint.",
            file=sys.stderr,
        )
        return 2

    app = build_http_app(settings, stateless_http=args.stateless)
    auth_mode = "Bearer token enabled" if settings.mcp_api_key else "UNAUTHENTICATED"
    print(
        f"Starting mim-moodle-mcp v{__version__} (read-only) on "
        f"http://{settings.host}:{settings.port}{settings.mcp_path} [{auth_mode}]",
        flush=True,
    )
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        log_level=args.log_level.lower(),
    )
    return 0


def _cmd_gen_key(_args: argparse.Namespace) -> int:
    print(secrets.token_urlsafe(32))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mim-moodle-mcp",
        description="Read-only MCP server for moodle.mimuw.edu.pl",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_login = sub.add_parser("login", help="Authenticate via CAS UW SSO and save Moodle token")
    p_login.add_argument("--moodle-url", help=f"Moodle base URL (default: {DEFAULT_MOODLE_URL})")
    p_login.add_argument("--open", action="store_true", help="Open the SSO login URL in your browser")
    p_login.add_argument("--token-input", help="Non-interactive moodlemobile://token=... or wstoken")
    p_login.add_argument("--print-env", action="store_true", help="Print MOODLE_TOKEN for server .env")
    p_login.add_argument("--no-save", action="store_true", help="Do not write ~/.config/mim-moodle-mcp/config.json")
    p_login.set_defaults(func=_cmd_login)

    p_doctor = sub.add_parser("doctor", help="Verify Moodle token and check supported read-only functions")
    p_doctor.add_argument("--env-file", help="Path to .env file (default: ./.env)")
    p_doctor.set_defaults(func=_cmd_doctor)

    p_serve = sub.add_parser("serve", help="Run the read-only MCP server (Streamable HTTP or stdio)")
    p_serve.add_argument(
        "--transport",
        choices=["http", "stdio"],
        default="http",
        help="MCP transport: 'http' (Streamable HTTP, default) or 'stdio'",
    )
    p_serve.add_argument("--env-file", help="Path to .env file (default: ./.env)")
    p_serve.add_argument("--host", help="Bind host for HTTP mode (default: MCP_HOST or 127.0.0.1)")
    p_serve.add_argument("--port", type=int, help="Bind port for HTTP mode (default: MCP_PORT or 8000)")
    p_serve.add_argument("--path", help="MCP HTTP endpoint path (default: /mcp)")
    p_serve.add_argument(
        "--stateless",
        action="store_true",
        help="Run Streamable HTTP in stateless mode (useful behind simple proxies/restarts)",
    )
    p_serve.add_argument(
        "--allow-unauthenticated",
        action="store_true",
        help="Allow binding HTTP on LAN without MCP_API_KEY (not recommended)",
    )
    p_serve.add_argument("--log-level", default="info", help="Uvicorn/server log level")
    p_serve.set_defaults(func=_cmd_serve)

    p_gen = sub.add_parser("gen-key", help="Generate a random MCP_API_KEY Bearer secret")
    p_gen.set_defaults(func=_cmd_gen_key)

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
