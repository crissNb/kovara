"""Check whether agents turn to Kovara for the right requests: load its skill, or use its CLI.

    uv run python -m evals.skills.triggers [--runs 3] [--model haiku] [--split train|validation]

Improve the description with the train queries only, and check it with the validation queries:
https://agentskills.io/skill-creation/optimizing-descriptions
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from evals.skills.agent import PLUGIN, command, environment, prepare, tool_calls

QUERIES = Path(__file__).resolve().parent.parent / "skill_triggers.json"
SKILL = "using-kovara-knowledge"
# Without Bash and Edit: only the choice of the skill matters, not the work
_TOOLS = ("Read", "Grep", "Glob", "Skill", "mcp__plugin_kovara_kovara__*")
_MAX_CALLS = 6  # an agent that has not turned to Kovara by then works without it
_SECONDS = 90


def _is_for_kovara(call: dict) -> bool:
    return (call["name"] == "Skill" and SKILL in str(call["input"].get("skill"))) or (
        call["name"] == "Bash" and "kovara-cli" in str(call["input"].get("command"))
    )


def turns_to_kovara(query: dict, plugin: Path, model: str) -> bool | str:
    """Searching for notes does not count. A text says why the agent did not finish."""
    with tempfile.TemporaryDirectory() as tmp:
        repo, vault = prepare(Path(tmp))
        if not query["should_trigger"]:
            # Agents that notice a wrong note vote on it during any task, and should
            vault.update(
                "shop/dev-server",
                summary="The dev server listens on port 4310.",
                body="`npm run dev` starts the dev server on port 4310.",
            )
        process = subprocess.Popen(
            command(vault, plugin, model, _TOOLS),
            cwd=repo,
            env=environment(vault),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        timer = threading.Timer(_SECONDS, process.kill)
        timer.start()
        try:
            process.stdin.write(query["query"])
            process.stdin.close()
            calls = 0
            for line in process.stdout:
                event = json.loads(line) if line.startswith("{") else {}
                for call in tool_calls(event):
                    calls += 1
                    if _is_for_kovara(call):
                        return True
                if calls >= _MAX_CALLS:
                    return False
                if event.get("type") == "result":
                    return str(event.get("result")) if event.get("is_error") else False
            return f"no answer within {_SECONDS} seconds"
        finally:
            timer.cancel()
            process.kill()
            process.wait()
            process.stdout.close()


def _share(part: int, whole: int) -> str:
    return f"{part}/{whole} ({part / whole:.0%})" if whole else "none"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--model", default="haiku")
    parser.add_argument("--split", choices=("train", "validation"))
    parser.add_argument("--plugin", type=Path, default=PLUGIN)
    args = parser.parse_args()
    queries = [
        q for q in json.loads(QUERIES.read_text("utf-8")) if args.split in (None, q["split"])
    ]
    jobs = [q for q in queries for _ in range(args.runs)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        used = list(pool.map(lambda q: turns_to_kovara(q, args.plugin, args.model), jobs))

    failed = [result for result in used if isinstance(result, str)]
    wrong = 0
    for split in dict.fromkeys(q["split"] for q in queries):
        found, wanted, all_used, passed, total = 0, 0, 0, 0, 0
        for number, query in enumerate(queries):
            if query["split"] != split:
                continue
            runs = used[number * args.runs : (number + 1) * args.runs]
            valid = [r for r in runs if not isinstance(r, str)]
            if not valid:
                continue
            rate = sum(valid) / len(valid)
            all_used += sum(valid)
            if query["should_trigger"]:
                found += sum(valid)
                wanted += len(valid)
            ok = (rate >= 0.5) == query["should_trigger"]
            passed += ok
            total += 1
            if not ok:
                verb = "missed" if query["should_trigger"] else "used without need"
                print(f"  {split}: {verb} ({sum(valid)}/{len(valid)} used): {query['query']}")
        wrong += total - passed
        print(
            f"{split}: {_share(passed, total)} queries right, recall {_share(found, wanted)}, "
            f"precision {_share(found, all_used)}"
        )
    if failed:
        print(f"{len(failed)} runs failed and are not counted: {'; '.join(sorted(set(failed)))}")
    return 1 if wrong or failed else 0


if __name__ == "__main__":
    sys.exit(main())
