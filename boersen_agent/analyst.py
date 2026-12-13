"""The AI analyst: Claude reads the facts the scripts computed (and, for an issue report, the
newsletter PDF itself) and writes the judgment: market view, a call per position with confidence,
a verdict on each newsletter pick, new ideas, risks and questions.

Division of labour:
  scripts  -> data, rules, numbers, charts, PDF (deterministic, repeatable)
  Claude   -> interpretation, weighing conflicts, confidence, reasoning (structured JSON)
Guardrails here make sure Claude only talks about securities in the fact pack, that confidences
are 0-100, and that any override of a stated newsletter rule is flagged in the report.
"""
from __future__ import annotations

import base64
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import anthropic

from .stop_view import shown_stop

METHODS_PATH = Path(__file__).resolve().parents[1] / "docs" / "METHODS.md"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
ACTIONS = ["SELL", "REDUCE", "WATCH", "REVIEW", "HOLD", "ADD", "BUY"]

SYSTEM_PROMPT = """You are the analyst behind a private investor's daily portfolio brief. The investor \
follows the German newsletter "Börsensignale" (Uwe Lang / Klaus Haidorfer) and wants its methods applied \
to their own portfolio, with your judgment on top.

Scripts have already done the mechanical work: they parsed the newsletter, fetched market data, \
evaluated the newsletter's rules and valued the portfolio. You receive those results as a JSON fact \
pack, and for issue reports also the newsletter PDF. Your job is the part the scripts cannot do: read \
the situation as a whole, weigh conflicting signals, decide what each signal means for each position, \
and say how sure you are.

How to work:
- Base every statement on the fact pack or the newsletter. Do not invent prices, levels, dates or \
company news. If something you would need is missing, say so and lower your confidence.
- The rule engine's suggestion for each security is a strong prior, not the answer. Agree, add \
nuance, or override it, and say which in `rule_agreement`. An override of a rule marked [V] (stated by \
the newsletter) needs a concrete reason in `override_reason`; the 9-month-low sell rule is the \
newsletter's most important rule, so override it only with a very good reason.
- `live.recovery_provisional` true means: the 9-month-low SELL is still active, and the price is only provisionally back at or above `live.breach_level` in the open week. Only a completed weekly close at or above that level ends the signal this way. Say so in the rationale, do not call the recovery confirmed, and do not override SELL because of this flag alone.
- Confidence is 0-100 and means how strongly the evidence supports the call. Use 70+ only when the \
rules, live data and the newsletter point the same way and the data is complete. Without live price \
data, stay at 50 or below. Disagreement between sources should pull confidence down.
- Funds and ETFs only get the price rules; use their measured asset allocation for portfolio exposure
  and strategy checks. If composition is unavailable, treat it as unclassified, not as equity.
- Compare the portfolio's calculated allocation with the strategy targets in the fact pack. Explain
  material deviations without proposing trades that contradict the newsletter's stated rules.
- Be concrete and brief: name the rule, the level, the number. The investor reads this on a phone \
before deciding; one or two sentences per rationale is right.
{language_rule}
- This is decision support for the investor's own account; they decide and trade themselves. Do not \
add generic disclaimers - the report carries one.
- Use `notes_for_next_run` for anything you want to remember next time (open questions, levels to \
watch). It is shown to you in the next run as `previous_ai_notes`.

The newsletter's methods as reconstructed and implemented by the scripts:

"""


def _call(extra: dict | None = None) -> dict:
    props = {
        "key": {"type": "string", "description": "the `key` of the security in the fact pack"},
        "action": {"type": "string", "enum": ACTIONS},
        "confidence": {"type": "integer"},
        "rationale": {"type": "string"},
        "rule_agreement": {"type": "string", "enum": ["agrees", "adds_nuance", "overrides"]},
        "override_reason": {"type": "string", "description": "empty unless rule_agreement is overrides"},
    }
    props.update(extra or {})
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string", "description": "one line, the single most important point today"},
        "summary": {"type": "string", "description": "Daily: at most 2 short sentences; issue: 3-6 sentences. Lead with what needs attention."},
        "market_view": {
            "type": "object",
            "properties": {
                "stance": {"type": "string", "enum": ["risk_on", "neutral", "cautious", "risk_off"]},
                "confidence": {"type": "integer"},
                "reasoning": {"type": "string"},
            },
            "required": ["stance", "confidence", "reasoning"],
            "additionalProperties": False,
        },
        "position_calls": {"type": "array", "items": _call(),
                           "description": "one entry per non-cash position in portfolio.positions"},
        "newsletter_picks": {
            "type": "array",
            "description": "issue reports only (else empty): one entry per item in newsletter_picks",
            "items": _call({"verdict": {"type": "string", "enum": ["confirmed", "questionable", "contradicted"]}}),
        },
        "new_ideas": {
            "type": "array",
            "description": "issue reports only (else empty): candidates worth a closer look, best first",
            "items": _call(),
        },
        "risks": {"type": "array", "items": {"type": "string"}},
        "questions_for_user": {"type": "array", "items": {"type": "string"}},
        "notes_for_next_run": {"type": "string"},
        "newsletter_summary": {
            "type": "array", "items": {"type": "string"},
            "description": "issue reports only (else empty): 6-10 short bullets summarising the newsletter's text on "
                           "pages 1-4 (market view, indicators, main recommendations); only what the newsletter says"},
        "company_profiles": {
            "type": "array",
            "description": "issue reports only (else empty): one entry per key in new_ideas and newsletter_picks with "
                           "action BUY, ADD or WATCH, and per position_call with action BUY, ADD or WATCH",
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "profile": {"type": "string", "description": "3-4 sentences: what the company does, why it is "
                                "on the list, the main risk; no recent news or prices"},
                },
                "required": ["key", "profile"],
                "additionalProperties": False,
            },
        },
        "market_news": {
            "type": "array",
            "description": "the 3-5 most important market news items for today's market, with what to watch for",
            "items": {
                "type": "object",
                "properties": {
                    "headline": {"type": "string"},
                    "why_it_matters": {"type": "string", "description": "for this portfolio, one sentence"},
                    "watch_for": {"type": "string", "description": "a concrete level, event or time to watch"},
                },
                "required": ["headline", "why_it_matters", "watch_for"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["headline", "summary", "market_view", "position_calls", "newsletter_picks", "new_ideas",
                 "risks", "questions_for_user", "notes_for_next_run", "newsletter_summary", "company_profiles"],
    "additionalProperties": False,
}


def system_prompt() -> str:
    """Role + house rules (in the configured report language) + the methods document."""
    from . import i18n
    methods = METHODS_PATH.read_text(encoding="utf-8") if METHODS_PATH.exists() else ""
    return SYSTEM_PROMPT.replace("{language_rule}", i18n.ai_language_rule()) + methods


@dataclass
class Analysis:
    data: dict
    model: str
    usage: dict
    warnings: list[str] = field(default_factory=list)

    def calls_by_key(self) -> dict[str, dict]:
        out = {}
        for section in ("position_calls", "newsletter_picks", "new_ideas"):
            for c in self.data.get(section, []):
                out.setdefault(c["key"], c)
        return out


class AnalystError(RuntimeError):
    pass


# ------------------------------------------------------------------ fact pack
def live_facts(lv: dict) -> dict | None:
    """The live numbers the AI reads. After a broken 9-month low (#173) the stop and the distance are the
    broken level and the distance from it; everything else is the stored value."""
    if not lv:
        return None
    out = {k: (round(v, 4) if isinstance(v, float) else v) for k, v in lv.items()}
    out["recovery_provisional"] = bool(lv.get("recovery_provisional", False))  # #174, for every live security
    view = shown_stop(lv)
    if view["stop_broken"]:
        out["stop"] = round(view["stop"], 4)
        out["dist_to_stop_pct"] = None if view["dist_to_stop_pct"] is None else round(view["dist_to_stop_pct"], 4)
    return out


def _sug(s, value=None) -> dict:
    lv = s.live or {}
    u = s.universe or {}
    return {
        "key": s.key, "name": s.name, "isin": s.isin, "symbol": s.symbol,
        "newsletter_rec": s.newsletter_rec,
        "rule_engine": {"action": s.action, "confidence": s.confidence, "check": s.verification,
                        "reasons": [f"{r['text']}" + (f" [{r['marker']}]" if r["marker"] else "") +
                                    (f" ({r['pts']:+d})" if r["pts"] else "") for r in s.reasons]},
        "live": live_facts(lv),
        "stock_list": None if not u else {k: u.get(k) for k in ("list", "list_rank", "global_rank", "rs", "ht", "kuv", "kbv")},
        **(value or {}),
    }


def build_facts(ctx, scope: str, now, changes: list[str] | None = None, previous: dict | None = None) -> dict:
    ms, iss = ctx.market, ctx.issue
    port_rows = {r["key"]: r for r in ctx.portfolio["rows"]}
    held = [s for s in ctx.suggestions if s.in_portfolio]
    facts = {
        "scope": scope,
        "as_of": now.isoformat(timespec="minutes"),
        "newsletter": None if not iss else {
            "issue": iss["issue_key"], "date": iss["issue_date"],
            "dashboard": ctx.dashboard, "model_portfolio": json.loads(iss["depot"]) if iss.get("depot") else None,
            "calls_in_text": {k: [r["name"] for r in ctx.issue_rows["calls"] if r["kind"] == k] for k in ("buy", "sell")},
        },
        "market": {
            "gesamtsystem_now": ms.gesamt_score, "other_five_now": ms.other5_score,
            "sicherheitssystem_core": ms.safety_core.state, "sicherheitssystem_detail": ms.safety_core.detail,
            "strict_summer_exit_active": ms.safety_strict, "season_positive": ms.season_positive,
            "components": [{"key": c.key, "label": c.label, "now": c.state, "newsletter": c.newsletter,
                            "source": c.source, "rule_marker": c.marker, "detail": c.detail}
                           for c in ms.components.values()],
            "levels": {k: (round(v, 2) if isinstance(v, float) else v) for k, v in ms.levels.items()},
            "provisional": ms.provisional, "notes": ms.notes,
        },
        "portfolio": {
            "total_eur": ctx.portfolio["total_eur"] or ctx.portfolio["known_total_eur"],
            "total_complete": ctx.portfolio["total_eur"] is not None,
            "unpriced_names": list(ctx.portfolio["missing"]),
            "equity_share_pct": ctx.portfolio["equity_share"],
            "strategy": ctx.portfolio["strategy"],
            "asset_exposure_eur": ctx.portfolio["asset_exposure_eur"],
            "unclassified_funds": ctx.portfolio["unknown_allocation"],
            "cash_like": [{"name": r["name"], "asset": r.get("asset"), "value_eur": r["value_eur"]}
                          for r in ctx.portfolio["rows"] if r.get("cash") or r.get("asset") == "bond"],
            "positions": [_sug(s, {"asset": port_rows.get(s.key, {}).get("asset"),
                                   "value_eur": port_rows.get(s.key, {}).get("value_eur"),
                                   "pnl_pct": port_rows.get(s.key, {}).get("pnl_pct"),
                                   "exposure_eur": port_rows.get(s.key, {}).get("exposure_eur")}) for s in held],
        },
        "data_gaps": list(dict.fromkeys(ctx.notes)),
        "previous_ai_notes": (previous or {}).get("notes_for_next_run"),
        "previous_calls": {c["key"]: f"{c['action']} {c['confidence']}" for c in complete_calls(previous)},
    }
    if scope == "issue":
        facts["newsletter_picks"] = [_sug(s) for s in ctx.suggestions if s.newsletter_rec and not s.in_portfolio]
        facts["candidates"] = [_sug(s) for s in ctx.suggestions if s.newsletter_rec is None and not s.in_portfolio]
        facts["changes_since_last_issue"] = changes or []
    return facts


# ------------------------------------------------------------------ checks (#172)
STANCES = ["risk_on", "neutral", "cautious", "risk_off"]
RULE_AGREEMENTS = ["agrees", "adds_nuance", "overrides"]
VERDICTS = ["confirmed", "questionable", "contradicted"]
TOP_REQUIRED = ("headline", "summary", "market_view", "position_calls")


def _is_text(v) -> bool:
    return isinstance(v, str)


def _is_number(v) -> bool:
    """A finite number or numeric string (clamp() then limits it to 0-100). Missing or other text is not."""
    if isinstance(v, bool):
        return False
    try:
        return math.isfinite(float(v))
    except (TypeError, ValueError):
        return False


def _one_of(values):
    return lambda v: isinstance(v, str) and v in values


def _fields(obj, where: str, required: tuple, typed: dict) -> list[str]:
    """Problems in one object: each required field present, each present field of its type. Extra fields are
    ignored, and a null counts as absent."""
    if not isinstance(obj, dict):
        return [f"{where} is not an object"]
    out = [f"{where}.{f} is missing" for f in required if obj.get(f) is None]
    for f, ok in typed.items():
        if obj.get(f) is not None and not ok(obj[f]):
            out.append(f"{where}.{f} has a wrong type or value: {obj[f]!r:.60}")
    return out


def _items(data: dict, field: str, item_problems) -> list[str]:
    value = data.get(field)
    if value is None:
        return []
    if not isinstance(value, list):
        return [f"{field} is not a list"]
    out: list[str] = []
    for i, item in enumerate(value):
        out += item_problems(item, f"{field}[{i}]")
    return out


def _call_problems(c, where: str, verdict: bool = False) -> list[str]:
    """A call needs action, confidence and rationale. Its key is not checked here: validate() drops an entry whose
    key is missing or unknown, as it always did."""
    typed = {"action": _one_of(ACTIONS), "confidence": _is_number, "rationale": _is_text,
             "rule_agreement": _one_of(RULE_AGREEMENTS), "override_reason": _is_text}
    if verdict:
        typed["verdict"] = _one_of(VERDICTS)
    return _fields(c, where, ("action", "confidence", "rationale"), typed)


def check(data) -> list[str]:
    """Problems that make an analysis unusable for its report (#172), each named by section and field. Empty when
    the report can use it. Sections that are absent are fine (except the four top-level ones); extra fields are
    ignored."""
    if not isinstance(data, dict):
        return ["the analysis file is not a JSON object"]
    out = [f"{f} is missing" for f in TOP_REQUIRED if data.get(f) is None]
    for f in ("headline", "summary", "notes_for_next_run"):
        if data.get(f) is not None and not isinstance(data[f], str):
            out.append(f"{f} is not text")
    if data.get("market_view") is not None:
        out += _fields(data["market_view"], "market_view", ("stance", "confidence", "reasoning"),
                       {"stance": _one_of(STANCES), "confidence": _is_number, "reasoning": _is_text})
    out += _items(data, "position_calls", _call_problems)
    out += _items(data, "newsletter_picks", lambda c, w: _call_problems(c, w, verdict=True))
    out += _items(data, "new_ideas", _call_problems)
    out += _items(data, "market_news", lambda n, w: _fields(
        n, w, ("headline", "why_it_matters", "watch_for"),
        {"headline": _is_text, "why_it_matters": _is_text, "watch_for": _is_text}))
    out += _items(data, "company_profiles", lambda p, w: _fields(
        p, w, ("key", "profile"), {"key": _is_text, "profile": _is_text}))
    for f in ("risks", "questions_for_user", "newsletter_summary"):
        out += _items(data, f, lambda s, w: [] if isinstance(s, str) else [f"{w} is not text"])
    return out


def complete_calls(data: dict | None, section: str = "position_calls") -> list[dict]:
    """The calls of a stored analysis that have a key, an action and a confidence (#172). An analysis stored before
    the checks may lack some of them; such a call is left out of what is built from the analysis."""
    return [c for c in (data or {}).get(section) or []
            if isinstance(c, dict) and all(c.get(f) is not None for f in ("key", "action", "confidence"))]


# ------------------------------------------------------------------ guardrails
def validate(data: dict, facts: dict) -> tuple[dict, list[str]]:
    warn: list[str] = []
    pos = {p["key"]: p for p in facts["portfolio"]["positions"]}
    picks = {p["key"]: p for p in facts.get("newsletter_picks", [])}
    cands = {p["key"]: p for p in facts.get("candidates", [])}
    allowed = {"position_calls": pos, "newsletter_picks": picks, "new_ideas": cands}

    def clamp(v):
        try:  # a numeric string such as "64.5" is a number too (#172), not a 0
            return max(0, min(100, int(float(v))))
        except (TypeError, ValueError, OverflowError):
            return 0

    mv = data.get("market_view", {})
    mv["confidence"] = clamp(mv.get("confidence"))
    for section, valid in allowed.items():
        kept = []
        for c in data.get(section, []):
            key = c.get("key")
            if not isinstance(key, str) or key not in valid:  # a missing or unknown key is dropped (#172 keeps this)
                warn.append(f"dropped {section} entry for unknown key {key!r}")
                continue
            c["confidence"] = clamp(c.get("confidence"))
            rule = valid[c["key"]]["rule_engine"]
            c["rule_action"], c["rule_confidence"] = rule["action"], rule["confidence"]
            main = rule["reasons"][0] if rule["reasons"] else ""
            fired = rule["action"] != "HOLD" and "[V]" in main          # a stated newsletter rule fired
            c["overrides_stated_rule"] = fired and c["action"] != rule["action"]
            c["overrides_9m_sell"] = (rule["action"] == "SELL" and "9-month low" in main
                                      and c["action"] not in ("SELL", "REDUCE"))
            if c["overrides_stated_rule"] and not c.get("override_reason"):
                c["override_reason"] = "(no reason given)"
                warn.append(f"{section}: override without reason for {c['key']}")
            kept.append(c)
        data[section] = kept
    missing = sorted(set(pos) - {c["key"] for c in data.get("position_calls", [])})
    if missing:
        warn.append("no AI call for: " + ", ".join(pos[k]["name"] for k in missing))
    return data, warn


# ------------------------------------------------------------------ the call
def analyse(facts: dict, *, model: str, effort: str, pdf: Path | None = None, client=None,
            max_tokens: int = 32000, base_url: str | None = None, server_fallbacks: bool = True) -> Analysis:
    """One structured Claude call. Raises AnalystError on refusal, truncation or API errors.
    Credentials: ANTHROPIC_API_KEY (a LiteLLM virtual key when going through a gateway);
    base URL: `base_url` or ANTHROPIC_BASE_URL."""
    system = system_prompt()
    content: list[dict] = []
    if pdf is not None and Path(pdf).exists():
        content.append({"type": "document", "title": f"Börsensignale {facts['newsletter']['issue']}",
                        "source": {"type": "base64", "media_type": "application/pdf",
                                   "data": base64.standard_b64encode(Path(pdf).read_bytes()).decode()}})
    task = ("Write the biweekly issue report: read the attached issue, check its recommendations against "
            "the live facts, and apply it to the portfolio. Also fill newsletter_summary (the newsletter's first four "
            "pages) and company_profiles as the schema describes." if facts["scope"] == "issue" else
            "Write a concise one-page daily brief. Lead with any position that needs action; avoid repeating "
            "the detailed newsletter analysis, list only material risks, and use at most two short sentences "
            "for the summary.")
    content.append({"type": "text", "text": f"{task}\n\nFact pack:\n```json\n"
                    f"{json.dumps(facts, ensure_ascii=False, indent=1, default=str)}\n```"})
    try:
        client = client or (anthropic.Anthropic(base_url=base_url) if base_url else anthropic.Anthropic())
        fb = {"betas": [FALLBACK_BETA], "fallbacks": "default"} if server_fallbacks else {}
        with client.beta.messages.stream(
            model=model,
            max_tokens=max_tokens,
            **fb,                                     # server-side fallback if a request is declined
            thinking={"type": "adaptive"},
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": SCHEMA}},
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": content}],
        ) as stream:
            msg = stream.get_final_message()
    except TypeError as e:  # raised by the SDK when no credentials are configured at all
        if "authentication" not in str(e).lower():
            raise
        raise AnalystError("no Anthropic credentials (set ANTHROPIC_API_KEY, or ANTHROPIC_BASE_URL for a gateway)") from e
    except anthropic.AuthenticationError as e:
        raise AnalystError("Anthropic API key missing or invalid (set ANTHROPIC_API_KEY)") from e
    except anthropic.RateLimitError as e:
        raise AnalystError("Anthropic API rate limit reached; try again later") from e
    except anthropic.APIStatusError as e:
        raise AnalystError(f"Anthropic API error {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise AnalystError(f"cannot reach the Anthropic API: {e}") from e

    if msg.stop_reason == "refusal":
        cat = getattr(getattr(msg, "stop_details", None), "category", None)
        raise AnalystError(f"the model declined the request (category: {cat})")
    if msg.stop_reason == "max_tokens":
        raise AnalystError("analysis was cut off (max_tokens); raise ai.max_tokens")
    text = next((b.text for b in msg.content if b.type == "text"), None)
    if not text:
        raise AnalystError("no analysis text in the response")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise AnalystError(f"analysis is not valid JSON: {e}") from e
    data, warnings = validate(data, facts)
    u = msg.usage
    usage = {k: getattr(u, k, None) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                                             "cache_creation_input_tokens")}
    return Analysis(data, getattr(msg, "model", model), usage, warnings)
