from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings
from .models import AutomationWorkflow


_TOKEN_RE = re.compile(r"{{\s*([^}]+?)\s*}}")


def _to_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _string(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def _apply_tokens(template: str, context: dict[str, Any]) -> str:
    def repl(match: re.Match) -> str:
        key = match.group(1).strip()
        return _string(context.get(key, ""))

    return _TOKEN_RE.sub(repl, template or "")


def _is_truthy(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    text = _string(value).strip().lower()
    if text in ("true", "yes", "1", "on", "checked"):
        return True
    if text in ("false", "no", "0", "off", "unchecked"):
        return False
    return bool(text)


def _matches_condition(block: dict[str, Any], answers: dict[str, Any]) -> bool:
    field_key = (block.get("fieldKey") or block.get("field_key") or "").strip()
    op = (block.get("op") or "").strip()
    value = block.get("val")
    if not field_key or not op:
        return False

    actual = answers.get(field_key)
    if op == "checked":
        return _is_truthy(actual)
    if op == "unchecked":
        return not _is_truthy(actual)

    actual_str = _string(actual).strip()
    value_str = _string(value).strip()

    if op == "contains":
        return value_str.lower() in actual_str.lower()
    if op == "eq":
        return actual_str.lower() == value_str.lower()
    if op == "neq":
        return actual_str.lower() != value_str.lower()

    actual_num = _to_float(actual)
    value_num = _to_float(value)
    if actual_num is None or value_num is None:
        return False
    if op == "lt":
        return actual_num < value_num
    if op == "lte":
        return actual_num <= value_num
    if op == "gt":
        return actual_num > value_num
    if op == "gte":
        return actual_num >= value_num
    return False


def _trigger_matches(block: dict[str, Any], form_id: int) -> bool:
    if block.get("type") != "trigger":
        return False
    trigger_form = block.get("formId") or block.get("form_id")
    try:
        return int(trigger_form) == int(form_id)
    except (TypeError, ValueError):
        return False


def _lookup_from_csv(file_path: str, key_col: str, value_col: str, key_value: str) -> str:
    if not (file_path and key_col and value_col and key_value):
        return ""
    base = Path(settings.MEDIA_ROOT)
    full_path = base / file_path
    if not full_path.exists():
        return ""
    try:
        with full_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                row_key = _string(row.get(key_col, "")).strip()
                if row_key.lower() == key_value.strip().lower():
                    return _string(row.get(value_col, "")).strip()
    except Exception:
        return ""
    return ""


def send_email_blocks(access_token: str, email_blocks: list[dict[str, Any]]) -> tuple[int, list[str]]:
    sent = 0
    errors: list[str] = []
    for block in email_blocks:
        target = (block.get("target") or "").strip()
        subject = (block.get("subject") or "").strip()
        msg = (block.get("msg") or "").strip()
        if not target:
            errors.append("Missing email address.")
            continue

        body = {
            "message": {
                "subject": subject or "Automation email",
                "body": {"contentType": "Text", "content": msg or "Message body"},
                "toRecipients": [{"emailAddress": {"address": target}}],
            }
        }
        try:
            req = Request(
                "https://graph.microsoft.com/v1.0/me/sendMail",
                data=json.dumps(body).encode("utf-8"),
                method="POST",
            )
            req.add_header("Authorization", f"Bearer {access_token}")
            req.add_header("Content-Type", "application/json")
            with urlopen(req, timeout=15):
                sent += 1
        except HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8")
            except Exception:
                err_body = ""
            detail = err_body or exc.reason
            errors.append(f"{target}: {detail}")
        except URLError:
            errors.append(f"{target}: network error")
    return sent, errors


def run_workflows_for_submission(submission, user, access_token: str | None) -> tuple[int, list[str]]:
    if not access_token:
        return 0, ["Missing Outlook access token."]

    workflows = AutomationWorkflow.objects.filter(created_by=user)
    if not workflows:
        return 0, ["No workflows found."]

    answers = submission.answers or {}
    context = {
        **answers,
        "forename": submission.forename,
        "surname": submission.surname,
        "postcode": submission.postcode,
        "date_of_birth": submission.date_of_birth,
    }

    total_sent = 0
    all_errors: list[str] = []

    for wf in workflows:
        flow = wf.flow or []
        if not flow:
            continue

        if not any(_trigger_matches(block, submission.form_id) for block in flow):
            continue

        conditions = [b for b in flow if b.get("type") == "condition"]
        if any(not _matches_condition(b, context) for b in conditions):
            continue

        lookup_blocks = [b for b in flow if b.get("type") == "lookup"]
        for block in lookup_blocks:
            key_col = _string(block.get("key_col") or block.get("keyCol")).strip()
            value_col = _string(block.get("value_col") or block.get("valueCol")).strip()
            word = _apply_tokens(_string(block.get("word")), context).strip()
            if not word:
                field_key = _string(block.get("field")).strip()
                word = _string(context.get(field_key, "")).strip()
            file_path = _string(block.get("file_path") or block.get("filePath")).strip()
            result = _lookup_from_csv(file_path, key_col, value_col, word)
            context["lookup_value"] = result

        raw_email_blocks = [b for b in flow if b.get("type") == "email"]
        if not raw_email_blocks:
            continue

        email_blocks = []
        for b in raw_email_blocks:
            email_blocks.append({
                "target": _apply_tokens(_string(b.get("target")), context),
                "subject": _apply_tokens(_string(b.get("subject")), context),
                "msg": _apply_tokens(_string(b.get("msg")), context),
            })

        sent, errors = send_email_blocks(access_token, email_blocks)
        total_sent += sent
        all_errors.extend(errors)

    return total_sent, all_errors
