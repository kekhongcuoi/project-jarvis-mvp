import logging

from .assistant import Assistant


def main():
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
