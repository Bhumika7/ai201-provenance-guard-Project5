# Provenance Guard — Planning

## Architecture

### Narrative

A creator submits a piece of text to `POST /submit`. The request first
passes through Flask-Limiter's rate check. If it clears, the raw text is
sent to two independent detection signals in parallel logic (run
sequentially in code, but they don't depend on each other): the **LLM
signal** asks Groq's `llama-3.3-70b-versatile` to holistically judge
whether the text reads as human or AI-written, returning a probability.
The **stylometric signal** computes three purely statistical properties
of the text (sentence-length uniformity, lexical diversity, filler-phrase
density) and combines them into its own probability. Both probabilities
feed into the **scoring module**, which weights and combines them into a
single `confidence_score`, dampening the result toward "uncertain" if the
two signals disagree sharply. That score is mapped to an `attribution`
bucket (`likely_ai` / `uncertain` / `likely_human`) and rendered into the
exact **transparency label** text the platform would show a reader. The
full record — both raw signal scores, the combined score, the label, and
a status of `classified` — is written to the **audit log** (SQLite)
before the response is returned to the caller.

If a creator disagrees with their classification, they call
`POST /appeal` with their `content_id` and reasoning. The system looks up
the original submission, flips its status to `under_review`, and writes
a second audit log entry recording the appeal alongside a reference to
the original decision. No automatic re-classification happens — a human
reviewer is expected to look at the appeal queue (in this project, the
queue is just "all audit log entries with `event_type: appeal`", visible
via `GET /log`).

### Diagram

```
                         ┌─────────────────────┐
                         │   POST /submit       │
                         │ { text, creator_id } │
                         └──────────┬───────────┘
                                    │
                                    ▼
                         ┌─────────────────────┐
                         │  Flask-Limiter check │
                         │ 10/min, 100/day / IP │
                         └──────────┬───────────┘
                             (429 if exceeded)
                                    │ ok
                                    ▼
                    raw text  ┌───────────────────────┐
              ┌───────────────┤   Signal 1: Groq LLM   │
              │               │  ai_probability (0-1)  │
              │               └───────────────────────┘
              │
              │      raw text  ┌───────────────────────────┐
              └────────────────┤ Signal 2: Stylometrics     │
                                │ sentence CV, TTR, fillers  │
                                │  -> ai_probability (0-1)   │
                                └──────────────┬─────────────┘
                                               │
                        llm_score, stylo_score │
                                               ▼
                                ┌─────────────────────────────┐
                                │  Confidence Scoring          │
                                │  weighted avg + disagreement │
                                │  dampening -> confidence_score│
                                └──────────────┬───────────────┘
                                               │ confidence_score
                                               ▼
                                ┌─────────────────────────────┐
                                │  Label Generation            │
                                │  score -> attribution bucket │
                                │  bucket -> label text        │
                                └──────────────┬───────────────┘
                                               │
                        content_id, attribution, confidence_score,
                        label, both signal scores, status="classified"
                                               │
                              ┌────────────────┴────────────────┐
                              ▼                                 ▼
                    ┌───────────────────┐            ┌────────────────────┐
                    │  Audit Log (write)│            │  JSON response to  │
                    │  SQLite audit_log │            │  the caller         │
                    └───────────────────┘            └────────────────────┘


                         ┌───────────────────────────────────┐
                         │  POST /appeal                     │
                         │  { content_id, creator_reasoning }│
                         └────────────────┬───────────────────┘
                                          │
                                          ▼
                         ┌───────────────────────────────────┐
                         │  Look up submission by content_id │
                         └────────────────┬───────────────────┘
                              found │             │ not found
                                    ▼             ▼
                    ┌─────────────────────┐   404 error
                    │ status -> under_review│
                    │ store appeal_reasoning│
                    └──────────┬─────────────┘
                               │
                               ▼
                    ┌─────────────────────┐        ┌─────────────────┐
                    │ Audit Log (write:    │        │  JSON response:  │
                    │ event_type=appeal,   │───────▶│  status =         │
                    │ links to content_id) │        │  under_review     │
                    └─────────────────────┘        └─────────────────┘


                         ┌───────────────────────────────────┐
                         │  GET /log?limit=N                 │
                         │  -> most recent audit_log rows,   │
                         │     both classification & appeal  │
                         │     events, newest first          │
                         └───────────────────────────────────┘
```

---

## 1. Detection signals

**Signal 1 — LLM holistic classification (Groq, `llama-3.3-70b-versatile`).**
Sends the submitted text to the model with a prompt asking it to judge,
holistically, whether the text reads as AI-generated or human-written,
and to return strict JSON: `{"ai_probability": float 0-1, "reasoning":
str}`. This captures semantic coherence, specificity of detail, and
"does this sound like a person with a point of view" — properties that
are hard to reduce to a formula. **Blind spot:** it's a black box that
can be fooled by AI text imitating a strong personal voice, and it can
occasionally flag distinctive-but-unusual human writing (heavy dialect,
experimental structure) as "off." Output: a float in `[0, 1]` where 1.0
means confidently AI-generated.

**Signal 2 — Stylometric heuristics (pure Python).** Computes three
statistical properties and combines them into one score:
- *Sentence-length coefficient of variation* — AI text tends to produce
  more uniformly-sized sentences; human writing is "burstier" (mixes
  short fragments and long run-ons). Low CV → higher AI-likelihood.
- *Type-token ratio (lexical diversity)* — ratio of unique words to
  total words. Repetitive, hedge-heavy phrasing scores lower.
- *Filler/hedge-phrase density* — frequency of stock transition phrases
  ("furthermore," "it is important to note," "delve into," "landscape")
  that LLMs overuse per 100 words.
Each metric maps to a 0-1 component; they're combined as a weighted
average (0.4 sentence-uniformity, 0.3 lexical diversity, 0.3 filler
density). **Blind spot:** type-token ratio is length-confounded — short
excerpts (under ~100 words) naturally show high TTR regardless of who
wrote them, so this component is close to uninformative for short
submissions (confirmed empirically during Milestone 4 testing — see
README "Known limitations"). The heuristic thresholds were hand-tuned
against four calibration examples, not fit to a labeled dataset, so they
will not generalize perfectly to unseen styles or non-English text.

**Output format:** both signals return an `ai_probability` float in
`[0, 1]`. This shared format is what makes them combinable in Milestone 4.

**Combination:** `scoring.py` computes a weighted average
(LLM weight 0.75, stylometric weight 0.25 — the LLM signal is weighted
higher because it evaluates meaning, not just surface statistics, and was
the more consistent predictor during calibration testing below), then
applies **disagreement dampening**: if the two signals differ by 0.45 or
more, the combined score is pulled toward 0.5 (`0.5 + (weighted -
0.5) * 0.6`) rather than trusting whichever signal happened to spike.
This is a direct response to the false-positive asymmetry problem (see
below).

*Calibration note:* the first version of this scoring function used a
0.6/0.4 weighting with an 0.80/0.25 label threshold, and it failed the
Milestone-4 sanity check — the "clearly AI" example from the project
brief only reached a combined score of 0.636 (bucketed as "uncertain,"
not "likely_ai"), because the stylometric score for that short sample
was only moderate (0.467). Increasing the LLM weight to 0.75 and
lowering the AI threshold slightly to 0.78 fixed this without breaking
the human-side or borderline cases — see the worked examples below.

## 2. Uncertainty representation

`confidence_score` is defined precisely as: **the system's estimated
probability that the submitted content is AI-generated**, on a
continuous 0-1 scale.
- `0.0` → very confident the content is human-written
- `0.5` → maximum uncertainty (signals are neutral or cancel out)
- `1.0` → very confident the content is AI-generated

Raw signal outputs are already probabilities in `[0, 1]`, so "calibration"
here means: (a) weighting the two signals sensibly, and (b) dampening the
combined score toward 0.5 when the signals disagree, rather than any
statistical calibration against ground truth (which would require a
labeled dataset we don't have — documented honestly as a limitation).

**Thresholds separating the three buckets are deliberately asymmetric:**
- `confidence_score >= 0.78` → **likely_ai** (tighter margin from the
  extreme — 0.22 — requires strong, largely-agreeing evidence)
- `confidence_score <= 0.30` → **likely_human** (looser margin — 0.30 —
  easier to clear a creator than to accuse one)
- everything else → **uncertain**

This means a `0.51` score and a `0.95` score land in visibly different
buckets with different label text (uncertain vs. likely_ai), satisfying
the requirement that confidence differences change the label — not just
a binary flip at 0.5.

## 3. Transparency label design

Exact text for the three variants (see README for the same text plus
live examples):

| Attribution | Label text |
|---|---|
| `likely_ai` | "This content shows strong signals of AI generation. Based on our analysis, we're highly confident (score: {score}) that this was produced primarily by an AI system rather than written independently by a human. If you're the creator and believe this is wrong, you can appeal this classification." |
| `likely_human` | "This content appears to be human-written. Our analysis found strong indicators of independent human authorship (score: {score}), with no significant signs of AI generation." |
| `uncertain` | "We can't confidently determine whether this content is AI-generated or human-written (score: {score}). The signals we detected were mixed or inconclusive. Treat this classification as inconclusive rather than a verdict." |

Design choices: plain language, no jargon ("signals," "score" instead of
"logits" or "probability distribution"); the `likely_ai` label always
mentions the appeal path since that's the highest-stakes, highest-harm
case; the `uncertain` label explicitly tells the reader not to treat it
as a verdict, to prevent over-trusting a coin-flip score.

## 4. Appeals workflow

- **Who:** any creator who has a `content_id` from a prior `/submit`
  call (in a real deployment this would be gated by creator auth; out of
  scope here).
- **What they provide:** `content_id` and `creator_reasoning` (free text
  explaining why they believe the classification is wrong).
- **What the system does:** looks up the submission by `content_id`
  (404 if not found), sets its `status` to `under_review`, stores the
  reasoning and appeal timestamp on the submission record, and writes a
  new audit log entry with `event_type: appeal` that includes the
  *original* attribution and confidence score alongside the appeal
  reasoning — so the reviewer sees both sides in one place.
- **What a human reviewer would see:** querying `GET /log` and filtering
  for `event_type: appeal` surfaces every open appeal with the original
  decision, the original confidence score, and the creator's reasoning,
  in reverse-chronological order. No automated re-classification happens.

## 5. Anticipated edge cases

1. **Short submissions (under ~100 words).** Type-token ratio is
   length-confounded — nearly any short passage has high lexical
   diversity simply because there hasn't been room to repeat words yet.
   Confirmed during testing: all four calibration samples (39-55 words)
   produced TTR between 0.86-0.90 regardless of whether they were
   "clearly AI" or "clearly human." For short excerpts, the stylometric
   signal effectively degrades to two working components (sentence
   uniformity + filler density) instead of three, making the combined
   score more dependent on the LLM signal alone.
2. **Formal, hedge-heavy human academic/technical writing.** A human
   economist or scientist writing in a genuinely formal register
   (passive voice, transitional phrases, uniform sentence structure) will
   trip the same stylometric heuristics designed to catch AI text. This
   is exactly the false-positive risk the disagreement-dampening logic
   and the asymmetric `likely_ai` threshold (0.80) are meant to guard
   against, but it's not eliminated — a "borderline_formal_human" test
   case scored 0.41 (uncertain), not 0.02 (likely_human), during testing.
3. **Non-English or code-mixed text.** The filler-phrase list and TTR
   assumptions are English-specific; the LLM signal is more
   language-robust but its calibration for non-English text is unknown
   and untested here.

## AI Tool Plan

**M3 (submission endpoint + first signal):** Provided the "Detection
signals" section above (signal 1 description) plus the architecture
diagram to generate the Flask app skeleton and the `llm_signal()`
function. Verified by calling `llm_signal()` directly with sample text
before wiring it into `/submit`, and by confirming it degrades to a
neutral 0.5 fallback (never a confident guess) when the API key or
network is unavailable — this was actually necessary in practice since
the sandbox used for development had no outbound network access.

**M4 (second signal + confidence scoring):** Provided "Detection signals"
+ "Uncertainty representation" sections + diagram to generate
`stylometric_signal()` and `combine_scores()`. Verified the generated
scoring function's thresholds matched the spec exactly (0.6/0.4 weights,
0.4 disagreement threshold, 0.6 dampening factor) by re-reading the code
against this document, then ran the four calibration inputs from the
project brief through `stylometry.py` directly and inspected whether
scores moved in the expected direction (they did: clearly_human=0.024,
clearly_ai=0.467, borderlines in between) before wiring anything into the
endpoint.

**M5 (production layer):** Provided "Transparency label design" +
"Appeals workflow" sections + diagram to generate `labels.py`'s
`classify()`/`label_text()` functions and the `/appeal` route. Verified
by running `labels.py` directly across the full 0.02-0.95 score range to
confirm all three label variants are reachable and the text matches this
document verbatim, then tracing an appeal by hand (submission →
`content_id` → `/appeal` with that ID → confirmed `status` flips to
`under_review` and a matching audit log entry appears via `/log`).
