"""
Provenance Guard - Flask API.

Endpoints:
  POST /submit  - submit text for attribution analysis
  POST /appeal  - contest a classification
  GET  /log     - view recent structured audit log entries

Run with:
  python app.py
"""

import os
import uuid
from datetime import datetime, timezone

from dotenv import load_dotenv
from flask import Flask, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

import storage
from labels import classify, label_text
from llm_signal import llm_signal
from scoring import combine_scores
from stylometry import stylometric_signal

load_dotenv()
storage.init_db()

app = Flask(__name__)

# See README "Rate limiting" for the reasoning behind these specific numbers.
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri="memory://",
)

MIN_TEXT_LENGTH = 20
MAX_TEXT_LENGTH = 20000


@app.route("/submit", methods=["POST"])
@limiter.limit("10 per minute;100 per day")
def submit():
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    creator_id = data.get("creator_id") or "anonymous"

    if not text:
        return jsonify({"error": "text field is required"}), 400
    if len(text) < MIN_TEXT_LENGTH:
        return (
            jsonify(
                {
                    "error": f"text must be at least {MIN_TEXT_LENGTH} characters "
                    "for a reliable analysis"
                }
            ),
            400,
        )
    if len(text) > MAX_TEXT_LENGTH:
        return (
            jsonify({"error": f"text exceeds max length of {MAX_TEXT_LENGTH} characters"}),
            400,
        )

    content_id = str(uuid.uuid4())
    timestamp = datetime.now(timezone.utc).isoformat()

    llm_result = llm_signal(text)
    stylo_result = stylometric_signal(text)

    combined = combine_scores(llm_result["ai_probability"], stylo_result["ai_probability"])
    attribution = classify(combined["confidence_score"])
    label = label_text(attribution, combined["confidence_score"])

    record = {
        "content_id": content_id,
        "creator_id": creator_id,
        "text": text,
        "timestamp": timestamp,
        "llm_score": combined["llm_score"],
        "stylometric_score": combined["stylometric_score"],
        "confidence_score": combined["confidence_score"],
        "attribution": attribution,
        "label": label,
        "status": "classified",
    }
    storage.save_submission(record)

    audit_entry = {
        "content_id": content_id,
        "creator_id": creator_id,
        "timestamp": timestamp,
        "attribution": attribution,
        "confidence_score": combined["confidence_score"],
        "llm_score": combined["llm_score"],
        "stylometric_score": combined["stylometric_score"],
        "signal_disagreement": combined["signal_disagreement"],
        "dampened": combined["dampened"],
        "llm_reasoning": llm_result.get("reasoning"),
        "llm_source": llm_result.get("source"),
        "stylometric_details": stylo_result,
        "status": "classified",
    }
    storage.log_event(content_id, "classification", audit_entry)

    return (
        jsonify(
            {
                "content_id": content_id,
                "attribution": attribution,
                "confidence_score": combined["confidence_score"],
                "label": label,
                "signals": {
                    "llm_score": combined["llm_score"],
                    "stylometric_score": combined["stylometric_score"],
                },
                "status": "classified",
            }
        ),
        200,
    )


@app.route("/appeal", methods=["POST"])
def appeal():
    data = request.get_json(silent=True) or {}
    content_id = data.get("content_id")
    reasoning = (data.get("creator_reasoning") or "").strip()

    if not content_id:
        return jsonify({"error": "content_id is required"}), 400
    if not reasoning:
        return jsonify({"error": "creator_reasoning is required"}), 400

    submission = storage.get_submission(content_id)
    if not submission:
        return jsonify({"error": "content_id not found"}), 404

    timestamp = datetime.now(timezone.utc).isoformat()
    storage.update_appeal(content_id, reasoning, timestamp)

    audit_entry = {
        "content_id": content_id,
        "creator_id": submission["creator_id"],
        "timestamp": timestamp,
        "original_attribution": submission["attribution"],
        "original_confidence_score": submission["confidence_score"],
        "appeal_reasoning": reasoning,
        "status": "under_review",
    }
    storage.log_event(content_id, "appeal", audit_entry)

    return (
        jsonify(
            {
                "content_id": content_id,
                "status": "under_review",
                "message": "Your appeal has been received and logged. A human "
                "reviewer will examine this classification.",
            }
        ),
        200,
    )


@app.route("/log", methods=["GET"])
def get_log():
    limit = request.args.get("limit", default=20, type=int)
    entries = storage.get_recent_log(limit=limit)
    return jsonify({"entries": entries}), 200


@app.errorhandler(429)
def ratelimit_handler(e):
    return jsonify({"error": "rate limit exceeded", "detail": str(e.description)}), 429


if __name__ == "__main__":
    app.run(debug=True, port=5000)
