"""
Signal 2: Stylometric heuristics.

Pure-Python, no external dependencies. Measures structural/statistical
properties of the text that tend to differ between human and AI writing:

1. Sentence-length variance (coefficient of variation) - AI text tends to
   produce more uniformly-length sentences; human writing is "burstier"
   (mixes short fragments with long, winding sentences).
2. Type-token ratio (lexical diversity) - ratio of unique words to total
   words. Repetitive phrasing / hedge-heavy writing scores lower.
3. Filler/hedge-phrase density - frequency of stock transition phrases
   ("furthermore", "it is important to note", ...) that LLMs overuse.

Each metric is mapped to a 0-1 "AI-likelihood" component, then combined
into a single stylometric_score. All thresholds below were hand-tuned
against the four calibration inputs in planning.md, not learned from a
labeled dataset - see README "Known limitations" for what that means in
practice.
"""

import math
import re

FILLER_PHRASES = [
    "it is important to note",
    "it's important to note",
    "it is worth noting",
    "furthermore",
    "moreover",
    "in conclusion",
    "additionally",
    "on the other hand",
    "that being said",
    "in today's world",
    "in today's society",
    "plays a crucial role",
    "plays a vital role",
    "in summary",
    "overall,",
    "as a result,",
    "in essence",
    "it is essential to",
    "underscore",
    "delve into",
    "navigate",
    "landscape",
    "tapestry",
    "in the realm of",
]


def _split_sentences(text: str):
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    return [s for s in sentences if s.strip()]


def _words(text: str):
    return re.findall(r"[A-Za-z']+", text.lower())


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def sentence_length_cv(text: str):
    """Coefficient of variation of sentence lengths (in words). Returns
    (cv, num_sentences). Low CV = uniform sentence lengths (AI-like)."""
    sentences = _split_sentences(text)
    lengths = [len(_words(s)) for s in sentences if _words(s)]
    if len(lengths) < 3:
        return None, len(lengths)
    mean = sum(lengths) / len(lengths)
    if mean == 0:
        return None, len(lengths)
    variance = sum((l - mean) ** 2 for l in lengths) / len(lengths)
    std = math.sqrt(variance)
    return std / mean, len(lengths)


def type_token_ratio(words):
    if not words:
        return None
    return len(set(words)) / len(words)


def filler_phrase_density(text: str, num_words: int):
    if num_words == 0:
        return 0.0
    t = text.lower()
    count = sum(t.count(p) for p in FILLER_PHRASES)
    return (count / num_words) * 100  # hits per 100 words


def stylometric_signal(text: str) -> dict:
    words = _words(text)
    num_words = len(words)

    cv, num_sentences = sentence_length_cv(text)
    ttr = type_token_ratio(words)
    filler_density = filler_phrase_density(text, num_words)

    # --- Component 1: sentence-length uniformity ---
    # cv=0.0 (perfectly uniform) -> 1.0 AI-like; cv>=0.65 (highly variable) -> 0.0
    if cv is None:
        cv_component = 0.5  # not enough sentences to judge; stay neutral
    else:
        cv_component = _clamp(1 - (cv / 0.65))

    # --- Component 2: lexical diversity ---
    # ttr<=0.40 (repetitive) -> 1.0 AI-like; ttr>=0.75 (diverse) -> 0.0
    if ttr is None:
        ttr_component = 0.5
    else:
        ttr_component = _clamp(1 - ((ttr - 0.40) / 0.35))

    # --- Component 3: filler/hedge-phrase density ---
    # 3+ stock phrases per 100 words -> 1.0 AI-like; 0 -> 0.0
    filler_component = _clamp(filler_density / 3.0)

    ai_probability = round(
        0.40 * cv_component + 0.30 * ttr_component + 0.30 * filler_component, 3
    )

    return {
        "ai_probability": ai_probability,
        "num_words": num_words,
        "num_sentences": num_sentences,
        "sentence_length_cv": round(cv, 3) if cv is not None else None,
        "type_token_ratio": round(ttr, 3) if ttr is not None else None,
        "filler_phrase_density_per_100_words": round(filler_density, 3),
        "components": {
            "sentence_uniformity": round(cv_component, 3),
            "lexical_diversity": round(ttr_component, 3),
            "filler_phrases": round(filler_component, 3),
        },
    }


if __name__ == "__main__":
    import json

    samples = {
        "clearly_ai": (
            "Artificial intelligence represents a transformative paradigm shift in modern "
            "society. It is important to note that while the benefits of AI are numerous, "
            "it is equally essential to consider the ethical implications. Furthermore, "
            "stakeholders across various sectors must collaborate to ensure responsible "
            "deployment."
        ),
        "clearly_human": (
            "ok so i finally tried that new ramen place downtown and honestly? "
            "underwhelming. the broth was fine but they put WAY too much sodium in it and "
            "i was thirsty for like three hours after. my friend got the spicy version and "
            "said it was better. probably won't go back unless someone drags me there"
        ),
        "borderline_formal_human": (
            "The relationship between monetary policy and asset price inflation has been "
            "extensively studied in the literature. Central banks face a fundamental tension "
            "between their mandate for price stability and the unintended consequences of "
            "prolonged low interest rates on equity and real estate valuations."
        ),
        "borderline_edited_ai": (
            "I've been thinking a lot about remote work lately. There are genuine tradeoffs "
            "— flexibility and no commute on one side, isolation and blurred work-life "
            "boundaries on the other. Studies show productivity varies widely by individual "
            "and role type."
        ),
    }
    for name, txt in samples.items():
        print(name, json.dumps(stylometric_signal(txt), indent=2))
