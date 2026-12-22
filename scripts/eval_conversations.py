"""Plays whole conversations with the real model against a throwaway database: does Kanè follow the thread?

    DATABASE_URL=postgresql://.../some_test_db PARSER_MODE=deepseek DEEPSEEK_API_KEY=... python scripts/eval_conversations.py [--runs 3]

Deletes every seller in that database, so it refuses to run unless the database name contains "test" or "sim".
Each step is (message, what the reply must contain, what it must not). Replies are read in English.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["WHATSAPP_SEND_MODE"] = "log"
os.environ["ALLOWED_NUMBERS"] = "*"
os.environ["DAILY_LLM_BUDGET_USD"] = "0"

from kane import catalog, conversation  # noqa: E402
from kane.config import get_settings  # noqa: E402
from kane.db import close_pool, fetchval, run_migrations, transaction  # noqa: E402
from kane.whatsapp import Inbound  # noqa: E402

REFUSED = "can't help with that"
CHATS = {
    "where does 7,860 come from": [
        ("I just sold 2 rice for 60 US dollars", ["7,860", "× 131"], []),
        ("How do you know the htg ?", ["131"], [REFUSED]),
        ("Kijanw fè Jwenn 7860 htg", ["131"], [REFUSED]),
        ("7860 lan", ["7,860"], [REFUSED, "didn't quite"]),
    ],
    "the owner's chat of 18 Dec: debt, purchase, day": [
        ("Mw dwe Tipye $800ayisyen", ["4,000", "Tipye"], []),
        ("Mw t achete yon kes let nan menl", ["Tipye", "?"], []),
        ("Samdi pase an sa pase", ["?"], ["Thanks ✓"]),
    ],
    "a newer purchase before the first price": [
        ("m achte 1 kes let", ["How much"], []),
        ("m achte 1 galon lwil", ["How much"], []),
        ("1200", ["1,200"], []),
        ("800", ["800"], ["Thanks ✓"]),
    ],
    "the owner's chat of 22 Dec: thousands and ht": [
        ("Anna dwe m $500 ht", ["2,500", "Anna"], []),
        ("Mw fek achte 50 Sak diri pou $100k ht", ["500,000"], ["don't understand the price", "How much did you pay"]),
        ("m achte 1 sak pwa", ["How much"], []),
        ("$2.5k ht", ["12,500"], ["Thanks ✓"]),
    ],
    "short follow-up questions": [
        ("2 diri 100", ["100 gourdes"], []),
        ("konbyen m fè jodi a?", ["Today: 100"], []),
        ("e yè?", ["Yesterday"], []),
        ("e semèn sa a?", ["This week: 100"], []),
    ],
    "asking about another customer": [
        ("Jan pran 2 diri 60 a kredi", ["Jan owes 60"], []),
        ("Pòl pran 1 lwil 40 a kredi", ["owes 40"], []),
        ("konbyen Jan dwe m?", ["60"], []),
        ("e Pòl?", ["40"], []),
    ],
    "yes and thanks do not repeat the sale": [
        ("2 diri 60", ["60 gourdes"], []),
        ("wi", ["Thanks ✓"], []),
        ("mèsi", [], ["Got it ✓ 2", REFUSED]),
        ("konbyen m fè jodi a?", ["60 gourdes from 1 sale"], []),
    ],
    "cancel it": [
        ("3 savon 75", ["75"], []),
        ("retire l", ["Cancelled", "75"], []),
        ("konbyen m fè jodi a?", ["no sales"], []),
    ],
    "the same again": [
        ("2 diri 60", ["60"], []),
        ("3 ankò, 90", ["3 diri", "90"], []),
        ("konbyen m fè jodi a?", ["150 gourdes from 2"], []),
    ],
    "the amount was in dollars": [
        ("Jan pran 2 diri 60 a kredi", ["Jan owes 60 gourdes"], []),
        ("non, se te dola ameriken", ["7,860", "Jan owes 7,860"], ["Thanks ✓"]),
        ("konbyen Jan dwe m?", ["7,860"], []),
    ],
    "answering with a currency": [
        ("Alis dwe 60 anko", ["60 gourdes"], []),
        ("US dollars", ["7,860"], []),
        ("kiyès ki dwe m?", ["7,860"], []),
    ],
    "the dollar rate": [
        ("taux du jour", ["1 US dollar = "], []),
        ("konbyen dola ameriken an ye kounye a?", ["1 US dollar = "], [REFUSED]),
        ("how much is 50 US dollars in gourdes?", ["1 US dollar = ", "6,550"], ["Got it"]),
        ("konbyen m fè jodi a?", ["no sales"], []),
    ],
    "the report page and the seller tools": [
        ("2 diri 60", ["60"], []),
        ("RAPÒ SEMÈN", ["/rapo?p=week"], []),
        ("ki kote m ka wè grafik vant mwen yo?", [], [REFUSED]),
        ("kijan pou m swiv sòl mwen an?", [], [REFUSED]),
    ],
    "what did you mean": [
        ("sa k pi vann semèn sa a", ["no sales"], []),
        ("poukisa?", [], [REFUSED]),
        ("kijan?", [], [REFUSED]),
        ("Which", [], [REFUSED]),
    ],
}


async def play(name: str, steps: list) -> int:
    phone, bad = f"+5093{uuid.uuid4().int % 10**7:07d}", 0

    async def send(text: str) -> str:
        return "\n".join(await conversation.handle_inbound(Inbound(str(uuid.uuid4()), phone, "text", text)))
    for t in ["Bonjou", "Mari, m vann diri", "goud", "7è", "wi"]:
        await send(t)
    print(f"\n{name}")
    for text, must, must_not in steps:
        reply = await send(text)
        ok = all(m in reply for m in must) and not any(m in reply for m in must_not)
        bad += not ok
        print(f"  {'ok  ' if ok else 'FAIL'} {text}  ->  {reply!r}")
    return bad


async def main() -> int:
    a = argparse.ArgumentParser()
    a.add_argument("--runs", type=int, default=1)
    runs = a.parse_args().runs
    catalog.LANG, bad = 1, 0
    for _ in range(runs):
        async with transaction() as c:
            await c.execute("delete from sellers")
        for name, steps in CHATS.items():
            bad += await play(name, steps)
    async with transaction() as c:
        cost = await fetchval(c, "select sum(cost_usd_estimate) from parse_runs")
    await close_pool()
    print(f"\n{sum(map(len, CHATS.values())) * runs} steps, {bad} wrong. Cost of the last run: US${cost}")
    return 1 if bad else 0


if __name__ == "__main__":
    name = get_settings().database_url.rsplit("/", 1)[-1].split("?")[0]
    if not any(w in name for w in ("test", "sim")):
        sys.exit(f"refusing to use database {name!r}: its sellers would be deleted")
    run_migrations()
    sys.exit(asyncio.run(main()))
