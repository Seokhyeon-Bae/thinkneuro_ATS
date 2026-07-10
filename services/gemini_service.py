"""
Illustrative: how we ask Google Gemini for a qualitative read on an applicant's
essays.

This module is kept as a reference for the prompt/API shape only. It is NOT wired
into the routing flow in this public version — main.py files every submission into
Google Sheets without calling this. How ThinkNeuro turns any model output into an
admissions decision is deliberately not part of this repository.

The API key is read from the GEMINI_API_KEY environment variable; nothing is
hard-coded. See .env.example.
"""

import json
import logging
import os

from google import genai
from google.genai import types

logger = logging.getLogger("ats.gemini")

ESSAY_MAX = 25

_SYSTEM_INSTRUCTION = (
    "You are an admission advisor for a high school research program. "
    "You will read a high schooler's (or early undergrad's) essays and evaluate them. "
    "Evaluate based on: effort, readiness, passion, and honesty. "
    "Do NOT score too strictly — most applicants are high school students or undergrads "
    "with only a few experiences. Be encouraging but honest. "
    "Also flag clearly bogus submissions — gibberish, spam, lorem ipsum, copy-pasted "
    "unrelated text, or essays with no genuine attempt to answer the prompt. A short "
    "or unpolished but genuine essay is NOT bogus. "
    "Respond ONLY with valid JSON — no prose, no markdown fences."
)

_EVAL_TEMPLATE = """Evaluate the applicant's essays and return a JSON score.

## Scoring Guide (0–{essay_max} points total)
- Effort: Is the essay substantive and thoughtful, or rushed and generic?
- Readiness: Do they show awareness of what research entails?
- Passion: Is there genuine enthusiasm and curiosity?
- Honesty: Does it feel authentic rather than performative?

Be lenient — these are mostly high schoolers or early undergrads with limited experience.

## Applicant
Name: {name}
Institution: {institution}
GPA: {gpa}
Relevant Coursework: {coursework}

### Essay 1 — Motivation
{essay_motivation}

### Essay 2 — Career Goals
{essay_career}

### Essay 3 — Research Interest (optional, may be blank)
{essay_research}

## Required JSON Response
{{
  "essay_score": <integer 0–{essay_max}>,
  "essay_rationale": "<1–2 sentence explanation>",
  "is_bogus": <true if gibberish/spam/off-topic/no genuine attempt, else false>
}}"""


class GeminiService:
    def __init__(self):
        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            logger.warning("GEMINI_API_KEY not set — essay review disabled")
            self._client = None
        else:
            self._client = genai.Client(api_key=api_key)

    def build_prompt(self, applicant: dict) -> str:
        """Render the essay-review prompt for an applicant payload."""
        essay_research = applicant.get("essay_research", "") or ""
        return _EVAL_TEMPLATE.format(
            essay_max=ESSAY_MAX,
            name=f"{applicant.get('first_name', '')} {applicant.get('last_name', '')}".strip(),
            institution=applicant.get("institution", "N/A"),
            gpa=applicant.get("gpa", "N/A"),
            coursework=applicant.get("relevant_coursework", "N/A"),
            essay_motivation=applicant.get("essay_motivation", "[Not provided]"),
            essay_career=applicant.get("essay_career", "[Not provided]"),
            essay_research=essay_research if essay_research.strip() else "[Not submitted]",
        )

    async def review(self, applicant: dict) -> dict:
        """Return Gemini's raw JSON read of the essays (illustrative)."""
        if self._client is None:
            return {"error": "GEMINI_API_KEY not configured"}
        try:
            response = await self._client.aio.models.generate_content(
                model="gemini-2.0-flash",
                contents=self.build_prompt(applicant),
                config=types.GenerateContentConfig(
                    system_instruction=_SYSTEM_INSTRUCTION,
                    temperature=0.2,
                    response_mime_type="application/json",
                ),
            )
            return json.loads(response.text)
        except Exception as exc:
            logger.error("Gemini essay review failed: %s", exc)
            return {"error": str(exc)}
