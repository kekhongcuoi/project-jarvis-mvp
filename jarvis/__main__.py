import argparse
import logging
import sqlite3

from .assistant import Assistant
from .memory_transfer import export_memories


def main():
    parser = argparse.ArgumentParser(prog="python -m jarvis")
    commands = parser.add_subparsers(dest="command")
    export = commands.add_parser("export-memories", help="Export CLI memories to JSON.")
    export.add_argument("output", nargs="?", default="jarvis-memories.json")
    args = parser.parse_args()
    if args.command == "export-memories":
        try:
            count = export_memories(args.output)
        except (OSError, ValueError, sqlite3.Error) as exc:
            parser.exit(1, f"Could not export memories: {exc}\n")
        print(f"Exported {count} memories to {args.output}.")
        return

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    app = Assistant()
    print("JARVIS MVP. Type help for commands or exit to quit.")
    while True:
        try:
            text = input("\nYou > ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text.casefold() in {"exit", "quit", "thoát"}:
            break
        if text:
            print("JARVIS >", app.handle(text))


if __name__ == "__main__":
    main()
