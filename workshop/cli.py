"""CLI for the desk. The web UI is demo-only; live Grok is `workshop run --live`."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from workshop.config import DEFAULT_BRIEF, POLICY, project_root
from workshop.listings import store_brief
from workshop.orchestrator import execute
from workshop.secrets import SecretError
from workshop.stores import StoreError, load_stores, sign_in_label


def _print_run(result: dict) -> None:
    for event in result.get("events") or []:
        names = ", ".join(event.get("secrets") or []) or "none"
        print(f"{event.get('agent', '?'):<16} {event.get('message', '')}")
        print(f"{'':<16} secrets: {names}")
    print(result.get("leak_line", "secrets leaked: ?"))
    if result.get("store_dir"):
        print(result["store_dir"])


def _ok(result: dict) -> bool:
    store = Path(result.get("store_dir") or "")
    return (
        result.get("status") == "done"
        and result.get("leak", {}).get("secrets_leaked") == 0
        and bool(result.get("accepted"))
        and (store / "index.html").is_file()
        and (store / "cart.html").is_file()
    )


def cmd_run(brief: str, mode: str, store_id: str | None = None) -> int:
    if store_id and brief == DEFAULT_BRIEF:
        brief = store_brief(store_id)
    try:
        result = execute(brief, mode, store_id=store_id)
    except (SecretError, ValueError, StoreError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    _print_run(result)
    return 0 if result.get("status") == "done" and result.get("leak", {}).get("secrets_leaked") == 0 else 1


def cmd_smoke() -> int:
    try:
        result = execute(DEFAULT_BRIEF, "demo", catalog_source="fixture")
    except (SecretError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(result["leak_line"])
    print(result.get("store_dir") or "")
    return 0 if _ok(result) else 1


def cmd_stores() -> int:
    print(f"{'status':<14} {'platform':<24} blockers")
    for store in load_stores():
        blockers = "; ".join(store.get("blockers") or [])
        print(f"{store['status']:<14} {store['platform']:<24} {blockers}")
        print(f"{'':<14} {sign_in_label(store)}")
    return 0


def cmd_policy() -> int:
    print(f"{'agent':<16} secret names")
    for agent, names in POLICY.items():
        print(f"{agent:<16} {', '.join(names) if names else 'none'}")
    return 0


def cmd_build() -> int:
    from workshop.server import WEB_ROOT

    dist = project_root() / "dist"
    if dist.exists():
        shutil.rmtree(dist)
    assets = dist / "assets"
    assets.mkdir(parents=True)
    shutil.copy(WEB_ROOT / "styles.css", assets / "styles.css")
    shutil.copy(WEB_ROOT / "app.js", assets / "app.js")
    shutil.copy(WEB_ROOT / "index.html", dist / "index.html")
    result = execute(DEFAULT_BRIEF, "demo", catalog_source="fixture", runs_dir=dist / "_runs")
    if not _ok(result):
        print(result.get("leak_line", "build failed"), file=sys.stderr)
        return 1
    shutil.copytree(result["store_dir"], dist / "preview")
    snapshot = {key: value for key, value in result.items() if key != "store_dir"}
    snapshot["store_path"] = "preview/index.html"
    (dist / "snapshot.json").write_text(__import__("json").dumps(snapshot, indent=2), encoding="utf-8")
    shutil.rmtree(dist / "_runs", ignore_errors=True)
    packed = (dist / "snapshot.json").read_text(encoding="utf-8")
    if "wksec_" in packed or "wksec_" in (dist / "preview" / "index.html").read_text(encoding="utf-8"):
        print("build refused: a secret sentinel reached the static snapshot", file=sys.stderr)
        return 1
    print(f"Built {dist}")
    print(result["leak_line"])
    return 0


def cmd_serve(host: str | None, port: int | None, warmup: bool) -> int:
    import os

    from workshop.server import make_server

    bound_host = host or os.environ.get("HOST", "0.0.0.0")
    bound_port = port if port is not None else int(os.environ.get("PORT", "8765"))
    server = make_server(bound_host, bound_port, warmup_demo=warmup)
    print(f"Store Chief desk at http://127.0.0.1:{server.server_address[1]}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="workshop", description="Store Chief, a desk for launching a catalog shop.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser("run", help="Run one brief")
    run.add_argument("brief", nargs="?", default=DEFAULT_BRIEF)
    mode = run.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="Fixtures only. This is the default.")
    mode.add_argument("--live", action="store_true", help="Call Grok with XAI_API_KEY. Values are not printed.")
    run.add_argument("--store", default=None, help="LOAR store id, such as cults3d. Draft only. Nothing is posted.")

    serve = sub.add_parser("serve", help="Start the desk UI")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)
    serve.add_argument("--no-warmup", action="store_true")

    sub.add_parser("smoke", help="Run the demo brief and print the leak line")
    sub.add_parser("policy", help="Print which agent may see which secret names")
    sub.add_parser("stores", help="Print LOAR store status and blockers")
    sub.add_parser("build", help="Write a static dist/ snapshot of the demo")
    sub.add_parser("mcp", help="Speak MCP on stdin and stdout. HTTP clients use /mcp instead.")
    importer = sub.add_parser("import-units", help="Load a public unit snapshot JSON or CSV")
    importer.add_argument("file", help="Path to loar_units.json or loar_units.csv")

    args = parser.parse_args(argv)
    if args.cmd == "run":
        return cmd_run(args.brief, "live" if args.live else "demo", args.store)
    if args.cmd == "stores":
        return cmd_stores()
    if args.cmd == "serve":
        return cmd_serve(args.host, args.port, warmup=not args.no_warmup)
    if args.cmd == "smoke":
        return cmd_smoke()
    if args.cmd == "policy":
        return cmd_policy()
    if args.cmd == "build":
        return cmd_build()
    if args.cmd == "mcp":
        from workshop.mcp_server import serve_stdio

        serve_stdio()
        return 0
    if args.cmd == "import-units":
        from workshop.realdata import import_units

        result = import_units(args.file)
        print(f"Imported {result['imported']} units for {result['day']}.")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
