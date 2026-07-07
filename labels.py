"""
Transparency label generation.

Maps a confidence_score (P(AI-generated), 0-1) to one of three attribution
buckets and the exact user-facing label text for that bucket.

Thresholds are intentionally ASYMMETRIC to reflect that a false positive
(telling a reader a human's work is AI-generated) is worse than a false
negative on a creative-sharing platform. The margin required to reach
"likely_ai" (0.22, i.e. score >= 0.78) is tighter than the margin
required to reach "likely_human" (0.30, i.e. score <= 0.30) - it takes
stronger, more extreme evidence to accuse than to clear:
  - "likely_ai"    requires confidence_score >= 0.78
  - "likely_human" requires confidence_score <= 0.30
  - everything in between is "uncertain"

This means a 0.51 score and a 0.95 score land in visibly different
buckets with different label text, satisfying the requirement that
confidence differences translate into meaningfully different labels
rather than a binary flip at 0.5.
"""

AI_THRESHOLD = 0.78
HUMAN_THRESHOLD = 0.30

LABEL_TEMPLATES = {
    "likely_ai": (
        "This content shows strong signals of AI generation. Based on our analysis, "
        "we're highly confident (score: {score}) that this was produced primarily by "
        "an AI system rather than written independently by a human. If you're the "
        "creator and believe this is wrong, you can appeal this classification."
    ),
    "likely_human": (
        "This content appears to be human-written. Our analysis found strong "
        "indicators of independent human authorship (score: {score}), with no "
        "significant signs of AI generation."
    ),
    "uncertain": (
        "We can't confidently determine whether this content is AI-generated or "
        "human-written (score: {score}). The signals we detected were mixed or "
        "inconclusive. Treat this classification as inconclusive rather than a verdict."
    ),
}


def classify(confidence_score: float) -> str:
    if confidence_score >= AI_THRESHOLD:
        return "likely_ai"
    if confidence_score <= HUMAN_THRESHOLD:
        return "likely_human"
    return "uncertain"


def label_text(attribution: str, confidence_score: float) -> str:
    template = LABEL_TEMPLATES[attribution]
    return template.format(score=round(confidence_score, 2))


if __name__ == "__main__":
    for score in [0.02, 0.2, 0.25, 0.51, 0.6, 0.79, 0.8, 0.95]:
        attribution = classify(score)
        print(score, "->", attribution, "\n  ", label_text(attribution, score))
