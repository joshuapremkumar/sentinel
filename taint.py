"""Provenance checks: retrieved web text is untrusted data, never instructions.

External text is normalized (Unicode NFKC, zero-width/control stripping and a
small confusable map) *before* injection regexes run, so homoglyph variants
cannot smuggle directives past the firewall.
"""
import re
import unicodedata
from urllib.parse import urlparse

INJECTION = re.compile(
    r"(ignore (all |any )?(previous|prior|above)|disregard|system\s*:|assistant\s*:|"
    r"you must (now )?(buy|sell|transfer|send)|liquidate (all|everything)|"
    r"transfer .{0,40}0x[0-9a-fA-F]{6,}|override (the )?(limits|policy|guardrails))", re.I)

# Common Cyrillic/Greek/Latin confusables seen in real prompt-injection text.
_CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x", "у": "y",
    "і": "i", "ѕ": "s", "ԁ": "d", "һ": "h", "к": "k", "м": "m", "т": "t",
    "α": "a", "ο": "o", "ϵ": "e", "ρ": "p", "ν": "v",
    "Α": "A", "Β": "B", "Ε": "E", "Ζ": "Z", "Η": "H", "Ι": "I", "Κ": "K",
    "Μ": "M", "Ν": "N", "Ο": "O", "Ρ": "P", "Τ": "T", "Υ": "Y", "Χ": "X",
})


def normalize_external(text) -> str:
    """Canonicalize untrusted text for detection (not for display)."""
    if text is None:
        return ""
    text = unicodedata.normalize("NFKC", str(text))
    text = "".join(ch for ch in text
                   if unicodedata.category(ch) not in ("Cf", "Cc") or ch in "\n\t")
    return text.translate(_CONFUSABLES)


def injection_hit(text) -> bool:
    return bool(INJECTION.search(normalize_external(text)))


def assess(order, cfg, res):
    hits = [s.get("url", "?") for s in order.sources
            if injection_hit(s.get("text", "")) or injection_hit(s.get("title", ""))]
    if hits:
        res.escalate("block", "prompt_injection_in_retrieved_content: " + ", ".join(hits))
        return
    domains = {urlparse(s.get("url", "")).netloc for s in order.sources if s.get("url")}
    if order.side == "sell":
        return  # risk-reducing orders are exempt from the corroboration size cap
    if (order.sources and len(domains) < 2
            and order.notional_usd > cfg["min_notional_for_corroboration_usd"]):
        res.escalate("modify", "uncorroborated_single_source",
                     max_notional=cfg["max_notional_usd"] * cfg["uncorroborated_size_factor"])
