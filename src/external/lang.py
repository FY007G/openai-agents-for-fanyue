"""Language identification for the Sales Agent system.

Strategy
--------
1. Script-segment text by Unicode script (Latin, CJK, Hiragana, Cyrillic,
   Arabic, Hebrew, Devanagari, Bengali, Thai, Hangul, Greek).
2. Run lingua detection on each non-trivial segment against a curated set of
   40+ top global languages.
3. Aggregate segments by letter count → primary language + confidence.
4. Expose ``is_mixed`` and a per-segment breakdown for tracing & LLM context.

Performance: ~10-30 ms per typical short message (well under the 1000 ms
budget). The lingua detector is built once at import with preloaded models.

Backward-compatible tuple API (``detect_language``) is preserved; new callers
should prefer ``detect_language_detailed`` for the rich result.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Optional, Tuple

try:
    from lingua import Language, LanguageDetectorBuilder

    # Curated set of 40+ top global languages by speaker count, all supported
    # by lingua. Adding low-resource languages (e.g. Xhosa, Yoruba) hurts
    # accuracy on short Latin text — keep this list curated.
    _SUPPORTED_LANGUAGES = (
        Language.ENGLISH,
        Language.CHINESE,
        Language.SPANISH,
        Language.FRENCH,
        Language.GERMAN,
        Language.JAPANESE,
        Language.KOREAN,
        Language.PORTUGUESE,
        Language.RUSSIAN,
        Language.ARABIC,
        Language.ITALIAN,
        Language.DUTCH,
        Language.THAI,
        Language.VIETNAMESE,
        Language.INDONESIAN,
        Language.MALAY,
        Language.TURKISH,
        Language.POLISH,
        Language.UKRAINIAN,
        Language.HEBREW,
        Language.HINDI,
        Language.SWEDISH,
        Language.BOKMAL,
        Language.NYNORSK,
        Language.DANISH,
        Language.FINNISH,
        Language.ICELANDIC,
        # ── Added for 30+ top global language coverage ──────────────────────
        Language.BENGALI,    # bn — top-10 by speakers
        Language.URDU,       # ur
        Language.MARATHI,    # mr
        Language.TELUGU,     # te
        Language.TAMIL,      # ta
        Language.PUNJABI,    # pa
        Language.PERSIAN,    # fa
        Language.TAGALOG,    # tl — Philippines
        Language.SWAHILI,    # sw — East Africa
        Language.ROMANIAN,   # ro
        Language.CZECH,      # cs
        Language.HUNGARIAN,  # hu
        Language.GREEK,      # el
        Language.CATALAN,    # ca
        Language.CROATIAN,   # hr
        Language.SERBIAN,    # sr
    )

    _DETECTOR = (
        LanguageDetectorBuilder.from_languages(*_SUPPORTED_LANGUAGES)
        .with_preloaded_language_models()
        .build()
    )
    _LINGUA_AVAILABLE = True
    SUPPORTED_LANG_CODES = frozenset(
        lang.iso_code_639_1.name.lower() for lang in _SUPPORTED_LANGUAGES
    )
except ImportError:
    _LINGUA_AVAILABLE = False
    SUPPORTED_LANG_CODES = frozenset(
        {"en", "zh", "es", "fr", "de", "ja", "ko", "pt", "ru", "ar",
         "it", "nl", "th", "vi", "id", "ms", "tr", "pl", "uk", "he", "hi",
         "sv", "nb", "nn", "da", "fi", "is",
         "bn", "ur", "mr", "te", "ta", "pa", "fa", "tl", "sw",
         "ro", "cs", "hu", "el", "ca", "hr", "sr"}
    )

logger = logging.getLogger(__name__)

_LANG_NAME_MAP: dict[str, str] = {
    "en": "English", "zh": "Chinese (中文)", "es": "Spanish (Español)",
    "fr": "French (Français)", "de": "German (Deutsch)",
    "ja": "Japanese (日本語)", "ko": "Korean (한국어)",
    "pt": "Portuguese (Português)", "ru": "Russian (Русский)",
    "ar": "Arabic (العربية)", "it": "Italian (Italiano)",
    "nl": "Dutch (Nederlands)", "th": "Thai (ไทย)",
    "vi": "Vietnamese (Tiếng Việt)", "id": "Indonesian (Bahasa Indonesia)",
    "ms": "Malay (Bahasa Melayu)", "tr": "Turkish (Türkçe)",
    "pl": "Polish (Polski)", "uk": "Ukrainian (Українська)",
    "he": "Hebrew (עברית)", "hi": "Hindi (हिन्दी)",
    "sv": "Swedish (Svenska)", "nb": "Norwegian Bokmål (Norsk Bokmål)",
    "nn": "Norwegian Nynorsk (Norsk Nynorsk)", "da": "Danish (Dansk)",
    "fi": "Finnish (Suomi)", "is": "Icelandic (Íslenska)",
    "bn": "Bengali (বাংলা)", "ur": "Urdu (اردু)", "mr": "Marathi (मराठी)",
    "te": "Telugu (తెలుగు)", "ta": "Tamil (தமிழ்)", "pa": "Punjabi (ਪੰਜਾਬੀ)",
    "fa": "Persian (فارسی)", "tl": "Tagalog (Tagalog)", "sw": "Swahili (Kiswahili)",
    "ro": "Romanian (Română)", "cs": "Czech (Čeština)", "hu": "Hungarian (Magyar)",
    "el": "Greek (Ελληνικά)", "ca": "Catalan (Català)", "hr": "Croatian (Hrvatski)",
    "sr": "Serbian (Српски)",
}

_LETTER_PATTERN = re.compile(r"[^\W\d_]", re.UNICODE)
_MIN_DETECT_CHARS = 1
_DEFAULT_MIN_CONFIDENCE = 0.5
# Tokens containing a digit (e.g. "N65i", "GT3", "v2", "65"). These are model
# numbers / version codes, not natural language — lingua is unreliable on them
# and they must not anchor language detection for short brand-only inputs.
_MODEL_TOKEN_RE = re.compile(r"\b[A-Za-z]*\d[A-Za-z\d]*\b")
# Minimum natural-language letters (after stripping model-number tokens) required
# to trust lingua on a Latin input. Below this, defer to prev_reply_lang.
_MIN_NATURAL_LETTERS = 8

# ── Script detection ────────────────────────────────────────────────────────
# Each tuple: (script_name, regex). Order matters — first match wins per char.
_SCRIPT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("HIRAGANA",  re.compile(r"[぀-ゟ]")),
    ("KATAKANA",  re.compile(r"[゠-ヿ]")),
    ("HANGUL",    re.compile(r"[가-힯]")),
    ("CJK",       re.compile(r"[一-鿿㐀-䶿豈-﫿]")),
    ("THAI",      re.compile(r"[฀-๿]")),
    ("ARABIC",    re.compile(r"[؀-ۿݐ-ݿ]")),
    ("HEBREW",    re.compile(r"[֐-׿]")),
    ("DEVANAGARI", re.compile(r"[ऀ-ॿ]")),
    ("BENGALI",   re.compile(r"[ঀ-৿]")),
    ("GURMUKHI",  re.compile(r"[਀-੿]")),  # Punjabi
    ("TAMIL",     re.compile(r"[஀-௿]")),
    ("TELUGU",    re.compile(r"[ఀ-౿]")),
    ("CYRILLIC",  re.compile(r"[Ѐ-ӿ]")),
    ("GREEK",     re.compile(r"[Ͱ-Ͽ]")),
    ("LATIN",     re.compile(r"[A-Za-zÀ-ɏḀ-ỿ]")),
)

_NON_LATIN_SCRIPT_RE = re.compile(
    r"[一-鿿"   # CJK Unified Ideographs (Chinese)
    r"぀-ヿ"    # Hiragana + Katakana (Japanese)
    r"가-힯"    # Hangul Syllables (Korean)
    r"Ѐ-ӿ"    # Cyrillic
    r"؀-ۿ"    # Arabic
    r"]"
)


@dataclass(frozen=True)
class LanguageSegment:
    """A contiguous run of one script with its detected language."""

    text: str
    lang: str
    confidence: float
    script: str
    letter_count: int


@dataclass(frozen=True)
class LanguageDetection:
    """Rich result of :func:`detect_language_detailed`."""

    lang: str                          # primary ISO 639-1 code (lowercase)
    confidence: float                  # primary segment confidence
    is_mixed: bool                     # 2+ segments resolved to different langs
    script: str                        # script of the dominant segment
    segments: tuple[LanguageSegment, ...] = field(default_factory=tuple)

    def __iter__(self):
        """Destructure as (lang, confidence) for backward-compat callers."""
        return iter((self.lang, self.confidence))


# ── Script helpers ──────────────────────────────────────────────────────────

def _script_of(ch: str) -> Optional[str]:
    for name, pat in _SCRIPT_PATTERNS:
        if pat.match(ch):
            return name
    return None


def _split_by_script(text: str) -> list[tuple[str, str]]:
    """Group consecutive same-script chars into (script, substring) runs.

    Non-letter chars (spaces, digits, punctuation) are attached to the
    preceding run so that "I want 这个!" stays together as Latin then CJK.
    Leading non-letters form their own "OTHER" run, which is skipped during
    detection but kept in the segment list for tracing.
    """
    if not text:
        return []
    runs: list[tuple[str, list[str]]] = []
    current_script: Optional[str] = None
    current_chars: list[str] = []
    for ch in text:
        s = _script_of(ch) if _LETTER_PATTERN.match(ch) else None
        if s is None:
            # Non-letter: attach to current run if any, else defer.
            if current_script is not None:
                current_chars.append(ch)
            else:
                # Leading non-letter run — emit as OTHER.
                if runs and runs[-1][0] == "OTHER":
                    runs[-1][1].append(ch)
                else:
                    runs.append(("OTHER", [ch]))
            continue
        if current_script != s:
            if current_script is not None:
                runs.append((current_script, current_chars))
            current_script = s
            current_chars = [ch]
        else:
            current_chars.append(ch)
    if current_script is not None:
        runs.append((current_script, current_chars))
    return [(s, "".join(cs)) for s, cs in runs]


# ── Public API ──────────────────────────────────────────────────────────────

def _too_short_or_numeric(text: str) -> bool:
    """Return True if text lacks enough alphabetic content to classify."""
    if not text or not text.strip():
        return True
    letters = _LETTER_PATTERN.findall(text)
    return len(letters) < _MIN_DETECT_CHARS


def detect_language_detailed(text: str) -> LanguageDetection:
    """Detect language with full segment breakdown.

    Splits text by Unicode script, detects each non-trivial segment with
    lingua, and aggregates by letter count. ``is_mixed`` is True when 2+
    segments resolve to different languages above a small confidence floor.

    Returns a ``LanguageDetection`` with ``lang="en"``, ``confidence=0.0``
    for empty/short/numeric input.
    """
    if not _LINGUA_AVAILABLE:
        # Fallback path — no mixed-language support, mirror legacy behavior.
        if _too_short_or_numeric(text):
            return LanguageDetection(
                lang="en", confidence=0.0, is_mixed=False,
                script="LATIN", segments=(),
            )
        if re.search(r"[一-鿿]", text):
            return LanguageDetection(
                lang="zh", confidence=0.7, is_mixed=False,
                script="CJK",
                segments=(LanguageSegment(text, "zh", 0.7, "CJK", len(text)),),
            )
        return LanguageDetection(
            lang="en", confidence=0.0, is_mixed=False,
            script="LATIN",
            segments=(LanguageSegment(text, "en", 0.0, "LATIN", len(text)),),
        )

    if _too_short_or_numeric(text):
        return LanguageDetection(
            lang="en", confidence=0.0, is_mixed=False,
            script="LATIN", segments=(),
        )

    runs = _split_by_script(text)
    segments: list[LanguageSegment] = []
    lang_letters: dict[str, int] = {}
    primary_seg: Optional[LanguageSegment] = None

    for script, sub in runs:
        if script == "OTHER":
            continue
        letters = _LETTER_PATTERN.findall(sub)
        if len(letters) < _MIN_DETECT_CHARS:
            continue
        try:
            values = _DETECTOR.compute_language_confidence_values(sub)
        except Exception as e:
            logger.warning("[lang.detect_language_detailed] detector failed: %s", e)
            continue
        if not values:
            continue
        top = values[0]
        code = top.language.iso_code_639_1.name.lower()
        conf = float(top.value)
        seg = LanguageSegment(
            text=sub, lang=code, confidence=conf,
            script=script, letter_count=len(letters),
        )
        segments.append(seg)
        # Only count letters toward the language if detection is meaningful.
        if conf > 0.0:
            lang_letters[code] = lang_letters.get(code, 0) + len(letters)
        if primary_seg is None or seg.letter_count > primary_seg.letter_count:
            primary_seg = seg

    if not segments or primary_seg is None:
        return LanguageDetection(
            lang="en", confidence=0.0, is_mixed=False,
            script="LATIN", segments=tuple(segments),
        )

    # Aggregate: pick language with the most detected letters across segments.
    primary_lang = max(lang_letters, key=lang_letters.get) if lang_letters else primary_seg.lang
    # Confidence reported is the max confidence observed for the primary lang.
    primary_conf = max(
        (s.confidence for s in segments if s.lang == primary_lang),
        default=primary_seg.confidence,
    )
    primary_script = next(
        (s.script for s in segments if s.lang == primary_lang),
        primary_seg.script,
    )

    distinct_langs = {s.lang for s in segments if s.confidence > 0.0}
    is_mixed = len(distinct_langs) > 1

    return LanguageDetection(
        lang=primary_lang,
        confidence=primary_conf,
        is_mixed=is_mixed,
        script=primary_script,
        segments=tuple(segments),
    )


def detect_language(text: str) -> Tuple[str, float]:
    """Detect the language of text (backward-compatible tuple API).

    Returns ``(iso_639_1_code_lowercase, confidence)``. Falls back to
    ``("en", 0.0)`` for empty/short/numeric input.
    """
    d = detect_language_detailed(text)
    return (d.lang, d.confidence)


def is_english(text: str, min_confidence: Optional[float] = None) -> bool:
    """Return True when text should be treated as English."""
    if _too_short_or_numeric(text):
        return True

    threshold = min_confidence if min_confidence is not None else _DEFAULT_MIN_CONFIDENCE
    code, confidence = detect_language(text)
    if code == "en" and confidence >= threshold:
        return True
    if confidence < threshold:
        return True
    return False


def is_ambiguous_language_input(text: str) -> bool:
    """Return True if the text is too short/generic to reliably determine language.

    Inputs are ambiguous when they:
      - are empty/whitespace, or
      - contain too few natural-language letters after stripping model-number
        tokens (e.g. "N65i", "GT3", "v2") — lingua is unreliable on short
        brand/model strings like "Navee N65i II" and should not override a
        previously established conversation language.
    Non-Latin scripts (CJK, Cyrillic, etc.) are never ambiguous here because
    lingua is reliable on them even for short inputs.
    """
    if not text or not text.strip():
        return True
    stripped = text.strip()
    if _NON_LATIN_SCRIPT_RE.search(stripped):
        return False
    natural_text = _MODEL_TOKEN_RE.sub(" ", stripped)
    letters = _LETTER_PATTERN.findall(natural_text)
    return len(letters) < _MIN_NATURAL_LETTERS
