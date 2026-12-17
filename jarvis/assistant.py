import logging
import re
import sqlite3

from .config import apps, tools_enabled
from .llm import OllamaError, chat
from .memory import Memory
from .tools import find_files, list_files, open_app, read_file, system_info, web_search

LOGGER = logging.getLogger(__name__)
HISTORY_LIMIT = 10
MAX_CHAT_CHARS = 16_384
HELP = """Commands
  open <alias> / mở <alias>
  search web <query> / tìm kiếm web <query>
  system info / thông tin hệ thống
  list files <path> / liệt kê file <path>
  find file <name> in <folder> / tìm file <name> trong <folder>
  read file <path> / đọc file <path>
  remember <text> / ghi nhớ <text>
  recall <keyword> / tìm lại ghi nhớ <keyword>
  memories / danh sách ghi nhớ
  forget <id> / xóa ghi nhớ <id>
  chat <question>, or enter a message
  exit / thoát"""

COMMANDS = (
    (r"(?:open|mở)", "open_app", "app alias"),
    (r"(?:search web|tìm kiếm web)", "web_search", "query"),
    (r"(?:list files|liệt kê file)", "list_files", "folder"),
    (r"(?:find file|tìm file)", "find_files", "name in folder / tên trong thư mục"),
    (r"(?:read file|đọc file)", "read_file", "file path"),
    (r"(?:remember|ghi nhớ)", "save_memory", "text"),
    (r"(?:recall|tìm lại ghi nhớ)", "search_memory", "keyword"),
    (r"(?:forget|xóa ghi nhớ)", "delete_memory", "memory ID"),
)


def is_chat_message(name, argument):
    """Recognize ordinary sentences that happen to start with a command word."""
    if name == "save_memory":
        return argument.rstrip().endswith("?")
    if name != "open_app" or len(argument.split()) < 2:
        return False
    try:
        return argument.strip().casefold() not in apps()
    except (OSError, ValueError):
        return False  # Let the tool report the broken configuration.


class Assistant:
    def __init__(self, memory=None, confirm=None):
        self.memory = memory
        self.confirm = confirm if confirm is not None else input
        self.history = []

    def handle(self, text):
        text = text.strip()
        command, _, prompt = text.partition(" ")
        if command.casefold() == "chat":
            return self.reply(prompt.strip()) if prompt.strip() else "Enter a chat message."
        if text.casefold() in {"help", "trợ giúp"}:
            return HELP
        if text.casefold() in {"system info", "thông tin hệ thống"}:
            return self.run_tool("system_info", "")
        if text.casefold() in {"memories", "danh sách ghi nhớ"}:
            return self.run_tool("search_memory", "")
        for pattern, name, usage in COMMANDS:
            match = re.fullmatch(pattern + r"(?:\s+(.+))?", text, re.IGNORECASE)
            if match:
                if not match[1]:
                    return f"Enter {usage}."
                if is_chat_message(name, match[1]):
                    return self.reply(text)
                return self.run_tool(name, match[1])
        return self.reply(text) if text else ""

    def run_tool(self, name, argument):
        if not tools_enabled():
            return "Chat-only mode is enabled."
        LOGGER.info("Tool invoked: %s", name)
        try:
            if name == "find_files":
                parts = re.split(r"\s+(?:in|trong)\s+", argument, maxsplit=1, flags=re.IGNORECASE)
                if len(parts) != 2:
                    return "Use: find file <name> in <folder>."
                keyword, folder = parts
                return find_files(folder, keyword)
            if name == "system_info":
                return system_info()
            functions = {
                "open_app": open_app, "web_search": web_search,
                "list_files": list_files, "read_file": read_file,
            }
            if name in functions:
                return functions[name](argument)
            if self.memory is None:
                self.memory = Memory()
            if name == "save_memory":
                return self.memory.save(argument)
            if name == "delete_memory":
                return self.forget(argument)
            rows = self.memory.search(argument)
            return "\n".join(
                f"#{memory_id} {content} ({created})" for memory_id, content, created in rows
            ) or "No matching memories."
        except PermissionError:
            return "Access denied. Check file permissions and JARVIS_ALLOWED_ROOTS."
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
            LOGGER.warning("Tool failed: %s (%s)", name, type(exc).__name__)
            return "Tool failed. Check the path, permissions, or local configuration."

    def forget(self, argument):
        if not re.fullmatch(r"[0-9]{1,19}", argument) or not 0 < int(argument) < 2**63:
            return "Enter a valid numeric memory ID."
        memory_id = int(argument)
        row = self.memory.get(memory_id)
        if row is None:
            return "Memory not found."
        try:
            answer = self.confirm(f"Permanently delete memory #{memory_id} {row[0]!r}? Type yes: ")
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer.strip().casefold() != "yes":
            return "Deletion cancelled."
        if self.memory.delete(memory_id, row[0]):
            return "Memory deleted."
        return "Memory changed before deletion."

    def reply(self, prompt):
        """Adapt chat results and typed errors to the existing CLI output."""
        try:
            return self.chat_text(prompt)
        except (ValueError, OllamaError) as exc:
            return str(exc)

    def chat_text(self, prompt: str, context=()) -> str:
        """Send text to the model without interpreting it as a CLI command."""
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("Enter a chat message.")
        prompt = prompt.strip()
        if len(prompt) > MAX_CHAT_CHARS:
            raise ValueError(f"Chat messages must be at most {MAX_CHAT_CHARS:,} characters.")
        pending = [*self.history[-(HISTORY_LIMIT - 2):], {"role": "user", "content": prompt}]
        answer = chat([*context, *pending])
        self.history = [*pending, {"role": "assistant", "content": answer}]
        return answer
