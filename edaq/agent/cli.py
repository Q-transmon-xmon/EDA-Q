"""Call EDA-Q's versioned JSON tools or run the local stdio MCP server."""

import argparse
import asyncio
import json
import sys
from pathlib import Path


def _main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("mcp", help="Run the local stdio MCP server")
    sub.add_parser("list", help="Print the JSON tool declarations")
    call = sub.add_parser("call", help="Call any tool using a JSON file or stdin")
    call.add_argument("tool")
    call.add_argument("--input", metavar="PATH", help="UTF-8 JSON file. Use - for stdin.")
    args = parser.parse_args(argv)
    try:
        from ._worker import invoke
        from .tools import list_tools
    except ModuleNotFoundError as exc:
        if exc.name != "jsonschema":
            raise
        parser.exit(2, 'Install the agent extra with python -m pip install -e ".[agent]"\n')
    if args.command == "mcp":
        try:
            from .server import _serve_stdio
        except ModuleNotFoundError as exc:
            if exc.name != "mcp":
                raise
            parser.exit(2, 'Install the agent extra with python -m pip install -e ".[agent]"\n')
        asyncio.run(_serve_stdio())
        return 0
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.command == "list":
        print(json.dumps(list_tools(), ensure_ascii=False, indent=2))
        return 0
    try:
        if args.input is None:
            arguments = {}
        else:
            raw = (
                sys.stdin.buffer.read().decode("utf-8-sig")
                if args.input == "-"
                else Path(args.input).read_text(encoding="utf-8-sig")
            )
            arguments = json.loads(raw)
        if not isinstance(arguments, dict):
            raise ValueError("Tool input must be a JSON object")
        result = invoke(args.tool, arguments)
    except (OSError, ValueError) as exc:
        result = {
            "schema_version": 1,
            "ok": False,
            "tool": args.tool,
            "error": {"type": type(exc).__name__, "message": str(exc)},
        }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(_main())
