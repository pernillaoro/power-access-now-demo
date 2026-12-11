"""
Find statements about electrical power in listing text and classify sites by
how many full 100 kW blocks a new user can draw today.

    findings = extract_findings(text)        # every power statement, with its sentence
    result = summarize(findings)             # category, kW, blocks, expansion
    result = classify(text)                  # both steps

Categories:
    available_now       the listing states how much a new user can draw today, >= 100 kW
    below_threshold     the listing states that less than 100 kW is available today
    needs_verification  connection / transformer / fuse / unspecified or future capacity only
    excluded            the only signals are solar output, charger output or submetering

Expansion is tracked separately for every category. Rules: docs/site-power-schema.md.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

BLOCK_KW = 100

# Converting a fuse rating to kW (docs/Connection size prioritisation rule amperes vs kW MW.docx):
# P = √3 × U × I × cos φ. Listings rarely give a voltage, so low voltage is assumed.
ASSUMED_VOLTAGE_V = 400
ASSUMED_COS_PHI = 0.95


def amps_to_kw(amps: float, volts: float = ASSUMED_VOLTAGE_V, cos_phi: float = ASSUMED_COS_PHI) -> float:
    return math.sqrt(3) * volts * amps * cos_phi / 1000
# Bump when the rules change, so stored results can be recomputed.
EXTRACTOR_VERSION = "5"

# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------
# Industrial property types (Lokalguiden / Verksamhetslokaler names, lower-case stems).
INDUSTRIAL_TYPES = (
    "lager", "logistik", "verkstad", "industri", "produktion", "tillverkning",
    "mark", "tomt", "terminal", "kyl", "frys",
    # English names (translated data)
    "warehouse", "logistic", "workshop", "industrial", "production", "manufactur",
    "land", "plot", "cold storage",
)

# A quantity followed by a power unit. Energy (kWh/MWh) and solar peak (kWp) are excluded.
# Thousands may be grouped with one space ("1 500 kW"); decimals use , or . ("1,5 MW").
NUM = r"(?<![\d,.])(\d{1,3}(?:[  ]\d{3})(?![\d])|\d+(?:[.,]\d+)?)"
POWER_RE = re.compile(NUM + r"\s*(kW|MW|kVA|MVA)(?![a-zA-Zåäö])", re.IGNORECASE)
# Fuse / current ratings: "63 A", "3x63A", "160 ampere".
AMP_RE = re.compile(
    r"(?<![\w,.])(?:(\d)\s*[x×]\s*)?(\d{1,2}[  ]\d{3}(?!\d)|\d{2,4})\s*(?:A(?![a-zA-Zåäö])|amp(?:ere)?\b)"
)

# An amperage only counts as a fuse rating in this context; otherwise "Götgatan 17A"
# would be a 17 A fuse.
FUSE_CONTEXT = ("säkring", "säkrad", "ampere", "amp ", "fuse", "abonnemang", "elcentral", "servis")
# Words right next to the number (within AMP_WINDOW characters) that make it a current
# rating: "kraftanslutning 500A", "transformatorer om 1250A". These also work for "500A".
AMP_STRONG_NEAR = re.compile(
    r"säkr|ampere|fuse|abonnemang|elcentral|servis|kraftanslutning|kraftförsörjning"
    r"|strömkapacitet|elkapacitet|transformator|ställverk",
    re.IGNORECASE,
)
# Weaker words, accepted only with a space before the unit ("320 A el", "250 A elkapacitet",
# "Strömkapacitet: 500 A"); an address is written "17A", not "17 A".
AMP_WEAK_NEAR = re.compile(
    r"(?<![\wåäö])(?:el|el-\w*|ström\w*|starkström\w*|kraft\w*|anslutning\w*|\w*kapacitet|kv|in i fastigheten|power|capacity|supply|electric\w*"
    r"|in the building|into the property)(?![\wåäö])",
    re.IGNORECASE,
)
AMP_WINDOW = 40

# Clause cues. Lower-case; matched as substrings of the lower-cased clause.
AVAILABLE_CUES = (
    "tillgänglig", "tillgängligt", "ledig", "ledigt", "disponibel", "finns att tillgå",
    "kan tas ut", "kan nyttjas", "kan användas", "att nyttja", "uttag", "available",
    "idag", "i dag", "today", "currently", "for use", "spare",
)
EXPANSION_CUES = (
    "kan utökas", "utökas", "utöka", "utökning", "uppsäkring", "uppsäkras", "säkras upp",
    "nätförstärkning", "förstärkning", "kan ökas", "ökas", "öka till", "höjas", "kan höjas",
    "möjlighet till mer", "möjlighet att öka", "expand", "upgrade", "increase", "future",
    "framtida", "planerad", "på sikt", "efter ombyggnad",
    "bygga ut", "byggas ut", "utbyggnad", "potential", "mer effekt",
)
# Only next to a kW/MW figure: "tilldelats ytterligare 30 MW".
EXPANSION_FIGURE_CUES = ("ytterligare", "additional")
CONNECTION_CUES = (
    "anslutning", "anslutningseffekt", "elanslutning", "connection", "connected",
    "abonnemang", "abonnerad", "nätstation", "ställverk", "transformator", "transformer",
    "huvudsäkring", "säkring", "fuse", "högspänning", "elkapacitet", "effekt",
    "subscription", "high voltage", "high-voltage", "low voltage", "access to",
)
# Phrases that mention spare capacity without saying how much.
UNSPECIFIED_SPARE = (
    "god elkapacitet", "hög elkapacitet", "stor elkapacitet", "bra elkapacitet",
    "gott om el", "god tillgång till el", "kraftig el", "stark el", "ledig kapacitet",
    "ledig elkapacitet", "ledig effekt", "extra kapacitet", "elkapacitet finns",
)
# Terms that count as a power signal even without a number (step 1 of the brief).
POWER_TERMS = (
    "elkapacitet", "anslutningseffekt", "huvudsäkring", "ställverk", "transformator",
    "nätstation", "högspänning", "uppsäkring", "elanslutning",
    "mellanspänning", "kraftanslutning", "strömkapacitet", "starkström", "reservkraft",
    "datahall", "serverhall", "datacenter", "industriell el",
    "transformer", "high voltage", "high-voltage", "medium voltage", "medium-voltage",
    "substation", "switchgear", "main fuse", "power capacity", "backup power",
)
# Signals that never count on their own.
SOLAR = ("solcell", "solpanel", "solkraft", "solenergi", "kwp", "solar", "pv-anläggning")
CHARGER = ("laddbox", "laddstolp", "laddplats", "laddstation", "laddare", "laddning",
           "laddinfrastruktur", "snabbladd", "charger", "charging", "elbil")
SUBMETER = ("undermätning", "undermätare", "egen elmätare", "separat elmätare",
            "individuell mätning", "submeter", "sub-meter", "elmätare")

# Words that make a sentence about electricity (whole words / stems), used when a
# sentence has no number, e.g. "kan utökas efter nätförstärkning".
ELECTRIC_RE = re.compile(
    r"(?<![\wåäö])(el|el-\w*|elkapacitet\w*|elnät\w*|elanslutning\w*|elförsörjning\w*|eleffekt\w*"
    r"|elservis\w*|elabonnemang\w*|elleverans\w*|elkraft\w*|effekt(?!iv)\w*|säkring\w*|uppsäkr\w*"
    r"|nätförstärkning\w*|transformator\w*|ställverk\w*|power|electric\w*|electricity)(?![\wåäö])",
    re.IGNORECASE,
)


def has_word(text: str, phrases) -> bool:
    """Like has(), but each phrase must end at a word boundary ("stark el" != "stark elegant")."""
    return any(re.search(re.escape(p) + r"(?![\wåäö])", text) for p in phrases)


ABBREVIATIONS = ("ca", "bl.a", "t.ex", "ev", "inkl", "exkl", "max", "min", "kvm", "st", "nr", "resp", "mm", "osv",
                 "approx", "appr", "incl", "e.g", "i.e")
YEAR_RE = re.compile(r"\b(20[2-4]\d)\b")
TIMING_RE = re.compile(
    r"((?:q[1-4]|kvartal [1-4])\s*20[2-4]\d|(?:inom|within)\s+\d+\s*(?:år|månader|veckor|years?|months?|weeks?)"
    r"|(?:våren|hösten|sommaren|vintern|spring|autumn|summer|winter)\s+20[2-4]\d|\b20[2-4]\d\b)",
    re.IGNORECASE,
)
CONDITION_RE = re.compile(
    r"((?:efter|vid|genom|mot|i samband med|förutsatt|after|subject to|upon|with)\s+[^,.;]{3,80})",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------
@dataclass
class Finding:
    kind: str            # available | connection | expansion | fuse | unspecified | term | solar | charger | submeter
    sentence: str
    value: float | None = None
    unit: str | None = None
    value_kw: float | None = None
    expansion_mode: str | None = None  # "to" (new total) | "by" (increase) | None


@dataclass
class SiteResult:
    category: str | None              # None = no power signal at all
    available_kw: float | None = None
    available_basis: str | None = None  # see SitePower.available_basis
    blocks_today: int | None = None
    connection_kw: float | None = None
    fuse_amps: int | None = None
    expansion_mentioned: bool = False
    expansion_mode: str | None = None
    expansion_amount_kw: float | None = None
    expansion_potential_kw: float | None = None
    expansion_blocks: int | None = None
    expansion_timing: str | None = None
    expansion_conditions: str | None = None
    evidence: str | None = None
    findings: list[Finding] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------
def to_float(s: str) -> float:
    s = s.replace(" ", " ")
    if " " in s:  # "1 500" thousands
        return float(s.replace(" ", ""))
    return float(s.replace(",", "."))


def to_kw(value: float, unit: str) -> float:
    u = unit.lower()
    # kVA is treated as kW (power factor ~1); the unit is kept in findings so it can be checked.
    return value * 1000 if u in ("mw", "mva") else value


def blocks(kw: float | None) -> int | None:
    return None if kw is None else int(math.floor(kw / BLOCK_KW + 1e-9))


def split_sentences(text: str) -> list[str]:
    """Split on . ! ? newlines and bullets, but not after abbreviations or inside numbers."""
    text = re.sub(r"\s*[•·▪●]\s*", "\n", text)
    out, buf = [], ""
    i = 0
    while i < len(text):
        ch = text[i]
        buf += ch
        if ch == "\n":
            out.append(buf)
            buf = ""
        elif ch in ".!?":
            nxt = text[i + 1] if i + 1 < len(text) else " "
            prev_word = re.search(r"([\w.]+)\.$", buf)
            is_abbrev = bool(prev_word) and prev_word.group(1).lower().rstrip(".") in ABBREVIATIONS
            is_decimal = ch == "." and i > 0 and text[i - 1].isdigit() and nxt.isdigit()
            if nxt.isspace() and not is_abbrev and not is_decimal:
                out.append(buf)
                buf = ""
        i += 1
    out.append(buf)
    return [s.strip() for s in out if s.strip()]


def split_clauses(sentence: str) -> list[str]:
    """Clauses: split on commas/semicolons/dashes not inside numbers, and on ' men ' / ' but '."""
    parts = re.split(r"(?<!\d),(?!\d)|;|\s[–—-]\s|\s(?:men|but|samt|while)\s", sentence)
    return [p.strip() for p in parts if p and p.strip()]


def has(text: str, cues) -> bool:
    t = text.lower()
    return any(c in t for c in cues)


def exclusion_kind(text: str) -> str | None:
    if has(text, SOLAR):
        return "solar"
    if has(text, CHARGER):
        return "charger"
    if has(text, SUBMETER):
        return "submeter"
    return None


def expansion_mode(clause: str) -> str | None:
    t = clause.lower()
    by = re.search(r"\b(?:med|by|ytterligare|additional|extra|another)\b\s*(?:ca\.?\s*)?\d|\+\s*\d", t)
    to = re.search(r"\b(?:till|to|upp till|up to|totalt|total of)\b\s*(?:ca\.?\s*)?\d", t)
    if by and not to:
        return "by"
    if to and not by:
        return "to"
    if by and to:  # both: whichever comes right before the number wins
        return "by" if by.start() > to.start() else "to"
    return None


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------
def extract_findings(text: str) -> list[Finding]:
    findings: list[Finding] = []
    for sentence in split_sentences(text):
        s_low = sentence.lower()
        sentence_has_quantity = False
        figure_expands = False  # an expansion cue right after a figure: ">500 A, kan utökas"
        sentence_exclusion = exclusion_kind(s_low)
        for clause in split_clauses(sentence):
            c_low = clause.lower()
            exclusion = exclusion_kind(c_low)
            # "Solcellsanläggning på taket, 120 kW": the number's clause has no cue of its
            # own, so it belongs to the solar/charger/submeter subject of the sentence.
            if not exclusion and sentence_exclusion and not has(
                c_low, AVAILABLE_CUES + EXPANSION_CUES + CONNECTION_CUES
            ):
                exclusion = sentence_exclusion
            for m in POWER_RE.finditer(clause):
                sentence_has_quantity = True
                value, unit = to_float(m.group(1)), m.group(2)
                # "2,300 kW" in English is 2 300 kW; a kW figure with three decimals isn't
                # plausible. MW stays decimal ("1,250 MW" = 1.25 MW in Swedish).
                if unit.lower() in ("kw", "kva") and re.fullmatch(r"[1-9]\d{0,2},\d{3}", m.group(1)):
                    value = float(m.group(1).replace(",", ""))
                kw = to_kw(value, unit)
                if exclusion:
                    findings.append(Finding(exclusion, sentence, value, unit, kw))
                elif has(c_low, EXPANSION_CUES + EXPANSION_FIGURE_CUES) or _expansion_before(
                    sentence, clause, m.start()
                ):
                    findings.append(Finding("expansion", sentence, value, unit, kw, expansion_mode(clause)))
                elif has(c_low, AVAILABLE_CUES) and not has(c_low, ("anslutning", "connection", "transformator", "transformer", "abonnemang")):
                    findings.append(Finding("available", sentence, value, unit, kw))
                else:
                    findings.append(Finding("connection", sentence, value, unit, kw))
                    figure_expands |= _expands_after(sentence, clause, m.end())
            for m in AMP_RE.finditer(clause):
                if exclusion:
                    continue
                multiplier, unit_word = m.group(1), m.group(0).lower()
                # The window may cross commas: "800 A, adapted for power-intensive operations".
                at = max(0, sentence.find(clause)) + m.start()
                near = sentence[max(0, at - AMP_WINDOW): at + len(m.group(0)) + AMP_WINDOW]
                spaced = bool(re.search(r"\d\s+(?:a|amp)", unit_word))
                if not (
                    multiplier or "amp" in unit_word or has(c_low, FUSE_CONTEXT)
                    or AMP_STRONG_NEAR.search(near)
                    or (spaced and AMP_WEAK_NEAR.search(near.replace(m.group(0), " ")))
                ):
                    continue  # a house number like "Drottninggatan 95A"
                amps = int(re.sub(r"\D", "", m.group(2)))
                sentence_has_quantity = True
                figure_expands |= _expands_after(sentence, clause, m.end())
                findings.append(Finding("fuse", sentence, amps, "A"))
        # Expansion without a number ("kan utökas efter nätförstärkning"), or next to a
        # figure that isn't itself the expansion ("minst 3000 A med möjlighet att bygga ut").
        mine = [f for f in findings if f.sentence is sentence]
        if sentence_has_quantity:
            # The cue must share a clause with a figure or an electricity word, or follow
            # the figure's clause directly (">500 ampere, med möjlighet att utöka efter behov").
            clauses = split_clauses(sentence)
            powered = [bool(POWER_RE.search(c) or AMP_RE.search(c) or ELECTRIC_RE.search(c)) for c in clauses]
            grows = any(
                has(c.lower(), EXPANSION_CUES) and (powered[i] or (i > 0 and powered[i - 1]))
                for i, c in enumerate(clauses)
            )
        else:
            grows = has(s_low, EXPANSION_CUES) and bool(ELECTRIC_RE.search(s_low))
        if (grows or figure_expands) and not any(f.kind == "expansion" for f in mine):
            if figure_expands or not has(s_low, SOLAR + CHARGER):
                findings.append(Finding("expansion", sentence))
        if not sentence_has_quantity:
            if has_word(s_low, UNSPECIFIED_SPARE):
                findings.append(Finding("unspecified", sentence))
            elif has(s_low, POWER_TERMS):
                findings.append(Finding("term", sentence))
            elif has(s_low, SOLAR) and re.search(r"\bsol", s_low):
                findings.append(Finding("solar", sentence))
            elif has(s_low, ("laddbox", "laddstolp", "laddplats", "laddstation", "laddinfrastruktur")):
                findings.append(Finding("charger", sentence))
            elif has(s_low, ("undermätning", "undermätare")):
                findings.append(Finding("submeter", sentence))
    return findings


def _expansion_before(sentence: str, clause: str, start: int) -> bool:
    """A figure with no cue of its own, after an expansion phrase in the same sentence:
    "Efter 2030 finns möjlighet till mer effekt, ... kunna hantera upp till 150 MW"."""
    c_low = clause.lower()
    if has(c_low, AVAILABLE_CUES + CONNECTION_CUES):
        return False
    pos = sentence.find(clause)
    before = sentence[: (pos if pos >= 0 else 0) + start].lower()
    return has(before, EXPANSION_CUES)


def _expands_after(sentence: str, clause: str, end: int, window: int = 60) -> bool:
    """True when an expansion cue follows the figure that ends at `end` in `clause`."""
    start = sentence.find(clause)
    after = sentence[start + end: start + end + window] if start >= 0 else clause[end: end + window]
    return has(after.lower(), EXPANSION_CUES)


def classify(text: str) -> SiteResult:
    return summarize(extract_findings(text))


def summarize(f: list[Finding]) -> SiteResult:
    """Category, available kW, blocks and expansion from a site's findings (one or more listings)."""
    res = SiteResult(category=None, findings=list(f))
    if not f:
        return res

    available = [x for x in f if x.kind == "available"]
    connection = [x for x in f if x.kind == "connection"]
    fuses = [x for x in f if x.kind == "fuse"]
    expansions = [x for x in f if x.kind == "expansion"]
    signals = [x for x in f if x.kind in ("available", "connection", "fuse", "unspecified", "term", "expansion")]

    if connection:
        res.connection_kw = max(x.value_kw for x in connection)
    if fuses:
        res.fuse_amps = int(max(x.value for x in fuses))

    if available:
        best = max(available, key=lambda x: x.value_kw)
        res.available_kw = best.value_kw
        res.blocks_today = blocks(best.value_kw)
        res.evidence = best.sentence
        res.category = "available_now" if res.blocks_today >= 1 else "below_threshold"
        if res.category == "below_threshold":
            res.blocks_today = 0
    elif signals:
        res.category = "needs_verification"
        # The strongest figure is the best evidence: connection kW, then fuse amps.
        if connection:
            res.evidence = max(connection, key=lambda x: x.value_kw).sentence
        elif fuses:
            res.evidence = max(fuses, key=lambda x: x.value).sentence
        else:
            res.evidence = signals[0].sentence
    else:
        res.category = "excluded"
        res.evidence = f[0].sentence

    if expansions:
        res.expansion_mentioned = True
        with_amount = [x for x in expansions if x.value_kw is not None]
        e = max(with_amount, key=lambda x: x.value_kw) if with_amount else expansions[0]
        res.expansion_mode = e.expansion_mode
        res.expansion_amount_kw = e.value_kw
        if e.value_kw is not None:
            if e.expansion_mode == "by":
                base = res.available_kw
                res.expansion_potential_kw = None if base is None else base + e.value_kw
            else:  # "to", or unclear: the stated figure is the new total
                res.expansion_potential_kw = e.value_kw
        res.expansion_blocks = blocks(res.expansion_potential_kw)
        timing = TIMING_RE.search(e.sentence)
        res.expansion_timing = timing.group(1) if timing else None
        cond = CONDITION_RE.findall(e.sentence)
        res.expansion_conditions = "; ".join(c.strip() for c in cond) or None
        if res.evidence is None:
            res.evidence = e.sentence
    return res


# ---------------------------------------------------------------------------
# Property types
# ---------------------------------------------------------------------------
def is_industrial(types: str | None) -> bool:
    t = (types or "").lower()
    return any(k in t for k in INDUSTRIAL_TYPES)
