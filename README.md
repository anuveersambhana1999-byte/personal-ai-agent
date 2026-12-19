# Personal Agentic AI

A command-line assistant built on the Claude API. It plans, uses tools, and keeps working until your request is done. It remembers you between sessions.

## What it can do

| Area | Abilities |
|---|---|
| Tasks and reminders | Add, list, complete tasks; set and check reminders |
| Notes | Save, append, read, search notes (Markdown) |
| Research | Web search, fetch and read pages, summarize with sources |
| Files | Read and write files in a safe workspace folder |
| Memory | Remembers your preferences and goals across sessions |
| Utilities | Current time, calculator |

## Setup

1. Install Python 3.10 or newer.
2. Install the SDK:
   ```
   pip install anthropic
   ```
3. Get an API key from https://console.anthropic.com and set it:
   ```
   export ANTHROPIC_API_KEY="your-key"        # macOS / Linux
   setx ANTHROPIC_API_KEY "your-key"          # Windows (reopen the terminal)
   ```
4. Run it:
   ```
   python agent.py
   ```

## Example things to say

- "Remember that I wake up at 6 AM and study coding in the evenings."
- "Add a high priority task to finish my resume by Friday."
- "Remind me tomorrow at 9 AM to call the bank."
- "Research the best free resources to learn Python and save a summary note."
- "Make me a 4-week study plan for data structures and save it as plan.md."
- "What's on my plate today?"

Type `reset` to clear the current chat (your data stays) and `quit` to exit.

## Where your data lives

Everything is stored locally in `~/.personal_agent/`:

- `state.json` for tasks, reminders and memory
- `notes/` for notes
- `workspace/` for files the agent creates (it cannot read or write outside this folder)

Set `AGENT_HOME` to use a different folder.

## Settings (environment variables)

| Variable | Default | Purpose |
|---|---|---|
| `AGENT_MODEL` | `claude-sonnet-5-5` | Which Claude model to use |
| `ENABLE_WEB_SEARCH` | `1` | Set to `0` to turn off web search |
| `AGENT_HOME` | `~/.personal_agent` | Where data is stored |

## How it works

The agent runs a loop: your message goes to Claude along with a list of tools. If Claude wants to use a tool, the script runs it and sends back the result, and this repeats (up to 15 rounds) until Claude gives a final answer. Your saved facts are added to its instructions each time, which is how it remembers you.

## Adding your own tool

1. Write a Python function.
2. Add a `_tool(...)` entry to `TOOLS` describing it.
3. Add it to `DISPATCH`.

Ideas: email drafting, calendar integration, expense tracking, a daily briefing.

## Safety notes

- File access is limited to the workspace folder.
- The calculator uses a restricted parser, not `eval`.
- The agent cannot run shell commands, which keeps it safe by default.
