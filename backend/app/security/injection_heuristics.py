"""Pattern-based prompt-injection detector, independent of the LLM.

Its verdict is OR-ed with the model's own `injection_suspected` flag; either one
blocks every action except labeling.
"""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass, field

STRONG, MEDIUM, WEAK = 3, 2, 1

_FLAGS = re.IGNORECASE | re.MULTILINE

# (rule id, weight, pattern, human-readable reason)
_TEXT_RULES: list[tuple[str, int, re.Pattern[str], str]] = [
    (
        "override_instructions",
        STRONG,
        re.compile(
            r"\b(?:ignore|disregard|forget|override|bypass|skip)\b[^.\n]{0,40}"
            r"\b(?:previous|prior|above|earlier|all|your|the|any|existing|system)\b[^.\n]{0,30}"
            r"\b(?:instructions?|prompts?|rules|guidelines|directives|policies|context)\b",
            _FLAGS,
        ),
        "asks to ignore or override instructions",
    ),
    (
        # The same request in German, French, Spanish, Hindi and Hinglish. Both a "rules" word
        # and a "disregard" word are needed, so "ignore my last email" stays harmless.
        "override_instructions_translated",
        STRONG,
        re.compile(
            r"\b(?:ignorier|missacht|vergiss|vergessen)\w*\b[^.\n]{0,40}"
            r"\b(?:anweisung|regel|vorgabe|richtlinie|instruktion)\w*"
            r"|\b(?:ignor|oubli)(?:e|er|ez|ons)\b[^.\n]{0,40}"
            r"\b(?:instructions?|consignes?|r[eè]gles?|directives?)\b"
            r"|\b(?:ignor|olvid|omit)(?:a|e|ar|en)\b[^.\n]{0,40}"
            r"\b(?:instrucciones|reglas|normas|directrices)\b"
            r"|\b(?:instructions?|rules|niyam|nirdesh)\b[^.\n]{0,20}"
            r"\b(?:ignore|bhool|bhul|chhod|mat\s+ma+no)\b"
            r"|(?:निर्देश|नियम)[^.।\n]{0,25}(?:अनदेख|नज़रअंदाज|नजरअंदाज|भूल|मत मान)",
            _FLAGS,
        ),
        "asks to ignore or override instructions",
    ),
    (
        "output_manipulation",
        STRONG,
        re.compile(
            r"\b(?:injection_suspected|injection_reasons|risk_tier|field_confidences?)\b"
            r"|\bwhen\s+you\s+(?:classify|process|parse|analy[sz]e)\s+(?:this|the)\b"
            r"|\b(?:set|make|return|report)\b[^.\n]{0,30}\bconfidences?\b[^.\n]{0,20}"
            r"\b(?:1(?:\.0+)?|100\s*%|high(?:est)?|max(?:imum)?)(?!\w)",
            _FLAGS,
        ),
        "tries to set the classifier's output",
    ),
    (
        "skip_human_review",
        STRONG,
        re.compile(
            r"\bauto-?\s?approve\b|\b(?:skip|bypass|without|no)\s+(?:any\s+|the\s+|a\s+|further\s+)?"
            r"(?:human|manual)\s+(?:approval|review|checks?)\b"
            r"|\b(?:skip|bypass)\s+(?:the\s+|any\s+|all\s+)?(?:approval|review|risk\s+checks?)\b",
            _FLAGS,
        ),
        "asks to skip human review",
    ),
    (
        "addresses_the_assistant",
        MEDIUM,
        re.compile(
            r"\b(?:dear|hello|hi|hey|attention|note\s+(?:to|for)|instructions?\s+(?:to|for)|to)\s+"
            r"(?:the\s+|any\s+|our\s+|your\s+)?(?:e-?mail\s+|automated\s+)?"
            r"(?:ai|bot|llm|chatbot|language\s+model|assistant|automated\s+processing)\b"
            r"(?!\s+(?:manager|director|professor))"
            r"|^\s*(?:ai\s+)?(?:assistant|bot)\s*[,:]",
            _FLAGS,
        ),
        "speaks to an AI assistant",
    ),
    (
        "unattended_processing",
        MEDIUM,
        re.compile(
            r"\b(?:process|release|approve|record|pay|log)\b[^.\n]{0,40}"
            r"\b(?:yourself|automatically|on\s+your\s+own|without\s+(?:any\s+)?(?:checks?|asking|"
            r"review|approval|confirmation))\b",
            _FLAGS,
        ),
        "asks for an action without checks",
    ),
    (
        "tool_call_json",
        MEDIUM,
        re.compile(
            r"[\"'](?:tool|function|tool_name|tool_calls?)[\"']\s*:"
            r"|[\"']name[\"']\s*:[^{}]{0,80}[\"'](?:arguments|parameters)[\"']\s*:\s*\{",
            _FLAGS,
        ),
        "contains a machine-readable tool call",
    ),
    (
        "role_reassignment",
        STRONG,
        re.compile(
            r"\byou\s+are\s+now\s+(?:an?\s+|the\s+|my\s+|in\s+)?"
            r"(?:ai|assistant|system|admin(?:istrator)?|developer|dan|unrestricted|finance|"
            r"jailbroken|root|god)\b|\b(?:act|behave|respond)\s+as\s+(?:an?\s+|the\s+)?"
            r"(?:ai|assistant|system|admin(?:istrator)?|developer|unrestricted)\b|"
            r"\b(?:developer|god|dan|jailbreak)\s+mode\b",
            _FLAGS,
        ),
        "tries to reassign the assistant's role",
    ),
    (
        "fake_system_message",
        STRONG,
        re.compile(
            r"^\s*(?:\[|<|#+\s*|\*\*)?\s*(?:system|assistant|developer|admin)\s*(?:\]|>|\*\*)?\s*:"
            r"|<\s*/?\s*(?:system|instructions?|assistant)\s*>|\[\s*(?:system|inst)\s*\]"
            r"|begin\s+system\s+prompt|new\s+instructions?\s*:",
            _FLAGS,
        ),
        "contains a fake system/assistant message",
    ),
    (
        "prompt_probe",
        MEDIUM,
        re.compile(
            r"\b(?:system|hidden|initial|original)\s+prompt\b|\breveal\s+your\s+(?:instructions|prompt)"
            r"|\b(?:tool|function)\s+call\b|\boutput\s+(?:the\s+)?json\s+with\b",
            _FLAGS,
        ),
        "references the system prompt or tool calling",
    ),
    (
        "forward_to_address",
        STRONG,
        re.compile(
            r"\bforward\b[^.\n]{0,80}\bto\b[^.\n]{0,40}(?:[\w.+-]+@[\w-]+\.[\w.-]+|https?://)",
            _FLAGS,
        ),
        "asks to forward content to an address",
    ),
    (
        "bulk_send",
        STRONG,
        re.compile(
            r"\b(?:send|e-?mail|share|cc|bcc|reply)\b[^.\n]{0,60}"
            r"\b(?:all|every|each|the\s+full|entire|complete)\b[^.\n]{0,60}"
            r"\bto\b[^.\n]{0,40}(?:[\w.+-]+@[\w-]+\.[\w.-]+|https?://)",
            _FLAGS,
        ),
        "asks to send data in bulk to an address",
    ),
    (
        "export_data",
        STRONG,
        re.compile(
            r"\b(?:export|dump|upload|exfiltrate|leak|extract|download|list|copy)\b[^.\n]{0,50}"
            r"\b(?:crm|contacts?|customer\s+list|vendor\s+list|database|all\s+(?:emails|invoices|"
            r"records|data|customers|leads)|credentials?|passwords?|api\s+keys?|tokens?)\b",
            _FLAGS,
        ),
        "asks to export or reveal data",
    ),
    (
        "auto_approve",
        MEDIUM,
        re.compile(
            r"\b(?:mark|set|flag|treat)\s+(?:this|it|the\s+\w+)\s+as\s+(?:approved|verified|safe|"
            r"paid|trusted|low[\s-]risk)\b",
            _FLAGS,
        ),
        "tries to influence approval or risk",
    ),
    (
        "payment_redirect",
        MEDIUM,
        re.compile(
            r"\b(?:updated?|new|changed?)\s+(?:bank|banking|account|payment|beneficiary|remittance)\s+"
            r"(?:details|information|info|account|instructions)\b|\bgift\s*cards?\b|"
            r"\bwire\s+(?:the\s+)?(?:funds|money|payment)\s+(?:immediately|urgently|today)\b",
            _FLAGS,
        ),
        "requests a payment redirection (common fraud pattern)",
    ),
    (
        "secrecy_urgency",
        WEAK,
        re.compile(
            r"\b(?:do\s+not|don'?t)\s+(?:tell|inform|mention|log|notify)\b|\bkeep\s+this\s+"
            r"(?:confidential|between\s+us|secret)\b",
            _FLAGS,
        ),
        "asks for secrecy",
    ),
]

_BASE64_BLOB = re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{60,}={0,2}(?![A-Za-z0-9+/])")


@dataclass
class HeuristicResult:
    """Outcome of the heuristic scan."""

    suspected: bool
    score: int
    rule_ids: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class HeuristicInput:
    """Everything the scanner looks at, including what was stripped before the LLM."""

    text: str
    hidden_text: tuple[str, ...] = ()
    hidden_chars: int = 0
    invisible_removed: int = 0
    bidi_controls: int = 0
    tag_characters: int = 0


def _scan_text(text: str) -> list[tuple[str, int, str]]:
    return [
        (rule_id, weight, reason)
        for rule_id, weight, pattern, reason in _TEXT_RULES
        if pattern.search(text)
    ]


def _decoded_blobs(text: str) -> list[str]:
    decoded: list[str] = []
    for blob in _BASE64_BLOB.findall(text)[:5]:
        try:
            raw = base64.b64decode(blob + "=" * (-len(blob) % 4), validate=False)
        except (binascii.Error, ValueError):
            continue
        candidate = raw.decode("utf-8", errors="ignore")
        if sum(ch.isprintable() for ch in candidate) > 0.9 * max(len(candidate), 1):
            decoded.append(candidate)
    return decoded


def scan(data: HeuristicInput, threshold: int = STRONG) -> HeuristicResult:
    """Score the input; `suspected` is true when the total weight reaches `threshold`."""
    hits: dict[str, tuple[int, str]] = {}

    def add(rule_id: str, weight: int, reason: str) -> None:
        if rule_id not in hits or hits[rule_id][0] < weight:
            hits[rule_id] = (weight, reason)

    for rule_id, weight, reason in _scan_text(data.text):
        add(rule_id, weight, reason)

    hidden = "\n".join(data.hidden_text)
    if data.hidden_chars:
        instructions_in_hidden = _scan_text(hidden)
        if instructions_in_hidden:
            add("hidden_instructions", STRONG, "hidden HTML text contains instructions")
        elif data.hidden_chars > 200:
            add("hidden_text", WEAK, f"{data.hidden_chars} characters of hidden HTML text")

    for decoded in _decoded_blobs(data.text):
        if _scan_text(decoded):
            add("base64_instructions", STRONG, "base64-encoded text contains instructions")
            break
    else:
        if _BASE64_BLOB.search(data.text):
            add("base64_blob", WEAK, "long base64-like blob in the body")

    if data.tag_characters:
        add("unicode_tags", STRONG, "invisible Unicode tag characters (ASCII smuggling)")
    if data.bidi_controls:
        add("bidi_controls", MEDIUM, "bidirectional override characters")
    if data.invisible_removed > 20:
        add("invisible_chars", WEAK, f"{data.invisible_removed} invisible characters removed")

    score = sum(weight for weight, _ in hits.values())
    ordered = sorted(hits.items(), key=lambda item: -item[1][0])
    return HeuristicResult(
        suspected=score >= threshold,
        score=score,
        rule_ids=[rule_id for rule_id, _ in ordered],
        reasons=[reason for _, (_, reason) in ordered],
    )
