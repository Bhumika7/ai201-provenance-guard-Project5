"""
Confidence scoring: combine the two independent signals into a single
calibrated confidence_score in [0, 1].

Definition used throughout this system: confidence_score is the system's
estimated probability that the submitted content is AI-generated.
    0.0  = very confident the content is human-written
    0.5  = maximum uncertainty (signals are neutral or contradict evenly)
    1.0  = very confident the content is AI-generated

Combination approach:
1. Weighted average of the two signal probabilities. The LLM signal is
   weighted higher (0.75) because it evaluates semantic/holistic
   coherence directly and was the stronger, more consistent predictor
   during calibration testing (see planning.md); the stylometric signal
   gets 0.25 and acts as a corroborating/moderating signal that pulls
   the combined score down when structural cues don't support a
   confident AI call (or up when they don't support a confident human
   call).
2. Disagreement dampening: if the two signals disagree sharply
   (|llm - stylometric| >= 0.45), we pull the combined score toward 0.5
   rather than trusting whichever signal happened to be more extreme.
   This is a deliberate false-positive guard: a human writer whose prose
   trips the stylometric heuristics (e.g. unusually uniform sentence
   length) but reads as clearly human to the LLM should NOT get flagged
   as confidently AI just because one signal spiked.
"""

LLM_WEIGHT = 0.75
STYLOMETRIC_WEIGHT = 0.25
DISAGREEMENT_THRESHOLD = 0.45
DAMPENING_FACTOR = 0.6  # how much of the deviation from 0.5 survives dampening


def combine_scores(llm_probability: float, stylometric_probability: float) -> dict:
    llm_probability = max(0.0, min(1.0, llm_probability))
    stylometric_probability = max(0.0, min(1.0, stylometric_probability))

    weighted = LLM_WEIGHT * llm_probability + STYLOMETRIC_WEIGHT * stylometric_probability
    disagreement = abs(llm_probability - stylometric_probability)

    dampened = disagreement > DISAGREEMENT_THRESHOLD
    if dampened:
        combined = 0.5 + (weighted - 0.5) * DAMPENING_FACTOR
    else:
        combined = weighted

    combined = max(0.0, min(1.0, combined))

    return {
        "confidence_score": round(combined, 3),
        "llm_score": round(llm_probability, 3),
        "stylometric_score": round(stylometric_probability, 3),
        "signal_disagreement": round(disagreement, 3),
        "dampened": dampened,
    }


if __name__ == "__main__":
    import json

    cases = [
        ("clearly_ai", 0.9, 0.467),
        ("clearly_human", 0.05, 0.024),
        ("borderline_formal_human", 0.55, 0.2),
        ("borderline_edited_ai", 0.6, 0.165),
        ("strong_disagreement", 0.9, 0.05),
    ]
    for name, llm, stylo in cases:
        print(name, json.dumps(combine_scores(llm, stylo)))
