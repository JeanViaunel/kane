"""Runs a parser over the Kreyòl sample set and prints accuracy and failures.

    PARSER_MODE=rules  python scripts/eval_parser.py            # no API key needed
    PARSER_MODE=claude ANTHROPIC_API_KEY=... python scripts/eval_parser.py   # real Claude (costs ~1 US cent)
    PARSER_MODE=deepseek DEEPSEEK_API_KEY=... python scripts/eval_parser.py

The pilot gate (§23.1): the Claude parser should get at least 90% fully right on this set,
after a Kreyòl speaker has reviewed the set itself.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kane.evaluation import Report, load_samples  # noqa: E402
from kane.parser import ClaudeParser, DeepSeekParser, ParseContext  # noqa: E402
from kane.rules_parser import RulesParser  # noqa: E402
from kane.seed import seed_lexicon  # noqa: E402


async def main() -> None:
    mode = os.environ.get("PARSER_MODE", "rules")
    known = seed_lexicon()
    rep = Report()
    cost = 0.0
    parser = {"claude": ClaudeParser, "deepseek": DeepSeekParser}.get(mode, lambda: None)()
    used: dict[str, int] = {}
    slowest = 0
    for s in load_samples():
        if parser:
            out = await parser.parse(s["text"], ParseContext(known=known))
            cost += sum(r.cost_usd or 0 for r in out.runs)
            slowest = max(slowest, sum(r.latency_ms or 0 for r in out.runs))
            for r in out.runs:
                used[r.parser + (" (error)" if r.error else "")] = used.get(r.parser + (" (error)" if r.error else ""), 0) + 1
            rep.add(s, out.result)
        else:
            rep.add(s, RulesParser(known).parse(s["text"]))
    print(f"parser: {mode}")
    print(rep.text())
    if parser:
        print(f"API cost for this run: US${cost:.4f}. Calls: {used}. Slowest message: {slowest / 1000:.1f} s")


if __name__ == "__main__":
    asyncio.run(main())
