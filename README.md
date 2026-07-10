# Applicant Tracking System (ATS) — public reference

**By Andrew Bae**

## About this repo

This project was originally built for internal use while I was working at ThinkNeuro (from my work account, andrew@thinkneuro.org). I'm publishing a cleaned-up, credential-free, de-branded version of it here under my personal account as a portfolio/reference project. No ThinkNeuro-specific data, branding, API keys, or credentials are included — all secrets must be supplied via your own `.env` file (see `.env.example`).

---

A sanitized excerpt of an applicant-intake service. It shows how I

1. **Receive applicant payloads** from our public intake websites over webhooks,
2. **Expose multiple endpoints** so different intake forms — each on its own
   website — route into the same backend, and
3. **Write every submission into a Google Sheet**, creating tabs and columns on
   demand from whatever fields the payload contains.

Applicant scoring/evaluation is intentionally **not** included here; that logic
lives in a private repository.

## Architecture

```
Intake website(s)  ──POST JSON──►  FastAPI service  ──►  Google Sheets
                                   (this repo)           (one tab per
   /webhook/normal ────────────────┐                     program + ED/RD/FinAid)
   /webhook/hiring ────────────────┘
```

- `main.py` — FastAPI app: the two webhook endpoints, payload intake (single or
  batch), and routing into a Google Sheet tab by program/cohort and
  ED / RD / Financial-Aid category. Resubmissions with the same `submission_id`
  overwrite the previous row.
- `services/sheets_service.py` — Google Sheets integration. Tabs and columns are
  created on demand; the header grows automatically to fit new payload fields.
- `services/gemini_service.py` — *illustrative only*. The prompt/API shape we use
  to ask Gemini for a qualitative read of essays. Not wired into the routing flow
  in this public version.
- `utils/validation.py` — lightweight payload validation.
- `hiring-agent/` — standalone resume-evaluation agent (adapted from a public
  HackerRank project).

## Webhook payload

Fields are free-form — the Sheets header adapts to whatever the intake form
sends. A few fields drive routing:

| field                 | purpose                                             |
| --------------------- | --------------------------------------------------- |
| `cohort_name`         | program name → sheet tab prefix                     |
| `ed`                  | boolean → `ED` vs `RD` tab                           |
| `needs_financial_aid` | boolean → `Fin Aid` tab (takes priority over ED/RD) |
| `submission_id`       | dedup key; a resubmission overwrites the old row     |

See `example.csv` for a synthetic sample of the field shape (no real data).

## Running locally

```bash
pip install -r requirements.txt
cp .env.example .env      # then fill in your own values
uvicorn main:app --reload
```

Environment variables (see `.env.example`):

- `GOOGLE_SPREADSHEET_ID` — target spreadsheet
- `GOOGLE_SERVICE_ACCOUNT_JSON` — service-account credentials (single-line JSON)
- `GEMINI_API_KEY` — only needed for the illustrative Gemini module

**Never commit real credentials or applicant data.** `.gitignore` blocks `.env`,
`.vercel/`, PDFs, and every CSV except the synthetic `example.csv`.

## Deployment

Runs on any ASGI host. A `Procfile` and `vercel.json` are included.
