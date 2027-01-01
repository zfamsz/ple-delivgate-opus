# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""A minimal harness: one model, four tools, one loop.

The model gets the task and four tools that act in the task container. Each
tool call runs there and its result goes back to the model, until the model
answers without calling a tool. That answer is the final message.

Images found in the workdir are attached to the first user message as
image_url data-URL parts, and the view_image tool lets the model look at an
image it finds later. Tasks without images behave exactly as before.
"""

import asyncio
import base64
import json
import os
import re
import time

import delivgate
import openai
import taskbridge

MODEL = os.environ["MODEL_NAME"]
# The model's highest reasoning level: max for Claude, GLM, GPT-6 and
# DeepSeek-V4, high for the others (Gemini refuses max). Haiku runs at
# medium, and so does DeepSeek (dev runs are token-plan bound): at max
# Haiku spent ~4.6k output tokens a turn over 93 turns on a
# dev task and burned most of a token plan on reasoning alone.
# REASONING_EFFORT overrides it.
MAX_EFFORT_MODELS = ("claude", "glm", "gpt-6", "deepseek-v4")
EFFORT = os.environ.get("REASONING_EFFORT") or (
    "medium"
    if any(m in MODEL.lower() for m in ("haiku", "deepseek"))
    else "max" if any(m in MODEL.lower() for m in MAX_EFFORT_MODELS)
    else "high"
)
WRAP_UP_SEC = 240  # ask for the summary this long before the time limit
WRAP_UP = {
    "role": "user",
    "content": "Time is almost up. Stop and reply with your summary.",
}
# Tool-turn budget. Every turn resends the whole history, so cost grows
# with the square of the turn count; a dev task at 93 turns cost ~40x a
# 15-turn one. Warnings land before the cap so the deliverable is already
# on disk when tools stop.
MAX_TURNS = int(os.environ.get("MAX_TURNS", "80"))
TURN_WARNINGS = {
    25: (
        "[25 tool turns used. A first complete version of the deliverable "
        "must exist at the exact path the task names by turn 30 at the "
        "latest. If it does not, stop exploring and write it now from what "
        "you have, then improve it in place.]"
    ),
    40: (
        "[40 tool turns used, 40 left. Check the deliverable exists at the "
        "exact path the task names and opens correctly. If it is missing, "
        "write it now before any more analysis.]"
    ),
    55: (
        "[55 tool turns used, 25 left. The deliverable package must be "
        "complete and finalised by now: stop exploring, package and "
        "verify it, then only improve it in place.]"
    ),
    75: (
        "[75 tool turns used, 5 left. Finish the deliverable now and "
        "verify it; no new exploration.]"
    ),
}
RESULT_CHARS = 8_000  # a longer tool result loses its middle
# Every PRUNE_EVERY turns, tool results older than the newest
# PRUNE_KEEP_FULL are cut to CUT_KEEP characters. Batched like this, the
# one-time prompt-cache rewrite is amortised over the turns saved.
PRUNE_EVERY = 20
PRUNE_KEEP_FULL = 15
# Attached images are resent every turn; after this many turns they are
# swapped for a text placeholder (view_image can show them again).
IMAGE_DROP_TURN = 25
# Seconds between retries once the SDK's own quick retries are exhausted.
RETRY_WAITS = (5, 15, 30, 60, 120)
# How endpoints word a 400 saying the conversation no longer fits the context
# window: Claude, OpenAI and vLLM, Gemini, xAI.
CONTEXT_FULL = re.compile(
    r"context.?(length|window)|prompt is too long|maximum prompt length"
    r"|exceed[^.]{0,40}(token|context)",
    re.I,
)
CUT_KEEP = 1000  # characters a tool result keeps once the context is full
# times in a row an empty or cut-off reply gets a "continue" before the run
# stops
MAX_NUDGES = 3
# Caps runaway reasoning in a single turn; tool-call arguments and
# write_file bodies in dev runs stayed far below this.
MAX_OUTPUT_TOKENS = int(os.environ.get("MAX_OUTPUT_TOKENS", "10000"))
# MCP tools are offered as direct functions up to this many characters of
# JSON schema; larger tool sets get mcp_find/mcp_call and a name catalog.
DIRECT_MCP_CHARS = 40_000
MAX_TOOLS = 128
MCP_RESULT_CHARS = 16_000
# Deliverable gate: turns it may add past MAX_TURNS to let the model fix a
# missing/invalid deliverable, and a cap on how many times a text-only reply
# can be sent back because the gate is not satisfied.
GATE_STEP_TURNS = 8
GATE_MAX_EXTRA_TURNS = 24
GATE_MAX_FORCE = 12
GATE_MIN_SEC = 60  # do not start a gate rescue turn with less time left
GATE = delivgate  # module alias
# Claude caches a prompt prefix only when marked with cache_control. Each call
# marks the system prompt and the latest message (using 2 of Claude's 4 cache
# breakpoints) so each turn reads the prior conversation from cache. Other
# providers cache automatically without markers.
CACHE_MARK = "claude" in MODEL.lower()
# Images attached to the first message / returned by view_image. Caps keep a
# task full of drawings from blowing the request size; the model can still
# view_image anything left out.
IMAGE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
MAX_IMAGES = 8
MAX_IMAGE_BYTES = 4_000_000
MAX_TOTAL_IMAGE_BYTES = 16_000_000

# The evaluator sets OPENAI_BASE_URL and OPENAI_API_KEY for every model.
# The SDK handles quick retries; recover() handles longer backoffs. Because
# calls are non-streaming, a max-effort response can take over 15 minutes
# before any bytes arrive, so the timeout matches the egress proxy's 30-minute
# idle limit.
# Some providers (MegaSeek) reject the default OpenAI SDK User-Agent with 403.
_UA = os.environ.get(
    "MODEL_HTTP_UA",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36",
)
client = openai.AsyncOpenAI(max_retries=5, timeout=1800, default_headers={"User-Agent": _UA})

SYSTEM = """You are an expert engineer working on a task in a Linux container with no internet access. Your tools \
act inside it, and bash starts in {workdir}. Read the task and the files it points to before you start. Drawings \
and other images in the workdir are attached to the first message; use the view_image tool to look at any other \
image file you find (read_file cannot show images). Compute with \
code, not by hand. Write each deliverable exactly where and in the format the task asks, then open it again to check \
it. When you are done, reply without calling a tool: a short summary of each deliverable, where it is, and the key \
results. Work efficiently: you have a limited number of tool turns and every turn is billed on the whole \
conversation so far. Batch independent commands into one bash call, pipe large output through head/grep/wc \
instead of printing whole files, write a script once and rerun it rather than re-reading inputs, and create a \
complete deliverable early, then improve it in place. You have at most 80 tool turns: a first complete \
version of the deliverable MUST be written at its output path (files/, or exactly where the task directs) \
by turn 25-30 at the latest, before half your turns are gone. Solvers and scratch work may live in work/, \
but the deliverable package itself must already exist there early; never leave all packaging to the end, \
because running out of turns with the package unwritten scores zero however good the analysis is. Update \
the package in place as results improve. Never reply with a plan or progress update on its own: \
a reply without a tool call ends the task, so keep calling tools until the deliverable is written and verified. \
Before the run can end, an artifact gate checks that every deliverable the task names exists at its exact path, is a valid file of its format, and was created or updated this run; if the gate fails you will be told exactly what is wrong and must fix it with tool calls before finishing.{mcp}"""

# MCP prompt sections.
MCP_DIRECT = """

The task also offers its own tools (functions named <server>__<tool>)."""
MCP_CATALOG = """

The task also offers its own tools, listed below by server. Call mcp_find to see a tool's parameters, then mcp_call to run it.
{catalog}"""



def tool(name, description, required, **properties):
  """Builds an OpenAI function-tool definition dictionary.

  Args:
    name: Tool function name.
    description: Human-readable tool description.
    required: Parameter names that must be supplied.
    **properties: Parameter names mapped to their JSON Schema definitions.

  Returns:
    An OpenAI function-tool specification dictionary.
  """
  return {
      "type": "function",
      "function": {
          "name": name,
          "description": description,
          "parameters": {
              "type": "object",
              "properties": properties,
              "required": list(required),
          },
      },
  }


TOOLS = [
    tool(
        "bash",
        "Run a bash command (120 s limit) and return its exit code and output.",
        ["command"],
        command={"type": "string"},
        timeout_sec={
            "type": "integer",
            "description": "Optional timeout in seconds (max 600).",
        },
    ),
    tool("read_file", "Read a text file.", ["path"], path={"type": "string"}),
    tool(
        "view_image",
        "Look at an image file (png/jpg/jpeg/webp); the image is shown to "
        "you in the next message.",
        ["path"],
        path={"type": "string"},
    ),
    tool(
        "write_file",
        "Create or overwrite a file; parent folders are created.",
        ["path", "content"],
        path={"type": "string"},
        content={"type": "string"},
        append={
            "type": "boolean",
            "description": "Append to the file instead of overwriting.",
        },
    ),
]
MCP_TOOLS = [
    tool(
        "mcp_find",
        "Show the description and parameters of the task's own tools that "
        "match a query.",
        ["query"],
        query={
            "type": "string",
            "description": "A tool name, or words describing what you need.",
        },
    ),
    tool(
        "mcp_call",
        "Run one of the task's own tools.",
        ["tool", "arguments"],
        tool={"type": "string", "description": "The tool's name as listed."},
        arguments={"type": "object"},
    ),
]


class MCPServer(taskbridge.MCPClient):
  """Client wrapper for one task MCP server and its discovered tools."""

  def __init__(self, session, spec):
    super().__init__(session, spec["url"], client="gate-harness")
    self.name = spec["name"]
    self.tools = []

  async def start(self):
    """Initializes the session and fetches the server's tool list."""
    await self.initialize()
    self.tools = await self.list_tools()

  async def call(self, name, arguments):
    """Calls tool `name` with `arguments` and formats the result as text."""
    result = await self.call_tool(name, arguments)
    parts = []
    content = (
        result.get("content") if isinstance(result.get("content"), list) else []
    )
    for item in content:
      kind = item.get("type") if isinstance(item, dict) else None
      if kind == "text":
        parts.append(str(item.get("text", "")))
      elif kind == "resource":
        parts.append(json.dumps(item.get("resource"))[:MCP_RESULT_CHARS])
      elif kind == "resource_link":
        parts.append(json.dumps(item)[:MCP_RESULT_CHARS])
      else:
        parts.append(f"[{kind or 'unknown'} content not shown]")
    if not parts and result.get("structuredContent") is not None:
      parts.append(json.dumps(result["structuredContent"]))
    text = "\n".join(parts) or "(no content)"
    return f"error: {text}" if result.get("isError") else text


def unique_name(name, taken):
  """Truncates `name` to 64 chars and adds `_2`, `_3`, ... if taken."""
  candidate, n = name[:64], 1
  while candidate in taken:
    n += 1
    candidate = f"{name[:63 - len(str(n))]}_{n}"
  return candidate


def find_mcp(mcp, query):
  """Finds MCP tools matching `query` and formats their schemas."""
  words = [w for w in re.split(r"[^a-z0-9]+", query.lower()) if w]

  def score(item):
    name, (_, t) = item
    text = f"{name} {t.get('description') or ''}".lower()
    return (
        (query == name) * 100
        + sum(w in name.lower() for w in words) * 3
        + sum(w in text for w in words)
    )

  best = [
      item
      for item in sorted(mcp.items(), key=score, reverse=True)[:8]
      if score(item) > 0
  ]
  if not best:
    return f"no tool matches {query!r}; the names are listed in the system prompt"
  found = [
      f"{name}: {(t.get('description') or '')[:400]}\nparameters:"
      f" {json.dumps(t.get('inputSchema') or {})}"
      for name, (_, t) in best
  ]
  while len(found) > 1 and len("\n\n".join(found)) > MCP_RESULT_CHARS:
    found.pop()
  return "\n\n".join(found)


async def connect_mcp(session):
  """Connects to the task's MCP servers and builds the tool list + prompt.

  Small tool sets are exposed directly as `<server>__<tool>` functions; larger
  ones use `mcp_find`/`mcp_call` with a name catalog in the system prompt.

  Args:
    session: Active taskbridge session with `mcp_servers`.

  Returns:
    `(tools, mcp, prompt_section)`: the full function-tool list, a mapping
    from offered name to `(server, tool_dict)`, and the system prompt text.
  """
  mcp = {}
  tools = list(TOOLS)
  for spec in session.mcp_servers:
    server = MCPServer(session, spec)
    try:
      await server.start()
    except Exception as exc:  # server absent: log and carry on
      await session.log(f"MCP server {server.name} unavailable: {exc}")
      continue
    for t in server.tools:
      raw = re.sub(r"[^A-Za-z0-9_-]", "_", f"{server.name}__{t['name']}")
      mcp[unique_name(raw, mcp)] = (server, t)
    await session.log(f"MCP server {server.name}: {len(server.tools)} tools")
  if not mcp:
    return tools, mcp, ""
  functions = [
      {
          "type": "function",
          "function": {
              "name": name,
              "description": (t.get("description") or t["name"])[:1024],
              "parameters": (
                  {
                      k: v
                      for k, v in (t.get("inputSchema") or {}).items()
                      if k != "$schema"
                  }
                  or {"type": "object", "properties": {}}
              ),
          },
      }
      for name, (_, t) in mcp.items()
  ]
  if (
      len(json.dumps(functions)) <= DIRECT_MCP_CHARS
      and len(tools) + len(functions) <= MAX_TOOLS
  ):
    tools += functions
    return tools, mcp, MCP_DIRECT
  tools += MCP_TOOLS
  servers = {}
  for name, (server, _) in mcp.items():
    servers.setdefault(server.name, []).append(name)
  catalog = "\n".join(f"{s}: {', '.join(n)}" for s, n in servers.items())
  return tools, mcp, MCP_CATALOG.format(catalog=catalog)


def clip(text):
  """Truncates `text` in the middle if it exceeds `RESULT_CHARS` characters.

  Args:
    text: Tool output string to clip.

  Returns:
    The original string if within `RESULT_CHARS`, or a middle-truncated string.
  """
  if len(text) <= RESULT_CHARS:
    return text
  half = RESULT_CHARS // 2
  return (
      f"{text[:half]}\n[... {len(text) - RESULT_CHARS} characters cut"
      f" ...]\n{text[-half:]}"
  )


def image_part(path, data):
  """Builds an OpenAI image_url content part from raw image bytes.

  Args:
    path: Image path, used only for its extension.
    data: Raw image bytes.

  Returns:
    The content part dict, or `None` for an unsupported extension.
  """
  mime = IMAGE_MIME.get(os.path.splitext(path)[1].lower())
  if mime is None:
    return None
  encoded = base64.b64encode(data).decode("ascii")
  return {
      "type": "image_url",
      "image_url": {"url": f"data:{mime};base64,{encoded}"},
  }


async def initial_images(session):
  """Finds images in the workdir to attach to the first message.

  Args:
    session: Active `taskbridge.Session` connected to the task container.

  Returns:
    `(parts, paths)`: image_url content parts and the workdir-relative
    paths they came from, capped at `MAX_IMAGES` files and
    `MAX_TOTAL_IMAGE_BYTES` total. Both empty when there are no images or
    anything goes wrong, so the run falls back to text only.
  """
  try:
    found = await session.exec(
        "find . -type f \\( -iname '*.png' -o -iname '*.jpg'"
        " -o -iname '*.jpeg' -o -iname '*.webp' \\)"
        " -printf '%s\\t%p\\n' 2>/dev/null | sort -k2 | head -64"
    )
    if found["exit_code"] != 0:
      return [], []
    parts, paths, total = [], [], 0
    for line in found["output"].splitlines():
      if len(parts) >= MAX_IMAGES:
        break
      size, _, rel = line.partition("\t")
      try:
        size = int(size)
      except ValueError:
        continue
      if not rel or size > MAX_IMAGE_BYTES:
        continue
      if os.path.splitext(rel)[1].lower() not in IMAGE_MIME:
        continue
      if total + size > MAX_TOTAL_IMAGE_BYTES:
        continue
      path = os.path.join(session.workdir, rel[2:] if rel.startswith("./")
                          else rel)
      part = image_part(rel, await session.read_file(path))
      if part is None:
        continue
      parts.append(part)
      paths.append(rel[2:] if rel.startswith("./") else rel)
      total += size
    if paths:
      await session.log(
          f"attached {len(paths)} workdir image(s): {', '.join(paths)}"
      )
    return parts, paths
  except Exception as exc:  # never let image attach break the run
    try:
      await session.log(f"image attach skipped: {type(exc).__name__}: {exc}")
    except Exception:
      pass
    return [], []


def marked(messages):
  """Returns the messages a model call sends.

  For Claude, this is a copy whose system prompt and newest message carry
  `cache_control`. The stored conversation stays as it is, so each turn marks
  its own newest message.

  Args:
    messages: The conversation so far, in OpenAI chat format.

  Returns:
    `messages` itself for other models, or the marked copy for Claude.
  """
  if not CACHE_MARK:
    return messages
  out = list(messages)
  for i in {0, len(out) - 1}:
    m, content = out[i], out[i].get("content")
    if isinstance(content, str) and content:
      out[i] = {
          **m,
          "content": [{
              "type": "text",
              "text": content,
              "cache_control": {"type": "ephemeral"},
          }],
      }
    elif isinstance(content, list) and content:
      # Mark the last text part; image_url parts take no cache_control.
      parts = list(content)
      for j in range(len(parts) - 1, -1, -1):
        if isinstance(parts[j], dict) and parts[j].get("type") == "text":
          parts[j] = {**parts[j], "cache_control": {"type": "ephemeral"}}
          out[i] = {**m, "content": parts}
          break
    else:
      out[i] = {**m, "cache_control": {"type": "ephemeral"}}
  return out


async def run_tool(session, fn, mcp=None):
  """Executes a single tool call in the task container and returns its output.

  Rewrites `fn["arguments"]` as canonical JSON (or `"{}"` if invalid) so the
  conversation history remains valid for strict endpoints. Any tool failure is
  returned as an error string for the model.

  Args:
    session: Active `taskbridge.Session` connected to the task container.
    fn: Function-call dictionary containing `name` and `arguments`.
    mcp: Mapping from offered MCP tool name to `(server, tool_dict)`.

  Returns:
    `(text, part)`: the clipped tool output to send back to the model, and
    an image_url content part to show it in a following user message (only
    view_image produces one, otherwise `None`).
  """
  name = fn["name"]
  mcp = mcp or {}
  try:
    args = json.loads(fn["arguments"] or "{}")
    if not isinstance(args, dict):
      raise TypeError("not a JSON object")
    fn["arguments"] = json.dumps(args, allow_nan=False)
  except (TypeError, ValueError) as exc:
    fn["arguments"] = "{}"
    return (
        f"error: the arguments are not a JSON object ({exc}); send the call"
        " again",
        None,
    )
  try:
    if name == "mcp_call":
      tool_name = str(args.get("tool", ""))
      sub = args.get("arguments") or {}
      if isinstance(sub, str):
        sub = json.loads(sub) if sub.strip() else {}
      if tool_name not in mcp:
        return f"error: no tool named {tool_name!r}; use mcp_find", None
      server, t = mcp[tool_name]
      return clip(await server.call(t["name"], sub if isinstance(sub, dict) else {})), None
    if name == "mcp_find":
      return find_mcp(mcp, str(args.get("query", ""))), None
    if name in mcp:
      server, t = mcp[name]
      return clip(await server.call(t["name"], args)), None
    if name == "bash":
      timeout = args.get("timeout_sec")
      tsec = 120
      if isinstance(timeout, (int, float)) and timeout > 0:
        tsec = min(600, max(1, int(timeout)))
      result = await session.exec(args["command"], timeout_sec=tsec)
      return clip(f"exit code {result['exit_code']}\n{result['output']}"), None
    if name == "read_file":
      if os.path.splitext(args["path"])[1].lower() in IMAGE_MIME:
        return (
            f"{args['path']} is an image; read_file returns text only. "
            "Call view_image with this path to look at it.",
            None,
        )
      return clip(
          (await session.read_file(args["path"])).decode("utf-8", "replace")
      ), None
    if name == "view_image":
      data = await session.read_file(args["path"])
      if len(data) > MAX_IMAGE_BYTES:
        return (
            f"error: {args['path']} is {len(data)} bytes, over the "
            f"{MAX_IMAGE_BYTES} view_image accepts; downscale it first "
            "(e.g. with Python/PIL via bash) and view the smaller copy",
            None,
        )
      part = image_part(args["path"], data)
      if part is None:
        return (
            f"error: view_image supports png/jpg/jpeg/webp, not "
            f"{args['path']}",
            None,
        )
      return f"image {args['path']} ({len(data)} bytes) shown next", part
    if name == "write_file":
      size = await session.write_file(
          args["path"], args["content"], append=bool(args.get("append"))
      )
      return f"wrote {size} bytes to {args['path']}", None
    return f"error: there is no tool named {name}", None
  # ValueError: content with an unpaired surrogate
  except (taskbridge.TaskError, KeyError, ValueError, TypeError) as exc:
    return f"error: {type(exc).__name__}: {exc}", None


async def recover(session, messages, exc, waits, until):
  """Handles a failed model call and returns whether to retry.

  On a 400 context-overflow error, shortens the oldest tool results. On a rate
  limit, server error, or connection drop, sleeps for the next interval in
  `RETRY_WAITS` (capped at the wrap-up deadline). Errors are logged rather than
  added to the conversation.

  Args:
    session: Active `taskbridge.Session` for the task.
    messages: The conversation, shortened in place when the context is full.
    exc: The `openai.APIError` the call raised.
    waits: Iterator over the remaining intervals in `RETRY_WAITS`.
    until: Seconds before the time limit at which the wrap-up starts.

  Returns:
    `True` to retry the call, `False` to re-raise.
  """
  status = getattr(exc, "status_code", None)  # None: no HTTP answer
  if status == 400 and CONTEXT_FULL.search(str(exc)):
    return await shorten(session, messages)
  wait = next(waits, None)
  if wait is None or not (
      status is None or status in (408, 409, 429) or status >= 500
  ):
    return False
  left = session.time_left()
  if left is not None and left > until:
    wait = min(wait, left - until)
  await session.log(
      f"model call failed ({str(exc)[:200]}); again in {wait:.0f} s"
  )
  await asyncio.sleep(wait)
  return True


async def shorten(session, messages):
  """Truncates the older half of long tool results to `CUT_KEEP` characters.

  Repeated calls truncate progressively newer results. Claude's thinking blocks
  are kept intact because each block's signature is self-contained and Claude
  rejects tool loops if the latest assistant turn loses its thinking block.

  Args:
    session: Active `taskbridge.Session` for the task.
    messages: The conversation, modified in place.

  Returns:
    Whether any tool result was truncated.
  """
  long = [
      n
      for n, m in enumerate(messages)
      if m["role"] == "tool" and len(m["content"]) > 2 * CUT_KEEP
  ]
  if not long:
    return False
  cut = long[: max(1, len(long) // 2)]
  for n in cut:
    messages[n]["content"] = (
        messages[n]["content"][:CUT_KEEP]
        + "\n[... cut to save context; run the tool again if needed]"
    )
  await session.log(f"context full: cut {len(cut)} old tool results")
  return True


async def prune(session, messages):
  """Cuts old tool results to `CUT_KEEP` characters, in place.

  The newest `PRUNE_KEEP_FULL` tool results stay whole; older long ones
  keep their head plus a note. Each message is cut at most once, so the
  history stays stable between prunes and the prompt cache keeps hitting.

  Args:
    session: Active `taskbridge.Session` for the task.
    messages: The conversation, modified in place.

  Returns:
    How many tool results were cut.
  """
  tools = [n for n, m in enumerate(messages) if m["role"] == "tool"]
  cut = 0
  for n in tools[:-PRUNE_KEEP_FULL] if len(tools) > PRUNE_KEEP_FULL else []:
    content = messages[n]["content"]
    if isinstance(content, str) and len(content) > 2 * CUT_KEEP:
      messages[n]["content"] = (
          content[:CUT_KEEP]
          + "\n[... cut to save tokens; run the tool again if needed]"
      )
      cut += 1
  if cut:
    await session.log(f"prune: cut {cut} old tool results")
  return cut


def drop_images(messages):
  """Swaps attached image parts for a text placeholder, in place.

  Only the first user message carries attachments. The model can call
  view_image again if it still needs a drawing.

  Args:
    messages: The conversation, modified in place.

  Returns:
    How many image parts were dropped.
  """
  dropped = 0
  for m in messages[:2]:
    content = m.get("content")
    if not isinstance(content, list):
      continue
    kept = []
    for part in content:
      if isinstance(part, dict) and part.get("type") == "image_url":
        dropped += 1
      else:
        kept.append(part)
    if dropped:
      kept.append({
          "type": "text",
          "text": (
              f"[{dropped} attached image(s) removed to save tokens; "
              "use view_image to look at them again]"
          ),
      })
      m["content"] = kept
  return dropped


GATE_SNAPSHOT_SEC = 180
GATE_EXEC_SEC = 300
GATE_RESCUE = """The run cannot finish yet: the deliverable gate checked the files on \
disk and found problems. Deliverable gate result:
{report}

What the task requires:
{manifest}

Fix every FAIL above now with tool calls: write the missing or invalid \
deliverable files at the exact paths the task names (a real file of the \
format, not a placeholder), rebuild/refresh the package if the gate says it \
is stale, then reply again with your summary. Do not repeat a plan: act."""


async def solve(session):
  """Runs the minimal tool-calling loop on `session` until completion.

  Args:
    session: Active `taskbridge.Session` for the task.

  Returns:
    The final summary message from the model.
  """
  parts, paths = await initial_images(session)
  if parts:
    first = {
        "role": "user",
        "content": [
            {
                "type": "text",
                "text": (
                    session.instruction
                    + "\n\n[Attached image(s) from the workdir, in order: "
                    + ", ".join(paths)
                    + ". Use view_image for any other image file.]"
                ),
            },
            *parts,
        ],
    }
  else:
    first = {"role": "user", "content": session.instruction}
  messages = [
      {"role": "system", "content": ""},
      first,
  ]
  # ---- deliverable gate: parse instruction, snapshot the watched paths ----
  try:
    spec = GATE.parse_spec(session.instruction, session.workdir)
  except Exception as exc:  # never let the gate break the run
    await session.log(f"deliverable gate disabled (parse failed): {exc}")
    spec = {}
  baseline = None
  if spec:
    try:
      await session.log(
          "deliverable gate plan:\n" + GATE.manifest_text(spec)
      )
      snap = await session.exec(
          GATE.snapshot_command(spec), timeout_sec=GATE_SNAPSHOT_SEC
      )
      baseline = GATE.parse_output(snap["output"])
      if baseline is None:
        await session.log(
            "deliverable gate: snapshot unparsable: "
            + repr(snap["output"][-300:])
        )
    except Exception as exc:
      await session.log(
          f"deliverable gate: snapshot failed: {type(exc).__name__}: {exc}"
      )
  gate_cache = {"turn": -1, "res": None}

  async def gate_check(force=False):
    """Runs the in-container gate; returns its result dict or None."""
    if not spec or baseline is None:
      return None
    if not force and gate_cache["turn"] == turns:
      return gate_cache["res"]
    try:
      res = await session.exec(
          GATE.gate_command(spec, baseline), timeout_sec=GATE_EXEC_SEC
      )
      parsed = GATE.parse_output(res["output"])
      if parsed is None:
        await session.log(
            "deliverable gate: unparsable output: "
            + repr(res["output"][-300:])
        )
      else:
        await session.log(
            "deliverable gate: "
            + json.dumps({
                "ok": parsed.get("ok"),
                "failures": parsed.get("failures"),
                "actions": parsed.get("actions"),
            })[:2000]
        )
    except Exception as exc:
      await session.log(
          f"deliverable gate: exec failed: {type(exc).__name__}: {exc}"
      )
      parsed = None
    gate_cache.update(turn=turns, res=parsed)
    return parsed

  async def rescue_message(res):
    """Builds the user message that sends a failed gate back to the model."""
    return {
        "role": "user",
        "content": GATE_RESCUE.format(
            report=GATE.format_report(res),
            manifest=GATE.manifest_text(spec),
        ),
    }

  # head: the start of an answer cut off at the output limit
  nudges, head, waits = 0, "", iter(RETRY_WAITS)
  done_nudges = 0  # text-only replies sent back to keep working
  turns = 0  # model replies that called a tool
  loose_turns = 0  # extra tool turns granted after a failed gate
  rescue_granted = 0  # total extra tool turns granted
  gate_reports = 0  # failed gate reports sent back to the model
  system_text = SYSTEM.format(workdir=session.workdir, mcp="")
  mcp_tools, mcp = [], {}
  if session.mcp_servers:
    try:
      mcp_tools, mcp, mcp_prompt = await connect_mcp(session)
      system_text = SYSTEM.format(
          workdir=session.workdir, mcp=mcp_prompt
      )
    except Exception as exc:
      await session.log(f"MCP setup failed: {type(exc).__name__}: {exc}")
  tools = TOOLS + mcp_tools
  messages[0]["content"] = system_text

  while True:
    left = session.time_left()  # None when the task has no time limit
    if left is not None and left <= 1:
      return session.final_message
    time_low = left is not None and left < WRAP_UP_SEC
    over = turns >= MAX_TURNS and loose_turns <= 0
    wrap_up = time_low or over
    if (
        wrap_up
        and not time_low
        and spec
        and rescue_granted < GATE_MAX_EXTRA_TURNS
        and gate_reports < GATE_MAX_FORCE
    ):
      # Turn budget spent: check the gate before wrapping up; a failed gate
      # buys the model a few more tool turns to fix the deliverable.
      res = await gate_check()
      if res is not None and not res.get("ok"):
        gate_reports += 1
        grant = min(GATE_STEP_TURNS, GATE_MAX_EXTRA_TURNS - rescue_granted)
        loose_turns += grant
        rescue_granted += grant
        await session.log(
            f"gate rescue #{gate_reports}: {grant} more tool turn(s)"
        )
        messages.append(await rescue_message(res))
        continue
    if wrap_up and messages[-1:] != [WRAP_UP]:  # asked once, also on a retry
      messages.append(dict(WRAP_UP))
    try:  # a call still running when the wrap-up starts is stopped
      reply = await asyncio.wait_for(
          client.chat.completions.create(
              model=MODEL,
              messages=marked(messages),
              tools=tools,
              tool_choice="none" if wrap_up else "auto",
              reasoning_effort=EFFORT,
              max_completion_tokens=MAX_OUTPUT_TOKENS,
          ),
          (
              None
              if left is None or wrap_up
              else max(1.0, left - WRAP_UP_SEC)
          ),
      )
    except asyncio.TimeoutError:
      continue
    except openai.APIError as exc:
      if await recover(session, messages, exc, waits, WRAP_UP_SEC):
        continue
      raise
    if not getattr(reply, "choices", None):
      # Some endpoints answer a plain-text body with HTTP 200 (FreeModel
      # sends an SSE-style overloaded_error/empty_answer); the SDK hands
      # it back as a string. Back off on the long retry schedule instead
      # of dying with the last narration as the final message.
      await session.log(
          f"model reply was not JSON ({type(reply).__name__}): "
          f"{str(reply)[:200]!r}"
      )
      wait = next(waits, None)
      if wait is None:
        return session.final_message
      await asyncio.sleep(wait)
      continue
    waits = iter(RETRY_WAITS)
    if reply.usage:
      details = getattr(reply.usage, "prompt_tokens_details", None)
      await session.usage(
          MODEL,
          reply.usage.prompt_tokens,
          reply.usage.completion_tokens,
          getattr(details, "cached_tokens", 0) or 0,
      )
    message, cut = (
        reply.choices[0].message,
        reply.choices[0].finish_reason == "length",
    )
    text = head + (message.content or "")
    if text:
      # what taskbridge sends if the time runs out first
      session.final_message = text
    # Send the message back as the endpoint returned it: Gemini refuses a tool
    # call that comes back without its thought signature, which is one of the
    # endpoint's own fields.
    turn = message.model_dump(exclude_none=True)
    if wrap_up or not message.tool_calls:
      # The model wants to end (or was forced to). The deliverable gate decides
      # whether the run may end here.
      res = None
      if spec and not wrap_up:
        res = await gate_check()
      elif spec and wrap_up:
        res = await gate_check(force=True)
      if res is not None and not res.get("ok"):
        now_left = session.time_left()
        room = now_left is None or now_left > WRAP_UP_SEC
        if (
            room
            and gate_reports < GATE_MAX_FORCE
            and rescue_granted < GATE_MAX_EXTRA_TURNS
        ):
          gate_reports += 1
          grant = min(GATE_STEP_TURNS, GATE_MAX_EXTRA_TURNS - rescue_granted)
          loose_turns += grant
          rescue_granted += grant
          await session.log(
              f"gate rescue #{gate_reports}: {grant} more tool turn(s); "
              f"failures: {res.get('failures')}"
          )
          if message.content:
            messages.append(turn)
          messages.append(await rescue_message(res))
          continue
        # No time or budget for a rescue: keep the gate's auto-fix actions
        # (e.g. packaging submission.zip) and end the run.
        await session.log("gate: no rescue possible; ending with gate failing")
        return session.final_message
      if res is not None and res.get("ok"):
        if message.content and not cut:
          messages.append(turn)
        return session.final_message
      if wrap_up or nudges == MAX_NUDGES:
        return session.final_message
      if message.content and not cut:
        # A text-only reply used to end the run, but weaker models send
        # plan/progress narration mid-task and lose the deliverable.
        # Send it back a few times; a finished agent just repeats its
        # summary and the run ends then.
        if done_nudges >= MAX_NUDGES:
          return session.final_message
        done_nudges += 1
        messages.append(turn)
        messages.append({
            "role": "user",
            "content": (
                "That reply had no tool call, which ends the task. If "
                "the deliverable is written and verified, reply with "
                "your summary again. Otherwise continue now with tool "
                "calls until it is."
            ),
        })
        continue
      nudges, head = nudges + 1, text
      if message.content:  # cut off at the output limit
        messages.append(turn)
      messages.append({
          "role": "user",
          "content": (
              "Your reply was cut off; continue where it stopped."
              if cut
              else "Continue the task, and finish with your summary."
          ),
      })
      continue
    nudges, head = 0, ""
    turns += 1
    if loose_turns > 0:
      loose_turns -= 1
    if turns % PRUNE_EVERY == 0:
      await prune(session, messages)
    if turns == IMAGE_DROP_TURN:
      dropped = drop_images(messages)
      if dropped:
        await session.log(f"dropped {dropped} attached image(s)")
    messages.append(turn)
    shown = []
    for call in turn["tool_calls"]:
      await session.log(
          f"{call['function']['name']} {call['function']['arguments'][:200]}"
      )
      content, part = await run_tool(session, call["function"], mcp)
      messages.append(
          {"role": "tool", "tool_call_id": call["id"], "content": content}
      )
      if part is not None:
        shown.append(part)
    if shown:
      # Tool results cannot carry images; show them in a user turn.
      messages.append({
          "role": "user",
          "content": [
              {"type": "text", "text": "[view_image result(s)]"},
              *shown,
          ],
      })
    notes = []
    if turns in TURN_WARNINGS:
      notes.append(TURN_WARNINGS[turns])
      if spec and turns >= 40:
        res = await gate_check(force=True)
        if res is not None:
          notes.append(GATE.format_report(res))
    if left is not None:
      notes.append(f"[{int(session.time_left() // 60)} minutes left]")
    if notes:
      last = messages[-1]
      if isinstance(last["content"], str):
        last["content"] += "\n" + "\n".join(notes)
      else:
        last["content"] = [
            *last["content"],
            {"type": "text", "text": "\n".join(notes)},
        ]


if __name__ == "__main__":
  taskbridge.run(solve)
