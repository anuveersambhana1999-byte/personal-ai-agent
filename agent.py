#!/usr/bin/env python3
"""
Personal Agentic AI
-------------------
A command-line assistant built on the Claude API. It plans, calls tools, and
keeps going until your request is done. It remembers things about you between
sessions.

Capabilities:
  - Tasks and reminders  (add / list / complete / remind)
  - Notes                (save / read / search / list)
  - Research             (web search + fetch and read web pages)
  - Files                (read / write inside a safe workspace folder)
  - Memory               (remembers facts about you across sessions)
  - Calculator

Setup:
  pip install anthropic
  export ANTHROPIC_API_KEY="your-key"
  python agent.py
"""

import ast
import json
import operator
import os
import re
import sys
import urllib.request
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

import anthropic

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------
MODEL = os.environ.get("AGENT_MODEL", "claude-sonnet-5-5")
ENABLE_WEB_SEARCH = os.environ.get("ENABLE_WEB_SEARCH", "1") == "1"
MAX_STEPS = 15  # safety cap on tool-use rounds per request

HOME = Path(os.environ.get("AGENT_HOME", Path.home() / ".personal_agent"))
WORKSPACE = HOME / "workspace"   # the only folder the agent may read/write files in
NOTES_DIR = HOME / "notes"
STATE_FILE = HOME / "state.json"  # tasks, reminders, memory facts
for p in (HOME, WORKSPACE, NOTES_DIR):
    p.mkdir(parents=True, exist_ok=True)

client = anthropic.Anthropic()


# --------------------------------------------------------------------------
# Persistent state
# --------------------------------------------------------------------------
def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except json.JSONDecodeError:
            pass
    return {"tasks": [], "reminders": [], "facts": [], "next_id": 1}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2))


def new_id(state: dict) -> int:
    i = state["next_id"]
    state["next_id"] += 1
    return i


# --------------------------------------------------------------------------
# Tool implementations
# --------------------------------------------------------------------------
def add_task(title: str, due: str = "", priority: str = "medium") -> str:
    s = load_state()
    task = {"id": new_id(s), "title": title, "due": due, "priority": priority, "done": False}
    s["tasks"].append(task)
    save_state(s)
    return f"Added task #{task['id']}: {title}"


def list_tasks(show_done: bool = False) -> str:
    s = load_state()
    tasks = [t for t in s["tasks"] if show_done or not t["done"]]
    if not tasks:
        return "No tasks."
    order = {"high": 0, "medium": 1, "low": 2}
    tasks.sort(key=lambda t: (order.get(t["priority"], 1), t["due"] or "9999"))
    return "\n".join(
        f"#{t['id']} [{'x' if t['done'] else ' '}] {t['title']}"
        f" (priority: {t['priority']}{', due: ' + t['due'] if t['due'] else ''})"
        for t in tasks
    )


def complete_task(task_id: int) -> str:
    s = load_state()
    for t in s["tasks"]:
        if t["id"] == task_id:
            t["done"] = True
            save_state(s)
            return f"Completed task #{task_id}: {t['title']}"
    return f"No task with id {task_id}."


def add_reminder(text: str, when: str) -> str:
    """`when` should be ISO format, e.g. 2026-12-20T09:00"""
    try:
        datetime.fromisoformat(when)
    except ValueError:
        return "Invalid time. Use ISO format like 2026-12-20T09:00."
    s = load_state()
    r = {"id": new_id(s), "text": text, "when": when}
    s["reminders"].append(r)
    save_state(s)
    return f"Reminder #{r['id']} set for {when}: {text}"


def list_reminders() -> str:
    s = load_state()
    if not s["reminders"]:
        return "No reminders."
    return "\n".join(f"#{r['id']} {r['when']}: {r['text']}" for r in sorted(s["reminders"], key=lambda r: r["when"]))


def delete_reminder(reminder_id: int) -> str:
    s = load_state()
    before = len(s["reminders"])
    s["reminders"] = [r for r in s["reminders"] if r["id"] != reminder_id]
    save_state(s)
    return "Deleted." if len(s["reminders"]) < before else "Not found."


def _safe_name(name: str) -> str:
    return re.sub(r"[^\w\- ]", "", name).strip().replace(" ", "_")[:80] or "untitled"


def save_note(title: str, content: str, append: bool = False) -> str:
    path = NOTES_DIR / f"{_safe_name(title)}.md"
    mode = "a" if append else "w"
    with open(path, mode, encoding="utf-8") as f:
        f.write(("\n" if append and path.exists() else "") + content + "\n")
    return f"Saved note '{title}'."


def read_note(title: str) -> str:
    path = NOTES_DIR / f"{_safe_name(title)}.md"
    return path.read_text(encoding="utf-8") if path.exists() else "Note not found."


def list_notes() -> str:
    names = sorted(p.stem.replace("_", " ") for p in NOTES_DIR.glob("*.md"))
    return "\n".join(names) if names else "No notes yet."


def search_notes(query: str) -> str:
    q = query.lower()
    hits = []
    for p in NOTES_DIR.glob("*.md"):
        text = p.read_text(encoding="utf-8")
        if q in text.lower() or q in p.stem.lower():
            line = next((l for l in text.splitlines() if q in l.lower()), text[:100])
            hits.append(f"{p.stem.replace('_', ' ')}: {line.strip()[:150]}")
    return "\n".join(hits) if hits else "No matches."


def remember_fact(fact: str) -> str:
    s = load_state()
    if fact not in s["facts"]:
        s["facts"].append(fact)
        save_state(s)
    return "Remembered."


def forget_fact(fact_substring: str) -> str:
    s = load_state()
    before = len(s["facts"])
    s["facts"] = [f for f in s["facts"] if fact_substring.lower() not in f.lower()]
    save_state(s)
    return f"Forgot {before - len(s['facts'])} fact(s)."


def _resolve_workspace_path(rel: str) -> Path:
    path = (WORKSPACE / rel).resolve()
    if WORKSPACE.resolve() not in path.parents and path != WORKSPACE.resolve():
        raise ValueError("Path escapes the workspace folder.")
    return path


def read_file(path: str) -> str:
    try:
        p = _resolve_workspace_path(path)
        return p.read_text(encoding="utf-8")[:20000]
    except Exception as e:
        return f"Error: {e}"


def write_file(path: str, content: str) -> str:
    try:
        p = _resolve_workspace_path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"Wrote {p.relative_to(WORKSPACE.resolve())}"
    except Exception as e:
        return f"Error: {e}"


def list_files() -> str:
    files = [str(p.relative_to(WORKSPACE)) for p in WORKSPACE.rglob("*") if p.is_file()]
    return "\n".join(sorted(files)) if files else "Workspace is empty."


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.parts.append(data.strip())


def fetch_url(url: str) -> str:
    if not url.startswith(("http://", "https://")):
        return "Error: URL must start with http:// or https://"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "PersonalAgent/1.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read(1_000_000).decode("utf-8", errors="replace")
        parser = _TextExtractor()
        parser.feed(raw)
        return " ".join(parser.parts)[:12000]
    except Exception as e:
        return f"Error fetching page: {e}"


_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.Pow: operator.pow, ast.Mod: operator.mod,
    ast.USub: operator.neg, ast.FloorDiv: operator.floordiv,
}


def _eval(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.left), _eval(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    raise ValueError("Unsupported expression")


def calculate(expression: str) -> str:
    try:
        return str(_eval(ast.parse(expression, mode="eval").body))
    except Exception as e:
        return f"Error: {e}"


def current_time() -> str:
    return datetime.now().astimezone().strftime("%A, %Y-%m-%d %H:%M %Z")


# --------------------------------------------------------------------------
# Tool schemas
# --------------------------------------------------------------------------
def _tool(name, desc, props=None, required=None):
    return {
        "name": name,
        "description": desc,
        "input_schema": {"type": "object", "properties": props or {}, "required": required or []},
    }


S, I, B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}

TOOLS = [
    _tool("current_time", "Get the current local date and time."),
    _tool("add_task", "Add a to-do task.",
          {"title": S, "due": {"type": "string", "description": "Due date, e.g. 2026-12-25 (optional)"},
           "priority": {"type": "string", "enum": ["high", "medium", "low"]}}, ["title"]),
    _tool("list_tasks", "List tasks, sorted by priority and due date.", {"show_done": B}),
    _tool("complete_task", "Mark a task done.", {"task_id": I}, ["task_id"]),
    _tool("add_reminder", "Set a reminder for a specific time (ISO format, e.g. 2026-12-20T09:00).",
          {"text": S, "when": S}, ["text", "when"]),
    _tool("list_reminders", "List all reminders."),
    _tool("delete_reminder", "Delete a reminder by id.", {"reminder_id": I}, ["reminder_id"]),
    _tool("save_note", "Save or append to a markdown note.",
          {"title": S, "content": S, "append": B}, ["title", "content"]),
    _tool("read_note", "Read a note by title.", {"title": S}, ["title"]),
    _tool("list_notes", "List all note titles."),
    _tool("search_notes", "Search notes for text.", {"query": S}, ["query"]),
    _tool("remember_fact", "Store a lasting fact about the user (preferences, goals, routines) for future sessions.",
          {"fact": S}, ["fact"]),
    _tool("forget_fact", "Remove stored facts containing the given text.", {"fact_substring": S}, ["fact_substring"]),
    _tool("fetch_url", "Download a web page and return its readable text.", {"url": S}, ["url"]),
    _tool("list_files", "List files in the workspace folder."),
    _tool("read_file", "Read a text file from the workspace folder.", {"path": S}, ["path"]),
    _tool("write_file", "Write a text file into the workspace folder.", {"path": S, "content": S}, ["path", "content"]),
    _tool("calculate", "Evaluate an arithmetic expression, e.g. '(120*1.18)/3'.", {"expression": S}, ["expression"]),
]

if ENABLE_WEB_SEARCH:
    TOOLS.append({"type": "web_search_20250305", "name": "web_search", "max_uses": 5})

DISPATCH = {
    "current_time": current_time, "add_task": add_task, "list_tasks": list_tasks,
    "complete_task": complete_task, "add_reminder": add_reminder, "list_reminders": list_reminders,
    "delete_reminder": delete_reminder, "save_note": save_note, "read_note": read_note,
    "list_notes": list_notes, "search_notes": search_notes, "remember_fact": remember_fact,
    "forget_fact": forget_fact, "fetch_url": fetch_url, "list_files": list_files,
    "read_file": read_file, "write_file": write_file, "calculate": calculate,
}


def run_tool(name: str, args: dict) -> str:
    fn = DISPATCH.get(name)
    if not fn:
        return f"Unknown tool: {name}"
    try:
        return str(fn(**args))
    except TypeError as e:
        return f"Bad arguments for {name}: {e}"
    except Exception as e:
        return f"Tool error: {e}"


# --------------------------------------------------------------------------
# Agent loop
# --------------------------------------------------------------------------
def system_prompt() -> str:
    s = load_state()
    facts = "\n".join(f"- {f}" for f in s["facts"]) or "(nothing yet)"
    return f"""You are a personal AI assistant and agent working for one person.
Current time: {current_time()}

What you know about the user:
{facts}

How to work:
- Break larger requests into steps and use your tools to actually do the work, not just describe it.
- Check the current time before handling anything date-related; resolve words like "tomorrow" into real dates.
- When the user shares a lasting preference, goal or routine, store it with remember_fact.
- For research, search the web, read the best sources with fetch_url, then summarize clearly with source links.
- Save longer outputs (plans, summaries, drafts) as notes or workspace files and tell the user where.
- Ask a short question only when a request is truly ambiguous. Otherwise make a sensible choice and say what you chose.
- Be concise, warm and practical. Never claim to have done something you did not do with a tool."""


def due_reminders() -> list[str]:
    s = load_state()
    now = datetime.now()
    due, keep = [], []
    for r in s["reminders"]:
        try:
            when = datetime.fromisoformat(r["when"])
            if when.tzinfo:
                when = when.astimezone().replace(tzinfo=None)
        except ValueError:
            keep.append(r)
            continue
        (due if when <= now else keep).append(r)
    if due:
        s["reminders"] = keep
        save_state(s)
    return [f"{r['when']}: {r['text']}" for r in due]


def run_agent(messages: list) -> str:
    """Run the tool-use loop until the model finishes. Returns final text."""
    for _ in range(MAX_STEPS):
        response = client.messages.create(
            model=MODEL,
            max_tokens=4096,
            system=system_prompt(),
            tools=TOOLS,
            messages=messages,
        )
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason == "tool_use":
            results = []
            for block in response.content:
                if block.type == "tool_use":
                    print(f"  \u2192 {block.name}({json.dumps(block.input, ensure_ascii=False)[:100]})")
                    results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": run_tool(block.name, block.input),
                    })
            messages.append({"role": "user", "content": results})
            continue

        if response.stop_reason == "pause_turn":  # server-side tool (web search) still working
            continue

        return "".join(b.text for b in response.content if b.type == "text")

    return "I hit my step limit for this request. Tell me to continue and I will pick it back up."


def main() -> None:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("Set ANTHROPIC_API_KEY first (export ANTHROPIC_API_KEY='...').")

    print("Personal Agent ready. Type 'quit' to exit, 'reset' to clear this conversation.\n")
    for r in due_reminders():
        print(f"\u23f0 Reminder: {r}")

    messages: list = []
    while True:
        try:
            user = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not user:
            continue
        if user.lower() in ("quit", "exit"):
            break
        if user.lower() == "reset":
            messages = []
            print("Conversation cleared. (Tasks, notes and memory are kept.)")
            continue

        messages.append({"role": "user", "content": user})
        try:
            reply = run_agent(messages)
        except anthropic.APIError as e:
            messages.pop()
            print(f"API error: {e}")
            continue
        print(f"\nAgent: {reply}")


if __name__ == "__main__":
    main()
