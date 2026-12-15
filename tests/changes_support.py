"""Generated runs for the "since the last brief" tests (#204): two daily runs, their regime rows and snapshots,
written the way a real run stores them. Every name and number here is made up."""
from types import SimpleNamespace

from boersen_agent.store import Store

DAY1, DAY2 = "2026-11-02", "2026-11-03"


def save_run(root, run_date, held=(), ai=None, regime=None, others=()):
    """held: (key, name, action, confidence) of held securities; ai: {key: (action, confidence)} of the run's AI
    calls, or None for a rules-only run; regime: [(key, label, now)]; others: (key, name, action, confidence) of
    securities that are not held (candidates)."""
    store = Store(root / "data" / "agent.db")
    rows = [{"key": k, "name": n, "action": a, "confidence": c, "isin": None, "symbol": None, "in_portfolio": True,
             "live": {}} for k, n, a, c in held]
    rows += [{"key": k, "name": n, "action": a, "confidence": c, "isin": None, "symbol": None,
              "in_portfolio": False, "live": {}} for k, n, a, c in others]
    store.save_suggestions(run_date, "daily", rows)
    if ai is not None:
        data = {"headline": "Synthetische Schlagzeile", "summary": "Synthetische Zusammenfassung.",
                "market_view": {"stance": "risk_on", "confidence": 50, "reasoning": "Test"},
                "risks": [], "questions_for_user": [],
                "position_calls": [{"key": k, "name": k, "action": a, "confidence": c, "rationale": "Test",
                                    "rule_action": a, "rule_agreement": "agrees", "override_reason": ""}
                                   for k, (a, c) in ai.items()]}
        store.save_analysis(run_date, "daily", SimpleNamespace(model="test-model", data=data, usage={}),
                            f"{run_date}T08:00:00+01:00")
    if regime is not None:
        store.save_chart_inputs(run_date, "daily", [{"kind": "regime", "key": "all", "data": [
            {"key": k, "label": label, "now": now, "newsletter": 0, "source": "test", "marker": None,
             "detail": "", "diverges": False} for k, label, now in regime]}])
    store.close()


def save_snapshot(root, date, total, positions):
    """positions: (key, name, isin or None, value_eur or None)."""
    store = Store(root / "data" / "agent.db")
    store.save_snapshot(date, total, {"rows": [{"key": k, "name": n, "isin": i, "cash": False, "value_eur": v}
                                               for k, n, i, v in positions]})
    store.close()


# The full picture: one change of every kind between DAY1 and DAY2.
RUN1 = [("A", "Alpha", "HOLD", 60), ("B", "Beta", "SELL", 70), ("C", "Gamma", "REVIEW", 55),
        ("D", "Delta", "HOLD", 50), ("E", "Epsilon", "HOLD", 40), ("G", "Gone", "SELL", 60)]
RUN2 = [("A", "Alpha", "SELL", 80), ("B", "Beta", "HOLD", 65), ("C", "Gamma", "REDUCE", 55),
        ("D", "Delta", "HOLD", 61), ("E", "Epsilon", "HOLD", 49), ("N", "Neu", "SELL", 60)]
REGIME1 = [("r1", "Gesamtsystem", 1), ("r2", "Sicherheitssystem", 1), ("r3", "Unbekannt", None)]
REGIME2 = [("r1", "Gesamtsystem", -1), ("r2", "Sicherheitssystem", 1), ("r3", "Unbekannt", 1)]
POS1 = [("A", "Alpha", None, 1000.0), ("B", "Beta", None, 500.0), ("C", "Gamma", None, 800.0),
        ("D", "Delta", None, 300.0), ("E", "Epsilon", None, 200.0)]
POS2 = [("A", "Alpha", None, 1100.0), ("B", "Beta", None, 400.0), ("C", "Gamma", None, 1000.0),
        ("D", "Delta", None, 340.0), ("E", "Epsilon", None, 200.0)]


def seed_changes(root, run1=RUN1, run2=RUN2, ai1=None, ai2=None, days=(DAY1, DAY2)):
    day1, day2 = days
    save_run(root, day1, run1, ai=ai1, regime=REGIME1, others=[("K", "Kandidat", "BUY", 60)])
    save_run(root, day2, run2, ai=ai2, regime=REGIME2, others=[("K", "Kandidat", "HOLD", 60)])
    save_snapshot(root, day1, 2800.0, POS1)
    save_snapshot(root, day2, 3040.0, POS2)
