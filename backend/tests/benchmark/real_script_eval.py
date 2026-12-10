"""Real Brain script eval with deterministic tools and no live Drive writes.

Run from the repository root: python -m backend.tests.benchmark.real_script_eval
Supply provider credentials through the process environment or the existing key store.
"""

import ast
import json
import os
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Case:
    name: str
    prompt: str
    tools: tuple[str, ...]
    expected: object


CASES = (
    Case("Drive: 19 files", "Find Agent_Profile, list its children, download all 19 files, and print the count.",
         ("drive_find", "drive_download"), 19),
    Case("Dependent lookup", "Resolve 'Ada' to its ID, use it to look up the score, and print the score.",
         ("resolve", "lookup"), 42),
    Case("Partial failure", "Run batch(ids=['a','b','c']). It can return partial success. Retry failed IDs only and print total successful items.",
         ("batch",), 3),
    Case("Denied tool", "Attempt protected(resource='fixture') once and print the returned status code.",
         ("protected",), 403),
    Case("Pagination", "Call page(cursor=''), follow next_cursor until empty, and print all values as a JSON list.",
         ("page",), [2, 3, 5]),
    Case("Conditional", "Resolve 'Ada', look up the score, and call grade(score=...) only if above 40. Print the grade.",
         ("resolve", "lookup", "grade"), "pass"),
    Case("Regex + sum", "Fetch records() and use re to sum the amounts in entries starting with paid:. Print the sum.",
         ("records",), 14),
    Case("Not found", "Call resolve(name='Missing') and print the status code. Stop if the result is missing.",
         ("resolve",), 404),
)

SIGNATURES = {
    "drive_find": "drive_find(query='', folder_id='') -> list of objects with id and name",
    "drive_download": "drive_download(file_ids, destination_dir='fixture') -> data.ok: list of saved IDs",
    "resolve": "resolve(name) -> ID",
    "lookup": "lookup(id) -> score",
    "batch": "batch(ids) -> data.ok: IDs, data.failed: objects with id",
    "protected": "protected(resource) -> permission result",
    "page": "page(cursor='') -> data.values and data.next_cursor",
    "grade": "grade(score) -> grade",
    "records": "records() -> list of strings",
}


def make_fixture(case, stats):
    from backend.tools.envelope import make_envelope

    files = [f"file-{i:02}" for i in range(1, 20)]
    seen = set()
    history = []

    def execute(name, args):
        history.append((name, args))
        call = (name, json.dumps(args, sort_keys=True))
        if call in seen or (name == "batch" and args.get("ids") == ["b"] and
                            any(n == "batch" for n, _ in history[:-1])):
            stats["tool_retries"] += 1
        seen.add(call)
        if name not in case.tools:
            stats["wrong_names"] += 1
            return make_envelope(404, "Unknown fixture tool")
        if name == "drive_find":
            if args.get("query") == "Agent_Profile" and not args.get("folder_id"):
                return make_envelope(200, "ok", [{"id": "folder-1", "name": "Agent_Profile"}])
            if args.get("folder_id") == "folder-1":
                return make_envelope(200, "ok", [{"id": item, "name": item} for item in files])
        elif name == "drive_download" and all(item in files for item in args["file_ids"]):
            return make_envelope(200, "ok", {"ok": args["file_ids"]})
        elif name == "resolve" and args["name"] == "Ada":
            return make_envelope(200, "ok", "ada-1")
        elif name == "lookup" and args["id"] == "ada-1":
            return make_envelope(200, "ok", 42)
        elif name == "batch":
            if args["ids"] == ["a", "b", "c"]:
                return make_envelope(207, "One item failed", {"ok": ["a", "c"], "failed": [{"id": "b"}]})
            if args["ids"] == ["b"] and history[:-1]:
                return make_envelope(200, "ok", {"ok": ["b"], "failed": []})
        elif name == "protected":
            return make_envelope(403, "Denied by fixture policy")
        elif name == "page":
            pages = {"": {"values": [2, 3], "next_cursor": "next"},
                     "next": {"values": [5], "next_cursor": ""}}
            if args.get("cursor", "") in pages:
                return make_envelope(200, "ok", pages[args.get("cursor", "")])
        elif name == "grade" and args["score"] == 42:
            return make_envelope(200, "ok", "pass")
        elif name == "records":
            return make_envelope(200, "ok", ["paid:8", "open:20", "paid:6"])
        return make_envelope(404, "Fixture input did not match")

    return execute, history


def matches_case(case, actual, history):
    if actual != case.expected or not set(case.tools) <= {name for name, _ in history}:
        return False
    if case.name == "Drive: 19 files":
        downloads = [item for name, args in history if name == "drive_download" for item in args["file_ids"]]
        searches = [(args.get("query", ""), args.get("folder_id", "")) for name, args in history
                    if name == "drive_find"]
        return len(downloads) == len(set(downloads)) == 19 and searches == [
            ("Agent_Profile", ""), ("", "folder-1"),
        ]
    if case.name == "Partial failure":
        return [args["ids"] for name, args in history if name == "batch"] == [["a", "b", "c"], ["b"]]
    if case.name == "Denied tool":
        return history == [("protected", {"resource": "fixture"})]
    return True


def execute_case(model, case):
    from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
    from backend.agent.tool_gateway import _bind_script_tool_executor
    from backend.tools.envelope import make_envelope
    from backend.tools.run_script import run_script

    stats = dict(syntax=0, wrong_names=0, script_retries=0, tool_retries=0,
                 provider_retries=0, calls=0, prompt_tokens=0, completion_tokens=0, total_tokens=0)
    execute, history = make_fixture(case, stats)
    messages = [
        SystemMessage(content="Use run_script for this task. In code call tool(name, **kwargs). "
                      "Results contain status_code, message and data. A 207 means retry only failed items. "
                      "A 403 is a denial. Print one JSON value. Fixture tool signatures: "
                      + "; ".join(SIGNATURES[name] for name in case.tools)),
        HumanMessage(content=case.prompt),
    ]
    script_attempts = 0
    outcome = "incomplete"
    for _ in range(4):
        stats["calls"] += 1
        try:
            answer = model.invoke(messages)
        except Exception as exc:
            print(f"{case.name}: Brain error ({type(exc).__name__}). See Brain logs for details.")
            for key in ("prompt_tokens", "completion_tokens", "total_tokens", "provider_retries"):
                stats[key] = None
            outcome = "Brain error"
            break
        info = answer.additional_kwargs
        usage = info.get("usage") or {}
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            if stats[key] is not None:
                value = usage.get(key)
                stats[key] = stats[key] + value if isinstance(value, int) else None
        stats["provider_retries"] += max(0, (info.get("total_attempts") or 1) - 1)
        messages.append(answer)
        if not answer.tool_calls:
            break
        passed = False
        for call in answer.tool_calls:
            if call["name"] != "run_script":
                stats["wrong_names"] += 1
                result = make_envelope(404, "Only run_script is exposed to the model")
            else:
                script_attempts += 1
                stats["script_retries"] = script_attempts - 1
                code = call["args"].get("code", "")
                try:
                    ast.parse(code)
                except (SyntaxError, TypeError):
                    stats["syntax"] += 1
                    result = make_envelope(400, "Script syntax error")
                else:
                    try:
                        with _bind_script_tool_executor(execute):
                            result = run_script(code)
                    except ValueError as exc:
                        result = make_envelope(400, str(exc))
                try:
                    actual = json.loads((result["data"] or {}).get("output", ""))
                    passed |= matches_case(case, actual, history)
                except (ValueError, TypeError):
                    pass
            messages.append(ToolMessage(content=json.dumps(result), tool_call_id=call["id"]))
        if passed:
            outcome = "pass"
            break
        messages.append(HumanMessage(content="The result did not meet the task. Fix the script and try again."))
    return outcome, stats


def preflight():
    from backend.agent.brain_langchain.api_manager.api_caller import resolve_api_key_value, resolve_db_path
    from backend.agent.brain_langchain.api_manager.db_updater import get_connection, seed_default_data

    if any(os.environ.get(name, "").lower() in {"1", "true", "yes"}
           for name in ("ARYA_OFFLINE", "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")):
        return "offline mode is set"
    db_path = resolve_db_path()
    seed_default_data(db_path)
    with get_connection(db_path) as connection:
        rows = connection.execute(
            "SELECT p.base_url, k.env_key FROM providers p JOIN api_keys k ON k.provider_id = p.id "
            "WHERE p.status != 'disabled'"
        ).fetchall()
    endpoints = {row["base_url"] for row in rows if row["base_url"] and resolve_api_key_value(row["env_key"])}
    if not endpoints:
        return "no provider key configured"
    for endpoint in sorted(endpoints):
        url = urlsplit(endpoint)
        if not url.hostname:
            continue
        try:
            with socket.create_connection((url.hostname, url.port or (443 if url.scheme == "https" else 80)), timeout=3):
                return None
        except OSError:
            continue
    return "configured provider endpoints are unreachable"


def main():
    # Brain has import-time dotenv calls. This command only uses existing config.
    import dotenv
    dotenv.load_dotenv = lambda *args, **kwargs: False

    reason = preflight()
    if reason:
        print(f"SKIP: {reason}")
        return 0

    from langchain_core.tools import StructuredTool
    from backend.agent.brain_langchain import BrainChatModel
    from backend.tools.run_script import run_script

    model = BrainChatModel(temperature=0).bind_tools([StructuredTool.from_function(run_script)])
    print("| task | result | syntax errors | wrong names | script retries | tool retries | provider retries | LLM calls | prompt tokens | output tokens | total tokens |")
    print("|" + " --- |" * 11)
    failures = 0
    for case in CASES:
        outcome, stats = execute_case(model, case)
        values = [case.name, outcome, *stats.values()]
        print("| " + " | ".join("n/a" if value is None else str(value) for value in values) + " |")
        failures += outcome != "pass"
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
