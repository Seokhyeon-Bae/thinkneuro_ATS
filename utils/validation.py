"""
Validates and maps incoming webhook JSON to internal field names.
The exact JSON shape will be confirmed later; this schema is a placeholder
that accepts fields by their internal names directly.
"""

import re
from typing import Any

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Fields that must be present and non-empty for all applicants.
_REQUIRED_NORMAL = ["first_name", "last_name", "email", "institution", "gpa"]
_REQUIRED_HIRING = ["first_name", "last_name", "email", "institution", "gpa", "resume_url"]


def validate_normal(payload: dict) -> tuple[dict, list[str]]:
    """
    Validates a normal ATS webhook payload.
    Returns (applicant_dict, errors).
    """
    return _validate(payload, _REQUIRED_NORMAL)


def validate_hiring(payload: dict) -> tuple[dict, list[str]]:
    """
    Validates a hiring (CS) ATS webhook payload.
    Returns (applicant_dict, errors).
    """
    return _validate(payload, _REQUIRED_HIRING)


def _validate(payload: dict, required_fields: list[str]) -> tuple[dict, list[str]]:
    errors: list[str] = []
    applicant: dict[str, Any] = {k: _clean(v) for k, v in payload.items()}

    for field in required_fields:
        if not applicant.get(field):
            errors.append(f"missing_required_field:{field}")

    # Email format check
    email = applicant.get("email", "")
    if email and not _EMAIL_RE.match(email):
        errors.append("invalid_email_format")

    return applicant, errors


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return value.strip()
    return value
