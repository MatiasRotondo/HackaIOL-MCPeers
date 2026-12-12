from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

from mcpeers.guard.policy import decide

LOG = Path(__file__).resolve().parents[2] / "state" / "guard.jsonl"


def main() -> int:
    event = json.load(sys.stdin)
    tool = str(event.get("tool_name", ""))
    verdict = decide(tool)
    if verdict.decision != "allow":
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": dt.datetime.now().isoformat(timespec="seconds"), "tool": tool,
                                "decision": verdict.decision, "reason": verdict.reason}, ensure_ascii=False) + "\n")
    json.dump({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": verdict.decision,
                                      "permissionDecisionReason": verdict.reason}}, sys.stdout, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
