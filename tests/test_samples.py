"""The Kreyòl sample set (tests/data/kreyol_samples.jsonl) against the rules parser.

The rules parser is only the fallback; the real gate is scripts/eval_parser.py with PARSER_MODE=claude.
This test stops the fallback from getting worse than it is today.
"""
from kane.evaluation import Report, load_samples
from kane.rules_parser import RulesParser
from kane.seed import seed_lexicon


def test_rules_parser_on_kreyol_samples():
    known = seed_lexicon()
    rep = Report()
    samples = load_samples()
    assert len(samples) >= 60
    for s in samples:
        rep.add(s, RulesParser(known).parse(s["text"]))
    print(rep.text())
    assert rep.type_ok / rep.n >= 0.93, rep.text()
    assert rep.exact / rep.n >= 0.90, rep.text()
