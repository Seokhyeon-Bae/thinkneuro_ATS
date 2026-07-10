"""
Google Sheets integration.

No fixed tab list or fixed column schema. Tabs are created on demand per
program/cohort (e.g. "SRIP ED", "SRIP Fin Aid"). Columns are built dynamically
from whatever fields are present in each row dict — the header grows
automatically if a new field shows up.

This is the piece that turns an incoming webhook payload into a row in a shared
Google Sheet the team can read.
"""

import json
import logging
import os
from typing import Any

import gspread
from google.oauth2.service_account import Credentials

logger = logging.getLogger("ats.sheets")

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.readonly",
]


class SheetsService:
    def __init__(self):
        self._gc: gspread.Client | None = None
        self._spreadsheet: gspread.Spreadsheet | None = None
        self._spreadsheet_id = os.environ.get("GOOGLE_SPREADSHEET_ID", "")
        self._ws_cache: dict[str, gspread.Worksheet] = {}
        self._ws_header: dict[str, list[str]] = {}
        self._connect()

    def _connect(self):
        sa_json = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
        if not sa_json:
            logger.warning("GOOGLE_SERVICE_ACCOUNT_JSON not set — Sheets disabled")
            return
        try:
            info = json.loads(sa_json)
            creds = Credentials.from_service_account_info(info, scopes=SCOPES)
            self._gc = gspread.authorize(creds)
            self._spreadsheet = self._gc.open_by_key(self._spreadsheet_id)
            logger.info("Connected to Google Sheets: %s", self._spreadsheet_id)
        except Exception as exc:
            logger.error("Failed to connect to Google Sheets: %s", exc)
            self._gc = None
            self._spreadsheet = None

    def _get_or_create_tab(self, tab_name: str) -> gspread.Worksheet | None:
        if not self._spreadsheet:
            return None
        if tab_name in self._ws_cache:
            return self._ws_cache[tab_name]
        try:
            ws = self._spreadsheet.worksheet(tab_name)
            self._ws_header[tab_name] = ws.row_values(1)
        except gspread.WorksheetNotFound:
            ws = self._spreadsheet.add_worksheet(title=tab_name, rows=2000, cols=60)
            self._ws_header[tab_name] = []
            logger.info("Created tab '%s'", tab_name)
        self._ws_cache[tab_name] = ws
        return ws

    def append_dynamic_row(self, tab_name: str, row: dict[str, Any]) -> None:
        """
        Append one row, growing the header if the row has new fields.

        Never tracks a "next row number" ourselves — every call asks the Sheets
        API to append after whatever it currently finds as the last row with
        content. That way manual edits/deletes in the sheet between calls can
        never desync an in-memory row counter from reality.
        """
        if not self._spreadsheet:
            logger.warning("Sheets not connected — skipping write to %s", tab_name)
            return
        ws = self._get_or_create_tab(tab_name)
        if not ws:
            return

        header = self._ws_header.get(tab_name, [])
        new_keys = [k for k in row.keys() if k not in header]
        if new_keys:
            header = header + new_keys
            try:
                ws.update("A1", [header], value_input_option="RAW")
                self._ws_header[tab_name] = header
            except Exception as exc:
                logger.error("Failed to update header for '%s': %s", tab_name, exc)
                return

        values = [_s(row.get(col, "")) for col in header]
        try:
            ws.append_row(values, value_input_option="USER_ENTERED", table_range="A1")
            logger.info("Appended row to '%s'", tab_name)
        except Exception as exc:
            logger.error("Failed to append row to '%s': %s", tab_name, exc)

    def find_submission_row(self, tab_name: str, submission_id: str) -> int | None:
        """1-indexed row number of an existing row with this submission_id, or None."""
        if not self._spreadsheet or not submission_id:
            return None
        ws = self._get_or_create_tab(tab_name)
        if not ws:
            return None
        header = self._ws_header.get(tab_name, [])
        if "submission_id" not in header:
            return None
        col_idx = header.index("submission_id") + 1  # gspread columns are 1-indexed
        try:
            col_values = ws.col_values(col_idx)
        except Exception as exc:
            logger.error("Failed to read submission_id column in '%s': %s", tab_name, exc)
            return None
        target = str(submission_id)
        for i, val in enumerate(col_values[1:], start=2):  # skip header row
            if val == target:
                return i
        return None

    def delete_row(self, tab_name: str, row_index: int) -> None:
        if not self._spreadsheet:
            return
        ws = self._get_or_create_tab(tab_name)
        if not ws:
            return
        try:
            ws.delete_rows(row_index)
            logger.info("Deleted row %d from '%s'", row_index, tab_name)
        except Exception as exc:
            logger.error("Failed to delete row %d from '%s': %s", row_index, tab_name, exc)

    def get_recent_rows(self, tab_name: str, limit: int = 50) -> list[dict[str, Any]]:
        """Newest-first list of the last `limit` data rows, mapped to their header."""
        if not self._spreadsheet:
            return []
        ws = self._get_or_create_tab(tab_name)
        if not ws:
            return []
        try:
            all_values = ws.get_all_values()
        except Exception as exc:
            logger.error("Failed to read '%s': %s", tab_name, exc)
            return []
        if len(all_values) < 2:
            return []
        headers = all_values[0]
        data_rows = all_values[1:][-limit:]
        data_rows.reverse()
        return [dict(zip(headers, r)) for r in data_rows]

    def list_tabs(self) -> list[str]:
        if not self._spreadsheet:
            return list(self._ws_cache.keys())
        try:
            return [ws.title for ws in self._spreadsheet.worksheets()]
        except Exception as exc:
            logger.error("Failed to list tabs: %s", exc)
            return list(self._ws_cache.keys())


def _s(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)
