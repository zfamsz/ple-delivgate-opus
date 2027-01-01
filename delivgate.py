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

"""Deliverable manifest parsing and an in-container artifact gate.

The harness calls `parse_spec(instruction, workdir)` before the run starts,
takes a filesystem snapshot of the watched locations, and after the model
stops (and at wrap-up) runs `gate_command()` inside the task container. The
gate:

- rebuilds a stale or missing `output/submission.zip` from the loose
  deliverable files beside it (an archive whose loose files are newer is
  silently graded stale, and a missing archive scores zero),
- verifies every explicit deliverable path from the task instruction exists,
  changed since the snapshot, has a plausible size, and opens as its format,
- verifies named deliverables ("a Word document named X.docx") exist somewhere
  under the workdir and changed,
- verifies "save the files under output/" style directory deliverables have at
  least one new or changed file.

The gate only reads paths the task's own instruction names. It never looks at
tests/ or grader files.
"""

import base64
import json
import os
import re
import shutil

# File extensions a deliverable can carry.
EXTS = (
    "docx|xlsx|pptx|pdf|zip|dxf|ifc|md|csv|json|py|eml|txt|png|jpg|jpeg"
)
ABS_RE = re.compile(
    r"(?<![\w.+-])(/(?:[\w.+-]+/)*[\w.+-]+\.(?:" + EXTS + r"))(?![\w])"
)
REL_RE = re.compile(
    r"(?<![\w./%+-])((?:[\w.+-]+/)*[\w.+-]+\.(?:" + EXTS + r"))(?![\w])"
)
NAMED_RE = re.compile(
    r"\bnamed\s+[`'\"]?([\w.+-]+\.(?:docx|xlsx|pptx|pdf|zip|dxf|csv|md))"
    r"[`'\"]?",
    re.I,
)
OUTDIR_RE = re.compile(
    r"(?:under|into|in|is|to)\s+[`'\"]?output/?[`'\"]?(?=\s|[,.;)]|$)", re.I
)
SAVE_CTX = re.compile(
    r"\b(save[ds]?|writ(?:e|ten|ing)|deliver(?:able|ed|y|ables)?|submit(?:ted)?"
    r"|hand\s+back|named|output|place|put)\b|"
    r"script at|answer file|final file",
    re.I,
)
SKIP_CTX = re.compile(
    r"\b(default|optional|may write|you may|next to|e\.g\.|example[s]?"
    r"|template[s]?|input[s]?|as input|provided|read first|review\)|against)"
    r"\b",
    re.I,
)
# A strong instruction to write/save the path overrides a nearby weak skip word.
SAVE_STRONG = re.compile(
    r"\b(save[ds]?\s+(?:it|the|this|your|as|the finished|the memo|the record)"
    r"|save\s+as|writ(?:e|ten)\s+(?:the|your|each|these|it|them|a\b|one\b)"
    r"|deliver(?:able|ables|ed|y)?\s+(?:to|is|are|at|file|files|path)"
    r"|hand\s+back|must\s+be\s+(?:saved|written)|output/|submission/)[^\n]{0,40}$",
    re.I,
)
SKIP_BASENAMES = {
    "task.md",
    "instruction.md",
    "readme.md",
    "requirements.txt",
    "oracle_client.py",
    "agent_view.json",
    ".keep",
}
# Upper bounds on members a zip may hold before auto-packaging steps aside.
MAX_AUTO_ZIP_FILES = 400
MAX_AUTO_ZIP_BYTES = 120_000_000
# Files under these directories are never scanned for named deliverables.
PRUNE_DIRS = {
    ".git",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    "tools",
    ".cache",
    "proc",
    "sys",
    "dev",
    "usr",
    "opt",
    "var",
    "run",
}
# Minimum plausible byte size by extension.
MIN_BYTES = {
    "docx": 2000,
    "xlsx": 2000,
    "pptx": 2000,
    "pdf": 400,
    "zip": 100,
    "dxf": 100,
    "ifc": 100,
    "json": 2,
    "csv": 2,
    "md": 20,
    "py": 40,
    "txt": 1,
    "eml": 20,
    "png": 100,
    "jpg": 100,
    "jpeg": 100,
}


def _ctx(text, start, end):
  return text[max(0, start - 100) : min(len(text), end + 40)]


def _is_skipped_path(path, ctx):
  base = os.path.basename(path)
  if base.lower() in SKIP_BASENAMES:
    return True
  low = path.lower()
  if any(
      s in low
      for s in (
          "/templates/",
          "templates/",
          "/tmp/",
          "__pycache__",
          "node_modules",
          "/usr/",
          "/opt/",
          "/etc/",
      )
  ):
    return True
  if base.lower().endswith(".schema.json"):
    return True
  return False


def _required_members(instruction):
  """Extracts concrete member names a submission.zip should contain."""
  text = instruction

  # Pick out the deliverable section(s): a heading naming what is delivered,
  # running up to the next top-level section (judging, verifier, packaging).
  sec_re = re.compile(
      r"(?mi)^#{1,3} ([^\n]*(?:deliverable|what to deliver|what you must"
      r" deliver)[^\n]*)$"
  )
  heads = list(re.finditer(r"(?m)^#{1,3} .*$", text))
  chunks = []
  for m in sec_re.finditer(text):
    start = m.end()
    end = len(text)
    for h in heads:
      if h.start() > start and not re.search(
          r"(?i)deliver", h.group(0)
      ):
        end = h.start()
        break
    chunks.append(text[start:end])
  # The archive description next to `submission.zip` also lists members.
  for hit in re.finditer(r"submission\.zip", text):
    chunks.append(text[hit.start() : hit.start() + 9000])
  if not chunks:
    return []

  names = []
  for chunk in chunks:
    # Drop fenced code blocks (schemas, examples, shell snippets).
    chunk = re.sub(r"```.*?```", "", chunk, flags=re.S)
    for m in re.finditer(
        r"`([\w.+-]+\.(?:" + EXTS + r"))`", chunk
    ):
      n = m.group(1)
      if n.endswith(".zip") or "/" in n or n.lower() in SKIP_BASENAMES:
        continue
      if re.search(r"_[A-Z]\.", n):
        continue  # placeholder pattern such as CT_SCHEDULE_P.dxf
      before = chunk[max(0, m.start() - 40) : m.start()].lower()
      # Only a filename introduced as an example/template (right before the
      # backtick) is skipped; "columns per schema.json.\n2. `x.csv`" is a
      # real deliverable.
      if re.search(
          r"(?:e\.g\.|for example|such as|like|template[:\s]+|example[:\s]+"
          r"|placeholder[:\s]+)\s*[`'\"]?$",
          before,
      ):
        continue
      if "/" not in m.group(1) and re.search(r"templates?/\s*$", before):
        continue
      if n not in names:
        names.append(n)
  return names[:60]


def parse_spec(instruction, workdir):
  """Builds the deliverable spec for one task instruction.

  Args:
    instruction: The task instruction text.
    workdir: Absolute workdir of the task container.

  Returns:
    A JSON-serializable dict describing zip, files, named, and dirs targets.
  """
  wd = workdir.rstrip("/") or "/"
  spec = {
      "workdir": wd,
      "zip": None,
      "out_dir": None,
      "required": [],
      "files": [],
      "named": [],
      "dirs": [],
  }
  ins = re.sub(r"\r\n?", "\n", instruction or "")
  # Instructions only; back matter about verification is irrelevant.
  cut = re.search(r"\n##\s+Verifier access", ins)
  body = ins[: cut.start()] if cut else ins

  def add_file(path):
    if path not in spec["files"]:
      spec["files"].append(path)

  # 1. Absolute deliverable paths.
  for m in ABS_RE.finditer(body):
    p = m.group(1)
    ctx = _ctx(body, m.start(), m.end())
    if _is_skipped_path(p, ctx):
      continue
    if p.startswith(wd + "/") or p.startswith("/filesystem/") or p.startswith(
        "/app/files/"
    ):
      before = body[max(0, m.start() - 110) : m.start()]
      strong = bool(SAVE_STRONG.search(before))
      if not strong:
        continue
      # A path mentioned only as an input to read (e.g. "read X.docx and
      # review") is not a deliverable; a path the text says to save is.
      if not strong and re.search(
          r"\b(read|review|open|from|against|per|is in|are in|holds?|contains?)\b"
          r"[^\n]{0,30}$",
          before,
          re.I,
      ):
        continue
      add_file(p)

  # 2. Relative deliverable paths (output/..., submission/..., named subpaths).
  for m in REL_RE.finditer(body):
    rel = m.group(1)
    ctx = _ctx(body, m.start(), m.end())
    if _is_skipped_path(rel, ctx):
      continue
    if rel.startswith("/"):
      continue
    prefixed = rel.startswith(("output/", "submission/"))
    before = body[max(0, m.start() - 110) : m.start()]
    strong = bool(SAVE_STRONG.search(before))
    has_ctx = strong or (
        bool(SAVE_CTX.search(before)) and not SKIP_CTX.search(ctx)
    )
    if prefixed:
      # output/model.ifc as a script default or optional side file is not a
      # graded deliverable.
      if SKIP_CTX.search(ctx):
        continue
      if "(default" in ctx.lower() or "argv" in ctx.lower():
        continue
    elif not has_ctx:
      continue
    if "/" in rel:
      add_file(os.path.join(wd, rel))
    elif has_ctx or prefixed:
      if rel not in spec["named"]:
        spec["named"].append(rel)

  # 3. "named X.docx" caught even when the window check missed it.
  for m in NAMED_RE.finditer(body):
    n = m.group(1)
    if "/" not in n and n not in spec["named"] and n.lower() not in (
        SKIP_BASENAMES
    ):
      spec["named"].append(n)

  # 4. A zip deliverable turns the whole thing into zip mode.
  zip_path = None
  for p in spec["files"]:
    if p.lower().endswith("submission.zip"):
      zip_path = p
      break
  if zip_path is None:
    m = re.search(r"`?output/submission\.zip`?", body)
    if m and re.search(r"write|deliver|submit|produce|package", body, re.I):
      zip_path = os.path.join(wd, "output", "submission.zip")
  if zip_path:
    spec["zip"] = zip_path
    spec["out_dir"] = os.path.dirname(zip_path)
    spec["required"] = _required_members(body)
    # The task's explicit absolute zip path is authoritative: a relative
    # "output/submission.zip" mention is an instruction to the model inside
    # its project folder, not a second deliverable.
    spec["files"] = [
        p for p in spec["files"]
        if not p.lower().endswith("/output/submission.zip")
    ]
    spec["named"] = []

  # 5. Directory deliverables ("save the files under output/").
  if not spec["zip"] and not spec["files"] and not spec["named"]:
    if OUTDIR_RE.search(body) and re.search(
        r"output/|output\b", body
    ):
      spec["dirs"].append(os.path.join(wd, "output"))
  # 6. Any explicit file that names a .zip path is the zip target.
  if not spec["zip"]:
    for n in list(spec["named"]):
      if n.lower().endswith(".zip"):
        spec["named"].remove(n)
  return spec


def manifest_text(spec):
  """Returns a short human-readable manifest for prompts and logs."""
  parts = []
  if spec.get("zip"):
    parts.append(f"- archive {spec['zip']} (rebuilt from {spec['out_dir']})")
    if spec.get("required"):
      parts.append("  must contain: " + ", ".join(spec["required"]))
  for p in spec.get("files", []):
    parts.append(f"- file {p}")
  for n in spec.get("named", []):
    parts.append(f"- named file {n} (anywhere under {spec.get('workdir')})")
  for d in spec.get("dirs", []):
    parts.append(f"- at least one new/changed file under {d}/")
  return "\n".join(parts) if parts else "- (no explicit deliverable parsed)"


def named_roots(spec):
  """Returns the directories searched for named deliverables."""
  wd = spec.get("workdir", "/")
  roots = [wd, "/filesystem", "/app/files", "/app/output"]
  out = []
  for r in roots:
    if r and r not in out:
      out.append(r)
  return out


def _swap_prefix(path, src, dst):
  if path == src or path.startswith(src + "/"):
    return dst + path[len(src):]
  return None


def path_candidates(path, spec):
  """Returns equivalent paths for a deliverable across container aliases.

  Task images mount the world either at `/filesystem` with `/app/files`
  symlinked to it, or the reverse, and some declare `/app` as the workdir
  while the files live under `/filesystem`. A deliverable written at one
  spelling must still be found at another.

  Args:
    path: Absolute deliverable path.
    spec: Deliverable spec (uses `workdir`).

  Returns:
    List of candidate absolute paths, the original first.
  """
  wd = spec.get("workdir", "")
  pairs = []
  if wd == "/app" and not path.startswith("/app/files/"):
    pairs += [("/app", "/filesystem"), ("/app", "/app/files")]
  pairs += [("/filesystem", "/app/files"), ("/app/files", "/filesystem")]
  out = [path]
  for src, dst in pairs:
    alt = _swap_prefix(path, src, dst)
    if alt and alt not in out:
      out.append(alt)
  return out


def watch_paths(spec):
  """Returns (files, dirs, named) lists for the baseline snapshot."""
  files = []
  for p in spec.get("files", []):
    for c in path_candidates(p, spec):
      if c not in files:
        files.append(c)
  if spec.get("zip"):
    for c in path_candidates(spec["zip"], spec):
      if c not in files:
        files.append(c)
  dirs = []
  if spec.get("out_dir"):
    for c in path_candidates(spec["out_dir"], spec):
      if c not in dirs:
        dirs.append(c)
  for d in spec.get("dirs", []):
    if d not in dirs:
      dirs.append(d)
  wd = spec.get("workdir", "/")
  # Top-level of the workdir tracks named deliverables placed beside the
  # project folder.
  if wd not in dirs:
    dirs.append(wd)
  return files, dirs, list(spec.get("named", []))


# ---------------------------------------------------------------- in-container
_COMMON = r"""
import base64, json, os, re, shutil, sys, time, zipfile

CFG = json.loads(base64.b64decode("__CFG__").decode("utf-8"))

PRUNE = {".git", "__pycache__", "node_modules", ".venv", "venv", "tools",
         ".cache", "proc", "sys", "dev", "usr", "opt", "var", "run"}
MIN_BYTES = json.loads(r'''__MIN_BYTES__''')

def _walk_named(root, names, limit_depth=8):
    # Finds files under root whose basename matches one of names.
    want = set(n.lower() for n in names)
    found = []
    root = os.path.realpath(root.rstrip("/") or "/")
    if not os.path.isdir(root):
        return found
    base_depth = root.count("/")
    for d, dirs, fs in os.walk(root):
        dirs[:] = [x for x in dirs if x not in PRUNE and not x.startswith(".")]
        if d.count("/") - base_depth >= limit_depth:
            dirs[:] = []
        for f in fs:
            if f.lower() in want:
                p = os.path.join(d, f)
                try:
                    st = os.stat(p)
                    found.append([p, st.st_size, st.st_mtime_ns])
                except OSError:
                    pass
        if len(found) >= 80:
            break
    return found

def _walk_named_roots(roots, names):
    found, seen = [], set()
    for r in roots or ["/"]:
        for item in _walk_named(r, names):
            if item[0] not in seen:
                seen.add(item[0])
                found.append(item)
    return found

def _stat(p):
    try:
        st = os.stat(p)
        return [st.st_size, st.st_mtime_ns]
    except OSError:
        return None
"""

SNAPSHOT_SCRIPT = (
    _COMMON
    + r"""
out = {"files": {}, "dirs": {}, "named": {}}
for p in CFG.get("watch_files", []):
    out["files"][p] = _stat(p)
for d in CFG.get("watch_dirs", []):
    listing = {}
    if os.path.isdir(d):
        for root, dirs, fs in os.walk(d):
            dirs[:] = [x for x in dirs if x not in PRUNE and x != ".git"]
            for f in fs:
                p = os.path.join(root, f)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                listing[os.path.relpath(p, d)] = [st.st_size, st.st_mtime_ns]
                if len(listing) >= 1200:
                    break
            if len(listing) >= 1200:
                break
    out["dirs"][d] = listing
for name in CFG.get("named", []):
    out["named"][name] = _walk_named_roots(CFG.get("named_roots") or [CFG.get("workdir", "/")], [name])
print(json.dumps(out))
"""
)

GATE_SCRIPT = (
    _COMMON
    + r"""
BASE = CFG.get("baseline") or {}
actions, failures, notes = [], [], []

def changed(path):
    # True when path is new or differs from the baseline snapshot.
    now = _stat(path)
    if now is None:
        return False
    watched = BASE.get("files", {})
    if path in watched:
        return watched[path] is None or watched[path] != now
    # Not explicitly watched: fall back to any dir snapshot listing it.
    for d, listing in (BASE.get("dirs") or {}).items():
        if path.startswith(d.rstrip("/") + "/"):
            rel = os.path.relpath(path, d)
            if rel in listing:
                return listing[rel] != now
    return True  # newly created after the run started

def check_format(path):
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    try:
        size = os.path.getsize(path)
    except OSError:
        return "missing"
    if size < MIN_BYTES.get(ext, 1):
        return f"too small ({size} bytes, {ext} needs >= {MIN_BYTES.get(ext, 1)})"
    try:
        if ext in ("docx", "xlsx", "pptx"):
            if not zipfile.is_zipfile(path):
                return "not a valid OOXML container (zip magic missing)"
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
                if "[Content_Types].xml" not in names:
                    return "zip but not a valid OOXML document"
                bad = z.testzip()
                if bad:
                    return f"corrupt OOXML member {bad}"
                if ext == "docx" and "word/document.xml" not in names:
                    return "docx has no word/document.xml"
                if ext == "xlsx" and not any(
                    n.startswith("xl/") for n in names
                ):
                    return "xlsx has no xl/ parts"
        elif ext == "zip":
            if not zipfile.is_zipfile(path):
                return "not a valid zip archive"
            with zipfile.ZipFile(path) as z:
                infos = [i for i in z.infolist() if not i.is_dir()]
                if not infos:
                    return "zip archive has no files"
                bad = z.testzip()
                if bad:
                    return f"corrupt zip member {bad}"
                if sum(i.file_size for i in infos) == 0:
                    return "all zip members are empty"
        elif ext == "pdf":
            with open(path, "rb") as fh:
                if b"%PDF-" not in fh.read(1024):
                    return "missing %PDF- header"
        elif ext == "ifc":
            with open(path, "rb") as fh:
                head = fh.read(4096)
                if b"ISO-10303-21" not in head:
                    return "missing ISO-10303-21 header"
                if len(head) > 300 and b"ENDSEC" not in fh.read():
                    pass
        elif ext == "json":
            with open(path, encoding="utf-8", errors="replace") as fh:
                json.load(fh)
        elif ext == "dxf":
            with open(path, "rb") as fh:
                head = fh.read(65536)
                if b"SECTION" not in head and b"HEADER" not in head:
                    return "no DXF SECTION/HEADER found"
        elif ext == "py":
            with open(path, encoding="utf-8", errors="replace") as fh:
                compile(fh.read(), path, "exec")
        elif ext in ("md", "csv", "txt", "eml"):
            with open(path, encoding="utf-8", errors="replace") as fh:
                if not fh.read().strip():
                    return "empty text file"
    except Exception as exc:
        return f"unreadable: {type(exc).__name__}: {exc}"
    return "ok"

def _zip_members(zpath):
    try:
        with zipfile.ZipFile(zpath) as z:
            return z.namelist()
    except Exception:
        return None

def _make_zip(zpath, out_dir, required):
    # Packages loose files under out_dir into zpath (replacing stale zip).
    if not os.path.isdir(out_dir):
        return False, f"output directory {out_dir} does not exist"
    files = []
    total = 0
    for root, dirs, fs in os.walk(out_dir):
        dirs[:] = [x for x in dirs if x not in ("__pycache__", ".git")]
        for f in fs:
            if f.startswith(".") or f.endswith((".pyc", ".log", ".tmp")):
                continue
            p = os.path.join(root, f)
            if os.path.abspath(p) == os.path.abspath(zpath):
                continue
            if f.endswith(".zip") and root == out_dir:
                continue
            try:
                total += os.path.getsize(p)
            except OSError:
                continue
            files.append(p)
    if not files:
        return False, f"no loose deliverable files under {out_dir}"
    if len(files) > 400 or total > 120_000_000:
        return False, f"too many/large files to auto-zip ({len(files)} files, {total} bytes)"
    files.sort()
    tmp = zpath + ".autopack.tmp"
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for p in files:
                z.write(p, os.path.relpath(p, out_dir).replace(os.sep, "/"))
        os.replace(tmp, zpath)
    except Exception as exc:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False, f"auto-zip failed: {type(exc).__name__}: {exc}"
    return True, f"packaged {len(files)} file(s) into {zpath}"

def _refresh_zip(zpath, out_dir, required):
    # Adds newer loose files and missing required members into an existing zip.
    members = _zip_members(zpath)
    if members is None or not members:
        ok, msg = _make_zip(zpath, out_dir, required)
        if ok:
            actions.append(msg)
        return
    # Index loose files under out_dir by relative path and by basename.
    loose = {}
    by_base = {}
    if os.path.isdir(out_dir):
        for root, dirs, fs in os.walk(out_dir):
            dirs[:] = [x for x in dirs if x not in ("__pycache__", ".git")]
            for f in fs:
                if f.startswith(".") or f.endswith((".pyc", ".log", ".tmp")):
                    continue
                p = os.path.join(root, f)
                if os.path.abspath(p) == os.path.abspath(zpath):
                    continue
                rel = os.path.relpath(p, out_dir).replace(os.sep, "/")
                loose[rel] = p
                by_base.setdefault(f, []).append(p)
    zmt = os.path.getmtime(zpath)
    src = {}       # member name -> disk path to refresh from
    stale = []
    for m in members:
        if m.endswith("/"):
            continue
        cand = None
        if m in loose:
            cand = loose[m]
        elif m.startswith("output/") and m[len("output/"):] in loose:
            cand = loose[m[len("output/"):]]
        elif os.path.basename(m) in by_base and len(by_base[os.path.basename(m)]) == 1:
            cand = by_base[os.path.basename(m)][0]
        if cand:
            src[m] = cand
            try:
                if os.path.getmtime(cand) > zmt + 0.05:
                    stale.append(m)
            except OSError:
                pass
    extra = []
    for r in required:
        if r in members or r in src:
            continue
        cand = loose.get(r)
        if cand is None and r in by_base and len(by_base[r]) == 1:
            cand = by_base[r][0]
        if cand:
            extra.append(r)
            src[r] = cand
    if not stale and not extra:
        return
    tmp = zpath + ".autopack.tmp"
    try:
        with zipfile.ZipFile(zpath) as zin, zipfile.ZipFile(
            tmp, "w", zipfile.ZIP_DEFLATED
        ) as zout:
            seen = set()
            for info in zin.infolist():
                if info.is_dir():
                    continue
                seen.add(info.filename)
                if info.filename in src:
                    zout.write(src[info.filename], info.filename)
                else:
                    zout.writestr(info, zin.read(info.filename))
            for name in extra:
                if name not in seen:
                    zout.write(src[name], name)
        os.replace(tmp, zpath)
        actions.append(
            "refreshed zip with newer/missing loose files: "
            + ", ".join(sorted(set(stale) | set(extra)))
        )
    except Exception as exc:
        try:
            os.remove(tmp)
        except OSError:
            pass
        failures.append(f"could not refresh stale zip: {type(exc).__name__}: {exc}")

# --- zip deliverable -------------------------------------------------------
zpath = CFG.get("zip")
if zpath:
    out_dir = CFG.get("out_dir") or os.path.dirname(zpath)
    zcands = [zpath] + [
        c for c in (CFG.get("zip_candidates") or []) if c != zpath
    ]
    for c in zcands:
        if os.path.exists(c):
            zpath = c
            break
    ocands = [c for c in (CFG.get("out_candidates") or []) if c]
    for c in [os.path.dirname(zpath)] + ocands:
        if os.path.isdir(c):
            out_dir = c
            break
    required = CFG.get("required") or []
    existed = os.path.exists(zpath)
    if not os.path.isdir(out_dir):
        failures.append(f"output directory missing: {out_dir}")
    else:
        has_loose = any(
            not f.startswith(".") and not f.endswith((".pyc", ".log", ".tmp"))
            for r, ds, fs in os.walk(out_dir)
            for f in fs
        )
        if existed:
            _refresh_zip(zpath, out_dir, required)
        elif has_loose:
            ok, msg = _make_zip(zpath, out_dir, required)
            if ok:
                actions.append(msg)
            else:
                failures.append(msg)
    if not os.path.exists(zpath):
        failures.append(
            f"missing archive {zpath}; write the deliverable files under "
            f"{out_dir} or build the zip yourself"
        )
    else:
        base_files = BASE.get("files") or {}
        if (
            existed
            and not actions
            and zpath in base_files
            and base_files[zpath] == _stat(zpath)
        ):
            failures.append(
                f"{zpath} exists but was not created or updated this run"
            )
        why = check_format(zpath)
        if why != "ok":
            failures.append(f"{zpath}: {why}")
        else:
            members = _zip_members(zpath) or []
            bases = set(m.rstrip('/').split('/')[-1] for m in members)
            stems = set(os.path.splitext(b)[0].lower() for b in bases)
            # The brief may accept an alternative suffix for the same file
            # ("the report (`.md`, `.pdf` or `.docx`)"); same stem counts.
            def _present(r):
                if r in members or r in bases:
                    return True
                stem = os.path.splitext(os.path.basename(r))[0].lower()
                ext = os.path.splitext(r)[1].lower()
                return (
                    stem in stems
                    and ext in (".md", ".pdf", ".docx", ".doc", ".txt", ".html")
                )
            missing = [r for r in required if not _present(r)]
            if missing:
                failures.append(
                    "zip is missing required member(s): " + ", ".join(missing)
                )
            # Validate the loose copy of each required member's format, so a
            # text file renamed .xlsx is caught before grading.
            for r in required:
                if r in missing:
                    continue
                cand = os.path.join(out_dir, r)
                if os.path.isfile(cand):
                    why2 = check_format(cand)
                    if why2 != "ok":
                        failures.append(f"required member {r}: {why2}")
                else:
                    hits = [
                        m for m in members
                        if m.rstrip("/").split("/")[-1] == os.path.basename(r)
                    ]
                    if not hits:
                        continue
                    # No loose copy: validate the archive entry's bytes.
                    try:
                        with zipfile.ZipFile(zpath) as z:
                            data = z.read(hits[0])
                        ext = os.path.splitext(r)[1].lower().lstrip(".")
                        if ext in ("docx", "xlsx", "pptx", "zip"):
                            import io
                            if not zipfile.is_zipfile(io.BytesIO(data)):
                                failures.append(
                                    f"required member {r} inside the zip is"
                                    f" not a valid {ext} container"
                                )
                        elif ext == "pdf" and b"%PDF-" not in data[:1024]:
                            failures.append(
                                f"required member {r} inside the zip has no"
                                " %PDF- header"
                            )
                        elif ext in ("csv", "md", "json") and not data.strip():
                            failures.append(
                                f"required member {r} inside the zip is empty"
                            )
                    except Exception as exc:
                        failures.append(
                            f"required member {r} unreadable in zip: {exc}"
                        )
            notes.append(f"zip members: {', '.join(members[:30])}")

# --- explicit file deliverables --------------------------------------------
file_alts = CFG.get("file_candidates") or {}
for p in CFG.get("files", []):
    cands = [p] + [c for c in file_alts.get(p, []) if c != p]
    found = next((c for c in cands if os.path.exists(c)), None)
    if found is None:
        failures.append(f"missing deliverable file {p}")
        continue
    why = check_format(found)
    if why != "ok":
        failures.append(f"{found}: {why}")
        continue
    if not changed(found):
        failures.append(
            f"{found} exists but was not created or updated this run"
        )
    notes.append(f"{found}: {os.path.getsize(found)} bytes ok")

# --- named file deliverables ------------------------------------------------
for name in CFG.get("named", []):
    found = _walk_named_roots(CFG.get("named_roots") or [CFG.get("workdir", "/")], [name])
    if not found:
        failures.append(
            f"missing named deliverable {name} anywhere under "
            f"{CFG.get('workdir')}"
        )
        continue
    base_paths = {x[0]: (x[1], x[2]) for x in (BASE.get("named") or {}).get(name, [])}
    good = []
    for p, size, mt in found:
        why = check_format(p)
        if why != "ok":
            failures.append(f"{p}: {why}")
            continue
        if p in base_paths and base_paths[p] == (size, mt):
            failures.append(f"{p} exists but was not created or updated this run")
            continue
        good.append(p)
    if good:
        notes.append("named deliverable ok: " + ", ".join(good[:4]))

# --- directory deliverables --------------------------------------------------
for d in CFG.get("dirs", []):
    listing = (BASE.get("dirs") or {}).get(d, {})
    new = []
    if os.path.isdir(d):
        for root, dirs, fs in os.walk(d):
            dirs[:] = [x for x in dirs if x not in ("__pycache__", ".git")]
            for f in fs:
                if f.startswith(".") or f.endswith((".pyc", ".log", ".tmp")):
                    continue
                p = os.path.join(root, f)
                rel = os.path.relpath(p, d)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                now = [st.st_size, st.st_mtime_ns]
                if listing.get(rel) != now:
                    new.append(rel)
    if not new:
        failures.append(f"no new or changed deliverable files under {d}/")
    else:
        notes.append(f"{d}/ has {len(new)} new/changed file(s): {', '.join(new[:8])}")

# --- no explicit deliverable parsed -----------------------------------------
if not (zpath or CFG.get("files") or CFG.get("named") or CFG.get("dirs")):
    wd = CFG.get("workdir", "/")
    hits = []
    for cand in (os.path.join(wd, "output"), os.path.join(wd, "submission")):
        listing = (BASE.get("dirs") or {}).get(cand, {})
        if os.path.isdir(cand):
            for root, dirs, fs in os.walk(cand):
                for f in fs:
                    p = os.path.join(root, f)
                    rel = os.path.relpath(p, cand)
                    st = _stat(p)
                    if st and listing.get(rel) != st:
                        hits.append(p)
    if hits:
        notes.append(f"new files in default output dirs: {', '.join(hits[:10])}")
    else:
        failures.append(
            "no deliverable file was created or changed in the workdir this "
            "run (write the answer to the path the task names)"
        )

ok = not failures
print(json.dumps({
    "ok": ok,
    "failures": failures,
    "actions": actions,
    "notes": notes,
}))
"""
)


def _b64cfg(cfg):
  raw = json.dumps(cfg, ensure_ascii=True).encode("utf-8")
  return base64.b64encode(raw).decode("ascii")


def snapshot_command(spec):
  """Returns the bash command that snapshots the watched locations."""
  files, dirs, named = watch_paths(spec)
  cfg = {
      "workdir": spec.get("workdir", "/"),
      "watch_files": files,
      "watch_dirs": dirs,
      "named": named,
      "named_roots": named_roots(spec),
  }
  script = SNAPSHOT_SCRIPT.replace("__CFG__", _b64cfg(cfg)).replace(
      "__MIN_BYTES__", json.dumps(MIN_BYTES)
  )
  return "python3 - <<'DELIVGATE_SNAPSHOT_PY'\n" + script + "\nDELIVGATE_SNAPSHOT_PY"


def gate_command(spec, baseline):
  """Returns the bash command that runs the artifact gate in the container."""
  cfg = dict(spec)
  cfg["baseline"] = baseline or {}
  cfg["file_candidates"] = {
      p: path_candidates(p, spec) for p in spec.get("files", [])
  }
  if spec.get("zip"):
    cfg["zip_candidates"] = path_candidates(spec["zip"], spec)
  if spec.get("out_dir"):
    cfg["out_candidates"] = path_candidates(spec["out_dir"], spec)
  script = GATE_SCRIPT.replace("__CFG__", _b64cfg(cfg)).replace(
      "__MIN_BYTES__", json.dumps(MIN_BYTES)
  )
  return "python3 - <<'DELIVGATE_PY'\n" + script + "\nDELIVGATE_PY"


def parse_output(text):
  """Parses the last JSON object printed by a snapshot/gate command."""
  text = (text or "").strip()
  for line in reversed(text.splitlines()):
    line = line.strip()
    if line.startswith("{") and line.endswith("}"):
      try:
        return json.loads(line)
      except ValueError:
        continue
  try:
    return json.loads(text[text.index("{") : text.rindex("}") + 1])
  except (ValueError, json.JSONDecodeError):
    return None


def format_report(result):
  """Formats a gate result as the message the model receives."""
  if not result:
    return "deliverable gate: could not run (no JSON result)"
  lines = []
  if result.get("ok"):
    lines.append("Deliverable gate: PASS.")
  else:
    lines.append("Deliverable gate: NOT READY — the run is not finished.")
  for f in result.get("failures", []):
    lines.append(f"  FAIL: {f}")
  for a in result.get("actions", []):
    lines.append(f"  auto-fixed: {a}")
  for n in result.get("notes", []):
    lines.append(f"  ok: {n}")
  return "\n".join(lines)
