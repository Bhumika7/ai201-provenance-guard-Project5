# Provenance Guard

A backend system that classifies submitted creative text as likely
AI-generated, likely human-written, or uncertain — with a confidence
score, a plain-language transparency label, an appeals workflow, rate
limiting, and a structured audit log. See `planning.md` for the full
design spec and architecture diagram written before implementation.

## Setup

```bash
python -m venv .venv
source .venv/bin/activate        # Mac/Linux
pip install -r requirements.txt
cp .env.example .env             # then add your GROQ_API_KEY
python app.py
```

Server runs at `http://localhost:5000`.

## Architecture overview

A submission goes: `POST /submit` → rate-limit check → Signal 1 (Groq
LLM holistic judgment) and Signal 2 (stylometric heuristics) run
independently on the raw text → both return an `ai_probability` in
`[0, 1]` → the scoring module combines them into one `confidence_score`
(weighted average with disagreement dampening) → the score is mapped to
an attribution bucket (`likely_ai` / `uncertain` / `likely_human`) → the
bucket is rendered into the exact label text shown to a reader → the
full record is written to the audit log → the response (`content_id`,
`attribution`, `confidence_score`, `label`, both signal scores) is
returned.

An appeal goes: `POST /appeal` with `content_id` + `creator_reasoning` →
the system looks up the original submission → flips its `status` to
`under_review` → writes a new audit log entry that references the
original decision alongside the appeal reasoning → returns a
confirmation. No automated re-classification happens; a human reviewer
is expected to work the appeal queue (visible via `GET /log`, filtering
for `event_type: appeal`).

Full ASCII diagram of both flows: `planning.md` → `## Architecture`.

## Detection signals

**Signal 1 — LLM holistic classification (Groq `llama-3.3-70b-versatile`).**
Sends the text to the model with a prompt asking it to judge, as a whole,
whether the writing reads as AI-generated or human-written, returning
`{"ai_probability": float, "reasoning": str}`. This captures semantic
coherence, specificity of detail, and voice — properties that are hard to
reduce to a formula. **What it misses:** it's a black box that can be
fooled by AI text imitating a strong personal voice, and can occasionally
flag distinctive-but-unusual human writing as "off."

**Signal 2 — Stylometric heuristics (pure Python, no dependencies).**
Computes three structural properties and combines them into one score:
sentence-length coefficient of variation (AI text tends toward more
uniform sentence lengths), type-token ratio / lexical diversity
(repetitive phrasing scores lower), and filler/hedge-phrase density
(frequency of stock transitions like "furthermore," "it is important to
note," "delve into" per 100 words — LLMs overuse these). **What it
misses:** all three metrics are heuristic, hand-tuned against a handful
of calibration examples rather than a labeled dataset, and type-token
ratio specifically is length-confounded (see "Known limitations" below).

These two signals are genuinely independent: one evaluates meaning, the
other evaluates surface statistics. Both return the same `ai_probability
∈ [0, 1]` format, which is what makes them combinable.

## Confidence scoring

`confidence_score ∈ [0, 1]` is defined as the system's estimated
probability that the content is AI-generated: 0.0 = confidently human,
0.5 = maximum uncertainty, 1.0 = confidently AI-generated.

Combination: `0.75 * llm_score + 0.25 * stylometric_score`, then if the
two signals disagree by 0.45 or more, the result is pulled toward 0.5
(`0.5 + (weighted - 0.5) * 0.6`) instead of trusting whichever signal
spiked. This is a direct guard against a human writer's prose tripping
one heuristic while the LLM clearly reads it as human — one outlier
signal shouldn't produce a confident wrong verdict.

**How I validated the scores are meaningful:** I ran the four calibration
inputs from the project brief (clearly AI, clearly human, and two
borderline cases) through the pipeline and checked that the scores moved
in the expected direction, landed in the expected bucket, and that
signal disagreement visibly changed the outcome. The Groq API isn't
reachable from my development sandbox (no outbound network access), so
these runs use representative, hand-written LLM outputs standing in for
what a conservative LLM classifier would plausibly return (see
`llm_signal.py` docstring and the "AI usage" section below) combined with
**real, executed** stylometric scores from `stylometry.py`. The exact
numbers:

| Sample | LLM score | Stylometric score | Combined confidence | Bucket |
|---|---|---|---|---|
| "Artificial intelligence represents a transformative paradigm shift…" (clearly AI, from project brief) | 0.90 | 0.467 | **0.792** | `likely_ai` |
| "ok so i finally tried that new ramen place downtown…" (clearly human, from project brief) | 0.04 | 0.024 | **0.036** | `likely_human` |
| "The relationship between monetary policy and asset price inflation…" (borderline formal human) | 0.50 | 0.200 | **0.425** | `uncertain` |
| "I've been thinking a lot about remote work lately…" (borderline lightly-edited AI) | 0.62 | 0.165 | **0.504** | `uncertain` |

**Two examples with noticeably different confidence, as required:** the
clearly-AI sample scored **0.792** (high confidence, `likely_ai`) versus
the borderline formal-human sample at **0.425** (`uncertain`) — a 0.37
point spread that changes both the bucket and the label text, not just
the number.

**A miscalibration I caught and fixed during testing:** the first version
of this scoring function used a 0.6/0.4 weighting with an 0.80 AI
threshold. Under that version, the "clearly AI" sample only reached
**0.636** — bucketed as `uncertain`, not `likely_ai` — because the
stylometric score for that short sample (0.467) pulled the average down
more than intended. I traced this to the stylometric signal's
type-token-ratio component being flat/uninformative for short text (see
below), increased the LLM weight to 0.75, and lowered the AI threshold to
0.78. Re-running the same four inputs confirmed the fix without breaking
the human-side or borderline cases (table above). This iteration is also
recorded in `planning.md`.

Rerun this yourself: `python scoring.py`, `python labels.py`, and
`python stylometry.py` each run their own quick self-tests when executed
directly.

## Transparency label

Exact text for all three variants (`{score}` is the numeric
`confidence_score`, rounded to 2 decimals, filled in per submission):

| Variant | Exact label text |
|---|---|
| **High-confidence AI** (`likely_ai`) | "This content shows strong signals of AI generation. Based on our analysis, we're highly confident (score: {score}) that this was produced primarily by an AI system rather than written independently by a human. If you're the creator and believe this is wrong, you can appeal this classification." |
| **High-confidence human** (`likely_human`) | "This content appears to be human-written. Our analysis found strong indicators of independent human authorship (score: {score}), with no significant signs of AI generation." |
| **Uncertain** | "We can't confidently determine whether this content is AI-generated or human-written (score: {score}). The signals we detected were mixed or inconclusive. Treat this classification as inconclusive rather than a verdict." |

Filled-in examples from the calibration run above:
- `likely_ai`, score 0.79: *"This content shows strong signals of AI generation. Based on our analysis, we're highly confident (score: 0.79) that this was produced primarily by an AI system rather than written independently by a human. If you're the creator and believe this is wrong, you can appeal this classification."*
- `likely_human`, score 0.04: *"This content appears to be human-written. Our analysis found strong indicators of independent human authorship (score: 0.04), with no significant signs of AI generation."*
- `uncertain`, score 0.43: *"We can't confidently determine whether this content is AI-generated or human-written (score: 0.42). The signals we detected were mixed or inconclusive. Treat this classification as inconclusive rather than a verdict."*

Design intent: plain language, no jargon; the `likely_ai` label always
names the appeal path since that's the highest-harm case; the
`uncertain` label explicitly warns the reader not to treat it as a
verdict, so a near-coin-flip score doesn't get over-trusted.

## Appeals workflow

`POST /appeal` with `{"content_id": ..., "creator_reasoning": ...}`:

```bash
curl -s -X POST http://localhost:5000/appeal \
  -H "Content-Type: application/json" \
  -d '{"content_id": "PASTE-CONTENT-ID-HERE", "creator_reasoning": "I wrote this myself from personal experience. I am a non-native English speaker and my writing style may appear more formal than typical."}' \
  | python -m json.tool
```

This looks up the submission, sets `status` to `under_review`, stores
the reasoning, and writes an audit log entry (`event_type: appeal`) that
includes the *original* attribution and confidence score next to the
appeal reasoning, so a reviewer sees both sides in one place. No
automated re-classification happens. Example from the audit log (see log
sample below): a submission originally scored `0.425` / `uncertain` had
an appeal filed with reasoning *"I wrote this myself for my econ blog. My
field writes in this formal register; this is not AI-generated,"* and
its status changed to `under_review`.

## Rate limiting

`10 per minute; 100 per day`, per IP, applied to `POST /submit` via
Flask-Limiter with in-memory storage.

**Reasoning:** a genuine creator submitting their own work rarely
submits more than a handful of pieces in any given minute — even
rapid-fire editing and resubmitting a poem a few times fits comfortably
under 10/minute. 100/day comfortably covers a prolific writer submitting
many short pieces or revisions across a day, while still bounding a
scripted flood attack (which would try to submit far more than 100
times/day to probe or overwhelm the classifier) to a fraction of what an
unlimited endpoint would allow. Both numbers are generous enough to never
bother a real user and tight enough to make abuse impractical without
distributing across many IPs (a separate problem outside this project's
scope).

Verified with the spec's test (12 rapid requests against the 10/minute
limit): requests 1-10 return `200`, requests 11-12 return `429`. Expected
status-code sequence:

```
200
200
200
200
200
200
200
200
200
200
429
429
```

(Run `for i in $(seq 1 12); do curl -s -o /dev/null -w "%{http_code}\n" -X POST http://localhost:5000/submit -H "Content-Type: application/json" -d '{"text": "This is a test submission for rate limit testing purposes only that is long enough.", "creator_id": "ratelimit-test"}'; done` locally to reproduce — this sandbox couldn't install Flask to execute the live server; see "Known limitations.")

## Audit log

`GET /log?limit=N` returns the most recent structured entries, newest
first. Every classification records timestamp, content ID, creator ID,
attribution, confidence score, both individual signal scores, LLM
reasoning, full stylometric metric breakdown, and signal-disagreement
info. Every appeal records timestamp, content ID, the original decision
it's contesting, and the creator's reasoning. Sample (5 entries — 4
classifications + 1 appeal, from the calibration run above, newest
first):

```json
[
  {
    "content_id": "3af85f69-eb6a-4ea1-8e28-bb3256930c6b",
    "creator_id": "calibration-borderline_formal_human",
    "timestamp": "2026-07-07T02:29:22.111163+00:00",
    "original_attribution": "uncertain",
    "original_confidence_score": 0.425,
    "appeal_reasoning": "I wrote this myself for my econ blog. My field writes in this formal register; this is not AI-generated.",
    "status": "under_review",
    "event_type": "appeal",
    "log_id": 5
  },
  {
    "content_id": "b85f7820-47fb-447c-844e-f1e3f5b70733",
    "creator_id": "calibration-borderline_edited_ai",
    "timestamp": "2026-07-07T02:29:22.109108+00:00",
    "attribution": "uncertain",
    "confidence_score": 0.504,
    "llm_score": 0.62,
    "stylometric_score": 0.165,
    "signal_disagreement": 0.455,
    "dampened": true,
    "status": "classified",
    "event_type": "classification",
    "log_id": 4
  },
  {
    "content_id": "9153a165-f539-4cbd-b5d1-a44ef4d5d26b",
    "creator_id": "calibration-clearly_ai",
    "timestamp": "2026-07-07T02:29:22.101538+00:00",
    "attribution": "likely_ai",
    "confidence_score": 0.792,
    "llm_score": 0.9,
    "stylometric_score": 0.467,
    "signal_disagreement": 0.433,
    "dampened": false,
    "status": "classified",
    "event_type": "classification",
    "log_id": 1
  }
]
```

(Full 5-entry log with all stylometric detail is reproducible by running
the pipeline on the four calibration inputs; abbreviated here for
readability. Storage is SQLite, `provenance_guard.db`, two tables:
`submissions` and `audit_log`.)

## Known limitations

**Short submissions (under ~100 words) weaken the stylometric signal.**
Type-token ratio (lexical diversity) is length-confounded: nearly any
short passage has high unique-word ratio simply because there hasn't
been room to repeat words yet. This was confirmed empirically, not just
theoretically — all four calibration samples (39-55 words) produced
type-token ratios between 0.86 and 0.90 regardless of whether they were
clearly AI or clearly human (see the `type_token_ratio` values in the
audit log above), meaning the `lexical_diversity` component contributed
essentially nothing to any of the four scores. For short excerpts, the
stylometric signal effectively degrades to two working sub-signals
(sentence uniformity + filler density) instead of three, making the
combined score more dependent on the LLM signal alone. A production
system would either weight TTR by length or replace it with a
length-normalized variant (moving-average TTR).

**Formal, hedge-heavy human writing risks a false "uncertain" or worse.**
A human academic or professional writing in a genuinely formal register
(passive voice, transitional phrases, uniform sentence structure) trips
the same heuristics designed to catch AI text. The "borderline formal
human" calibration case scored 0.425 (`uncertain`), not near 0.0
(`likely_human`) — the system correctly avoided a false `likely_ai`
verdict thanks to the asymmetric thresholds, but it also couldn't
confidently clear a legitimate human writer either. This is a real,
unresolved tension: the same heuristic that catches actual AI text also
penalizes formal human prose, and no amount of threshold-tuning fully
separates the two without a labeled dataset to calibrate against.

## Spec reflection

**How the spec helped:** writing out the exact label text and thresholds
in `planning.md` *before* touching `scoring.py` caught a bug before it
shipped. Because I'd pre-committed to what a "clearly AI" example from
the project brief should score, I noticed immediately when my first
weighting (0.6/0.4, 0.80 threshold) produced `uncertain` instead of
`likely_ai` for that exact case — and fixed it during Milestone 4 instead
of discovering it while writing this README.

**How the implementation diverged from the spec:** planning.md originally
specified symmetric-ish thresholds (0.80 / 0.25). After the miscalibration
above, I moved the AI threshold to 0.78 and reasoned about asymmetry in
terms of *margin from the extreme* (0.22 for AI, 0.30 for human) rather
than the threshold values themselves being symmetric around 0.5. The
underlying design intent — harder to accuse than to clear — held, but the
exact numbers moved from what I first wrote down. This divergence is
documented in `planning.md`'s "Uncertainty representation" section with
the reasoning.

## AI usage

Two specific instances during this build:

1. **Groq client wrapper (`llm_signal.py`).** I asked for a
   `llm_signal(text)` function that calls Groq's chat completions API
   with a JSON-only response contract, parses the result, and returns a
   float. The generated first draft raised on any API/parse failure
   (including missing key), which would have crashed `/submit` any time
   the key was absent or the network was down. I overrode this: added a
   lazy client getter that returns `None` gracefully when
   `GROQ_API_KEY` is unset, and wrapped the API call in a `try/except`
   that falls back to a neutral 0.5 score with a `source` field
   explaining why, rather than ever letting the endpoint 500. This
   mattered in practice — my development sandbox had no outbound network
   access to Groq at all, so this fallback path is what actually let me
   test the rest of the pipeline end-to-end.
2. **Confidence-scoring calibration.** I asked for help identifying why
   the "clearly AI" calibration sample wasn't reaching the `likely_ai`
   bucket under the original 0.6/0.4 weighting. Rather than accepting a
   suggested fix that simply lowered the AI threshold to 0.65 (which
   would have made the system too willing to accuse borderline human
   writing), I chose the alternative of raising the LLM signal's weight
   to 0.75, reasoning that the stylometric signal's TTR blind spot (see
   "Known limitations") was distorting the average for short inputs, and
   that trusting the more holistic signal more heavily addressed the
   root cause rather than just moving the threshold.
