"""The words of the "since the last brief" items (#204), in the report language. The Overview page, the brief and
the e-mail all take their text from here; only the money format differs (the page uses web.formats, the brief
and the e-mail i18n.num)."""
from __future__ import annotations

from . import changes, i18n
from .i18n import _

SIGNAL_WORDS = {1: "Positive", 0: "Neutral", -1: "Negative"}


def brief_money(value: float) -> str:
    """A change in whole euros as the brief writes money: +120 €, −45 € (German 1.200 €)."""
    sign = "+" if value > 0 else "−" if value < 0 else ""
    return f"{sign}{i18n.num(abs(value), 0)} €"


def parts(item: dict, money=brief_money) -> tuple[str, str]:
    """(name, what changed) of one item."""
    kind = item["kind"]
    if kind in ("sell_new", "sell_cleared", "action"):
        rest = f"{i18n.action(item['from'])} → {i18n.action(item['to'])}"
    elif kind == "confidence":
        rest = f"{_('Confidence')} {i18n.num(item['confidence_from'], 0)} → {i18n.num(item['confidence_to'], 0)}"
    elif kind == "safety":
        rest = f"{_(SIGNAL_WORDS[item['from']])} → {_(SIGNAL_WORDS[item['to']])}"
    else:
        rest = str(money(item["delta_eur"]))
    return item["name"], rest


def line(item: dict, money=brief_money) -> str:
    name, rest = parts(item, money)
    return f"{name}: {rest}"


def brief_line(items: list[dict]) -> str:
    """"Since the last brief: Alpha: HOLD → SELL; Beta: Confidence 50 → 61; + 2 more". Empty without items."""
    if not items:
        return ""
    shown, more = changes.limit(items, changes.BRIEF_ITEMS)
    text = "; ".join(line(i) for i in shown)
    if more:
        text += "; " + _("+ {n} more").format(n=more)
    return f"{_('Since the last brief')}: {text}"
