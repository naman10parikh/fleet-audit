"""fleet-audit's MCP server: JSON-RPC 2.0 over stdio, standard library only.

It exposes the scan, the checks, the report and the scrub as tools that only read. The one tool that can write is
fleet_kit, and it writes only when called with write=true; by default it lists what it would write.
Run: fleet-audit-mcp (or python3 -m fleet_audit.mcp_server).
"""

from __future__ import annotations

import json
import sys
import time

from . import __version__, runlog
from .checks import KINDS, checks, tally
from .cli import facts_for
from .kit import kit, load_facts
from .report import report
from .scan import scan_clone, stamp
from .scrub import scrub

PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
HELP = """fleet-audit-mcp: fleet-audit's MCP server (stdio, JSON-RPC 2.0).

usage: fleet-audit-mcp [--help] [--version]

Tools: fleet_scan, fleet_check, fleet_report, fleet_scrub (read only) and fleet_kit (writes only with write=true).
Add it to a client, for example:
  claude mcp add --transport stdio fleet-audit -- uvx --from git+https://github.com/naman10parikh/fleet-audit fleet-audit-mcp
"""
PATH = {"type": "string", "description": "A local clone (a folder path)."}
READING = {"head": {"type": "boolean", "description": "Read the local HEAD instead of the remote default branch."},
           "offline": {"type": "boolean", "description": "Skip GitHub's facts (no gh call)."}}

TOOLS = [
    {"name": "fleet_scan",
     "description": "Measure one repository's agent-native surfaces (AGENTS.md, CLAUDE.md, llms.txt, skills, "
                    "sub-agents, hooks, MCP server, CLI, plugin, extension, agent card, dsip.json), identity and "
                    "hygiene files, README shape and GitHub facts. Reads only.",
     "inputSchema": {"type": "object", "properties": {"path": PATH, **READING}, "required": ["path"]}},
    {"name": "fleet_check",
     "description": "Run the standard's checks on one repository: each passes, is missing (with the fix), or is "
                    "unknown. Reads only.",
     "inputSchema": {"type": "object", "properties": {
         "path": PATH, "facts": {"type": "string", "description": "Path to the repository's facts file (JSON)."},
         "kind": {"type": "string", "enum": list(KINDS)},
         "patterns": {"type": "string", "description": "A patterns file: also run a tree scrub."}, **READING},
         "required": ["path"]}},
    {"name": "fleet_report",
     "description": "A Markdown readiness report over several repositories. Reads only.",
     "inputSchema": {"type": "object", "properties": {
         "paths": {"type": "array", "items": {"type": "string"}},
         "facts_dir": {"type": "string", "description": "A folder of facts files named <repository>.json."},
         "kind": {"type": "string", "enum": list(KINDS)}, **READING}, "required": ["paths"]}},
    {"name": "fleet_scrub",
     "description": "Scrub a repository with your patterns file: tree, history, commit messages and secrets. "
                    "Results name patterns by number and never repeat the matched text. Reads only.",
     "inputSchema": {"type": "object", "properties": {
         "path": PATH, "patterns": {"type": "string", "description": "Your patterns file."},
         "head": {"type": "boolean"}, "tree_only": {"type": "boolean"}, "skip_leaks": {"type": "boolean"}},
         "required": ["path", "patterns"]}},
    {"name": "fleet_kit",
     "description": "List the standard files and README blocks a repository is missing, from its facts file. "
                    "Writes them only when write is true; it never deletes and never commits.",
     "inputSchema": {"type": "object", "properties": {
         "path": PATH, "facts": {"type": "string", "description": "Path to the facts file (JSON)."},
         "owner": {"type": "string"}, "author": {"type": "string"},
         "write": {"type": "boolean", "description": "Write the files (default false: a dry run)."}},
         "required": ["path"]}},
]


TYPES = {"string": str, "boolean": bool, "array": list}


def misuse(name: str, a: object) -> str:
    """What is wrong with the arguments by the tool's own schema, or "". A type is never guessed: the text "false"
    counts as true in Python, and would make the kit write."""
    if not isinstance(a, dict):
        return "arguments must be an object"
    schema = next((t["inputSchema"] for t in TOOLS if t["name"] == name), {"properties": {}, "required": []})
    for key, spec in schema["properties"].items():
        if a.get(key) is None and key in schema["required"]:
            return f"{key} is required"
        if a.get(key) is not None and not isinstance(a[key], TYPES[spec["type"]]):
            return f"{key} must be of type {spec['type']}"
    return ""


def call(name: str, a: dict) -> tuple[str, bool]:
    if wrong := misuse(name, a):
        return wrong, True
    if name == "fleet_scan":
        row = scan_clone(a["path"], bool(a.get("head")), bool(a.get("offline")))
        return json.dumps(row, indent=1, ensure_ascii=False), "error" in row
    if name == "fleet_check":
        row = scan_clone(a["path"], bool(a.get("head")), bool(a.get("offline")))
        if "error" in row:
            return row["error"], True
        scrubbed = scrub(a["path"], a["patterns"], head=bool(a.get("head")), tree_only=True) if a.get("patterns") else None
        results = checks(row, load_facts(a.get("facts")), scrubbed, a.get("kind"))
        return json.dumps({"name": row["name"], "tally": tally(results), "checks": [c.as_dict() for c in results]},
                          indent=1, ensure_ascii=False), False
    if name == "fleet_report":
        rows = []
        for p in a.get("paths") or []:
            row = scan_clone(p, bool(a.get("head")), bool(a.get("offline")))
            if "error" not in row:
                rows.append((row, checks(row, facts_for(row["name"], a.get("facts_dir")), None, a.get("kind"))))
        return report(rows, stamp(), __version__), False
    if name == "fleet_scrub":
        r = scrub(a["path"], a["patterns"], bool(a.get("head")), bool(a.get("tree_only")), bool(a.get("skip_leaks")))
        return json.dumps(r, indent=1), "error" in r
    if name == "fleet_kit":
        facts = load_facts(a.get("facts"))
        actions = kit(a["path"], facts, a.get("owner") or facts.get("owner", ""), a.get("author") or facts.get("author", ""),
                      dry_run=not a.get("write"))
        verb = "wrote" if a.get("write") else "would write"
        return "\n".join(f"{verb} {rel} ({why})" for rel, why in actions) or "nothing to write", False
    return f"unknown tool {name!r}", True


def send(msg: dict | list) -> None:
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def refuse(rid: str | int | None, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def handle(req: object) -> dict | None:
    if (not isinstance(req, dict) or not isinstance(req.get("method"), str)
            or "id" in req and type(req["id"]) not in (str, int)):  # MCP: an id is text or a whole number, never null
        return refuse(None, -32600, "invalid request")
    if "id" not in req:  # a notification: no reply
        return None
    method, rid, params = req["method"], req["id"], req.get("params") or {}
    if not isinstance(params, dict):
        return refuse(rid, -32602, "params must be an object")
    if method == "initialize":
        asked = params.get("protocolVersion")
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[1], "capabilities": {"tools": {}},
            "serverInfo": {"name": "fleet-audit", "version": __version__}}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name, started = params.get("name"), time.monotonic()
        if not isinstance(name, str):
            return refuse(rid, -32602, "a tool call needs the tool's name")
        try:
            text, is_error = call(name, params.get("arguments") or {})
        except Exception as exc:  # report to the client; never kill the server
            text, is_error = f"error: {exc}", True
        runlog.append(f"mcp:{name}", started, "fail" if is_error else "ok")
        return {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": text}],
                                                         "isError": is_error}}
    return refuse(rid, -32601, f"method not found: {method}")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if {"-h", "--help"} & set(argv):
        print(HELP)
        return 0
    if "--version" in argv:
        print(f"fleet-audit-mcp {__version__}")
        return 0
    batches = False  # only the protocol of 2025-03-26 lets a client send several requests in one array
    for raw in sys.stdin.buffer:  # bytes, so that a line that is not UTF-8 is a parse error and not the end
        if not raw.strip():
            continue
        try:
            req = json.loads(raw)
        except (ValueError, RecursionError):
            send(refuse(None, -32700, "parse error"))
            continue
        if batches and isinstance(req, list) and req:
            reply = [r for r in map(handle, req) if r is not None] or None
        else:
            reply = handle(req)
        if reply is not None:
            send(reply)
        if isinstance(reply, dict) and "protocolVersion" in reply.get("result", {}):
            batches = reply["result"]["protocolVersion"] == "2025-03-26"
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
