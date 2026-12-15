"""Input checks and confirmation previews for the confirm-gated write tools.

Checks run before any preview is returned, so a preview never describes a request
the server would refuse to send. Nothing in this module performs an HTTP request.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from nextdoorads_mcp.constants import SUB_OBJECTIVE_PARENT
from nextdoorads_mcp.runtime import CONFIRM_TYPE_MESSAGE, validation_error

JsonObject = dict[str, Any]

# One address: dot-separated atoms, an at sign, then dot-separated domain labels. Atoms and
# labels are never empty, so a leading, trailing or doubled dot cannot match.
_EMAIL_ATOM = r"[\w!#$%&'*+/=?^`{|}~-]+"
_EMAIL_LABEL = r"[^\W_]+(?:-+[^\W_]+)*"
_EMAIL = re.compile(rf"{_EMAIL_ATOM}(?:\.{_EMAIL_ATOM})*@(?:{_EMAIL_LABEL}\.)+{_EMAIL_LABEL}")
_MAX_EMAIL_LENGTH = 254
_MONEY = re.compile(r"([A-Z]{3}) (\d+(?:\.\d+)?)")
# Date, time and a required UTC offset, optionally followed by a bracketed zone name.
_ZONED_TIME = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,9}))?)?"
    r"(Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)"
    r"(?:\[[A-Za-z][A-Za-z0-9_+./-]*\])?"
)
_MANAGER_UNDO = (
    "This server has no update or delete tool. Change or remove the record in Nextdoor Ads Manager."
)


def is_confirmed(confirm: object) -> bool:
    """Accept only the boolean True as approval; reject any other non-boolean value."""
    if type(confirm) is not bool:
        raise ToolError(CONFIRM_TYPE_MESSAGE)
    return confirm


def require_text(value: object, parameter: str) -> None:
    """Reject a missing, non-string, or whitespace-only value."""
    if not isinstance(value, str) or not value.strip():
        raise validation_error(
            f"{parameter} must not be blank.",
            "Supply the value and call the tool again.",
        )


def require_text_items(values: object, parameter: str) -> None:
    """Reject an empty list or a list holding a blank entry."""
    if not isinstance(values, list) or not values:
        raise validation_error(
            f"{parameter} must list at least one value.",
            "Supply the values and call the tool again.",
        )
    for value in values:
        if not isinstance(value, str) or not value.strip():
            raise validation_error(
                f"{parameter} must not contain a blank entry.",
                "Remove the blank entry and call the tool again.",
            )


def is_email(value: object) -> bool:
    """Report whether a value is exactly one well-formed email address.

    Shared by the write tools and the prompts. The value is matched as supplied, so padding,
    several addresses in one entry, consecutive dots and malformed domains are all refused.
    """
    if not isinstance(value, str) or len(value) > _MAX_EMAIL_LENGTH:
        return False
    if not _EMAIL.fullmatch(value):
        return False
    top_level = value.rsplit(".", 1)[1]
    return len(top_level) >= 2 and not top_level.isdigit()


def require_emails(values: object, parameter: str) -> None:
    """Reject recipients that are blank or not exactly one email address each.

    The value is matched as supplied, so padded or multi-address entries are refused and
    the preview shows exactly what would be sent.
    """
    require_text_items(values, parameter)
    for value in values if isinstance(values, list) else []:
        if not is_email(value):
            raise validation_error(
                f"{parameter} must contain one email address per entry.",
                "Correct the recipient list and call the tool again.",
            )


def require_date_order(start_time: date, end_time: date) -> None:
    """Reject a report range that ends before it starts."""
    if end_time < start_time:
        raise validation_error(
            "end_time must not be earlier than start_time.",
            "Correct the inclusive date range and call the tool again.",
        )


def _zoned_instant(value: str, parameter: str) -> datetime:
    """Parse a zoned ISO-8601 timestamp, or explain which parameter to fix."""
    match = _ZONED_TIME.fullmatch(value)
    try:
        if match is None:
            raise ValueError(parameter)
        year, month, day, hour, minute = (int(part) for part in match.group(1, 2, 3, 4, 5))
        second = int(match[6] or 0)
        microsecond = int((match[7] or "").ljust(6, "0")[:6])
        offset = match[8]
        if offset == "Z":
            shift = timedelta(0)
        else:
            sign = -1 if offset[0] == "-" else 1
            shift = sign * timedelta(hours=int(offset[1:3]), minutes=int(offset[4:6]))
        zone = timezone(shift)
        return datetime(year, month, day, hour, minute, second, microsecond, tzinfo=zone)
    except ValueError:
        raise validation_error(
            f"{parameter} must be an ISO-8601 date and time with a UTC offset.",
            "Use a form such as 2026-08-10T09:00:00-04:00, optionally followed by a zone name "
            "in square brackets, and call the tool again.",
        ) from None


def require_schedule(start_time: str, end_time: str | None) -> None:
    """Reject ad-group schedule times that are blank, malformed, or run backwards.

    The values are only checked here. They are sent to Nextdoor exactly as supplied.
    """
    require_text(start_time, "start_time")
    start = _zoned_instant(start_time, "start_time")
    if end_time is None:
        return
    require_text(end_time, "end_time")
    if _zoned_instant(end_time, "end_time") < start:
        raise validation_error(
            "end_time must not be earlier than start_time.",
            "Correct the schedule and call the tool again.",
        )


def require_sub_objective_parent(objective: str, sub_objective: str | None) -> None:
    """A sub-objective is documented for one objective only."""
    if sub_objective is not None and objective != SUB_OBJECTIVE_PARENT:
        raise validation_error(
            f"sub_objective is documented only for the {SUB_OBJECTIVE_PARENT} objective.",
            "Remove sub_objective or change the objective, then call the tool again.",
        )


def _is_amount_key(key: object) -> bool:
    return isinstance(key, str) and (key == "amount" or key.endswith("_amount"))


def _exact_decimal(text: str) -> str:
    """Render digits exactly as supplied; never round or switch to exponent form."""
    return format(Decimal(text), "f")


def _root(path: str) -> str:
    return re.split(r"[.\[]", path, maxsplit=1)[0]


def _walk_numbers(
    value: object, path: str, key: object, found: list[JsonObject], *, money: bool
) -> None:
    # An amount key is checked before any descent, so an object or a list sitting where a
    # currency string belongs is refused instead of being walked past as an empty container.
    if money and _is_amount_key(key):
        match = _MONEY.fullmatch(value) if isinstance(value, str) else None
        if match is None:
            raise validation_error(
                f"{_root(path)} money amounts must be strings such as 'USD 10'.",
                "Use a three-letter currency code, one space, and a plain decimal number.",
            )
        found.append(
            {
                "field": path,
                "currency": match[1],
                "amount": _exact_decimal(match[2]),
                "sent_as": value,
            }
        )
        return
    if isinstance(value, dict):
        for child_key, child in value.items():
            _walk_numbers(child, f"{path}.{child_key}", child_key, found, money=money)
        return
    if isinstance(value, list):
        # List items carry no key of their own; amount keys inside them are checked above.
        for index, child in enumerate(value):
            _walk_numbers(child, f"{path}[{index}]", None, found, money=money)
        return
    if isinstance(value, float) and not math.isfinite(value):
        raise validation_error(
            f"{_root(path)} must contain only finite numbers.",
            "Replace the non-finite value and call the tool again.",
        )


def money_entries(objects: dict[str, object]) -> list[JsonObject]:
    """Validate each money object and list its amounts exactly as they would be sent."""
    found: list[JsonObject] = []
    for label, value in objects.items():
        _walk_numbers(value, label, None, found, money=True)
    return found


def require_finite_numbers(objects: dict[str, object]) -> None:
    """Reject NaN or infinite numbers anywhere in the optional request objects."""
    for label, value in objects.items():
        _walk_numbers(value, label, None, [], money=False)


def require_object(value: object, parameter: str) -> None:
    """Reject a missing or empty request object."""
    if not isinstance(value, dict) or not value:
        raise validation_error(
            f"{parameter} must be a non-empty object.",
            "Supply the fields Nextdoor requires and call the tool again.",
        )


def _preview(action: str, target: str, effect: str, request: JsonObject) -> JsonObject:
    return {
        "status": "confirmation_required",
        "action": action,
        "target": target,
        "effect": effect,
        "reversible": False,
        "undo": _MANAGER_UNDO,
        "request": request,
        "retry_with": {"confirm": True},
        "next_step": (
            "Nothing was sent. Show this preview to the user and repeat the same call "
            "with confirm=true only after they approve it."
        ),
    }


def report_preview(body: JsonObject) -> JsonObject:
    """Describe the report and the email it triggers without sending anything."""
    recipients = list(body["recipient_emails"])
    noun = "recipient" if len(recipients) == 1 else "recipients"
    preview = _preview(
        "create_report",
        f"Report {body['name']!r} for advertiser {body['advertiser_id']}",
        (
            f"Nextdoor generates one report for {body['start_time']} through "
            f"{body['end_time']} (inclusive) and emails it to {len(recipients)} {noun}: "
            f"{', '.join(recipients)}. A sent email cannot be recalled."
        ),
        body,
    )
    preview["recipients"] = recipients
    return preview


def campaign_preview(body: JsonObject) -> JsonObject:
    """Describe the campaign container that would be created."""
    goal = body["objective"]
    if "sub_objective" in body:
        goal = f"{goal} with sub-objective {body['sub_objective']}"
    return _preview(
        "create_campaign",
        f"New campaign {body['name']!r} for advertiser {body['advertiser_id']}",
        (
            f"Creates one campaign container with objective {goal}. No ad group or ad is "
            "created and nothing is activated, so this call sets no bid or budget."
        ),
        body,
    )


def ad_group_preview(body: JsonObject, money: list[JsonObject]) -> JsonObject:
    """Describe the ad group and every money amount exactly as it would be sent."""
    if money:
        amounts = "; ".join(f"{entry['field']} = {entry['sent_as']}" for entry in money)
        spend = f"Money amounts as sent: {amounts}."
    else:
        spend = (
            "No money amount was found in bid or budget, so review both objects before approving."
        )
    schedule = f"Starts {body['start_time']}"
    schedule += f" and ends {body['end_time']}." if "end_time" in body else " with no end time."
    preview = _preview(
        "experimental_create_ad_group",
        (
            f"New ad group {body['name']!r} in campaign {body['campaign_id']} "
            f"for advertiser {body['advertiser_id']}"
        ),
        (
            f"Creates one ad group that can spend the advertiser's money on placements "
            f"{', '.join(body['placements'])}. {spend} {schedule} "
            "The request and response shapes of this endpoint are unverified."
        ),
        body,
    )
    preview["money"] = money
    return preview
