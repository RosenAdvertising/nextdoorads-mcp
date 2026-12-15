"""Confirm-gated writes: previews, strict booleans and input checks, all before any HTTP."""

from __future__ import annotations

import copy
import json
from datetime import date
from typing import Any

import httpx
import pytest
import respx
from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError

from nextdoorads_mcp.server import mcp
from tests.conftest import TEST_BASE_URL, WRITE_SAMPLES

WRITE_PATHS = {
    "create_report": "/reporting/create",
    "create_campaign": "/campaign/create",
    "experimental_create_ad_group": "/adgroup/create",
}
WRITE_NAMES = sorted(WRITE_SAMPLES)
OMITTED = "omitted"
NON_BOOLEAN_CONFIRMS = ["true", "True", "false", 1, 0, "yes", "", None, [True], 1.0]

INVALID_INPUTS: list[tuple[str, dict[str, Any], str]] = [
    ("create_report", {"name": "   "}, "name must not be blank"),
    ("create_report", {"advertiser_id": " "}, "advertiser_id must not be blank"),
    ("create_report", {"recipient_emails": ["  "]}, "recipient_emails must not contain a blank"),
    ("create_report", {"recipient_emails": ["not-an-address"]}, "one email address per entry"),
    ("create_report", {"recipient_emails": [" a@example.test "]}, "one email address per entry"),
    (
        "create_report",
        {"recipient_emails": ["a@example.test, b@example.test"]},
        "one email address per entry",
    ),
    (
        "create_report",
        {"recipient_emails": ["ok@example.test", "two@@example.test"]},
        "one email address per entry",
    ),
    (
        "create_report",
        {"start_time": "2026-08-01", "end_time": "2026-07-31"},
        "end_time must not be earlier than start_time",
    ),
    ("create_report", {"campaign_ids": [""]}, "campaign_ids must not contain a blank entry"),
    ("create_report", {"adgroup_ids": []}, "adgroup_ids must list at least one value"),
    ("create_report", {"ad_ids": [" "]}, "ad_ids must not contain a blank entry"),
    ("create_campaign", {"name": "\t"}, "name must not be blank"),
    ("create_campaign", {"advertiser_id": "\n"}, "advertiser_id must not be blank"),
    (
        "create_campaign",
        {"objective": "AWARENESS", "sub_objective": "LEAD_GENERATION"},
        "sub_objective is documented only for the CONSIDERATION objective",
    ),
    ("experimental_create_ad_group", {"name": " "}, "name must not be blank"),
    ("experimental_create_ad_group", {"campaign_id": " "}, "campaign_id must not be blank"),
    ("experimental_create_ad_group", {"start_time": " "}, "start_time must not be blank"),
    ("experimental_create_ad_group", {"end_time": " "}, "end_time must not be blank"),
    ("experimental_create_ad_group", {"bid": {}}, "bid must be a non-empty object"),
    ("experimental_create_ad_group", {"budget": {}}, "budget must be a non-empty object"),
    ("experimental_create_ad_group", {"budget": {"amount": "100"}}, "budget money amounts"),
    ("experimental_create_ad_group", {"budget": {"amount": 100}}, "budget money amounts"),
    ("experimental_create_ad_group", {"budget": {"amount": 99.5}}, "budget money amounts"),
    ("experimental_create_ad_group", {"budget": {"amount": "USD 1e3"}}, "budget money amounts"),
    ("experimental_create_ad_group", {"budget": {"amount": "USD -5"}}, "budget money amounts"),
    ("experimental_create_ad_group", {"budget": {"amount": "USD  5"}}, "budget money amounts"),
    ("experimental_create_ad_group", {"budget": {"amount": "$5"}}, "budget money amounts"),
    ("experimental_create_ad_group", {"budget": {"amount": None}}, "budget money amounts"),
    ("experimental_create_ad_group", {"bid": {"amount": "usd 10"}}, "bid money amounts"),
    ("experimental_create_ad_group", {"bid": {"max_amount": "10 USD"}}, "bid money amounts"),
    (
        "experimental_create_ad_group",
        {"bid": {"tiers": [{"amount": "USD 1"}, {"amount": ""}]}},
        "bid money amounts",
    ),
    (
        "experimental_create_ad_group",
        {"budget": {"amount": "USD 100", "cap": float("nan")}},
        "budget must contain only finite numbers",
    ),
    (
        "experimental_create_ad_group",
        {"bid": {"amount": "USD 10", "multiplier": float("inf")}},
        "bid must contain only finite numbers",
    ),
    (
        "experimental_create_ad_group",
        {"frequency_caps": [{"max_impressions": float("-inf")}]},
        "frequency_caps must contain only finite numbers",
    ),
    (
        "experimental_create_ad_group",
        {"targeting": {"radius": {"miles": float("nan")}}},
        "targeting must contain only finite numbers",
    ),
    (
        "experimental_create_ad_group",
        {"custom_audience_targeting": {"weights": [1.0, float("inf")]}},
        "custom_audience_targeting must contain only finite numbers",
    ),
    # An amount key must hold a currency string itself; a container in its place is refused.
    ("experimental_create_ad_group", {"bid": {"amount": {}}}, "bid money amounts"),
    ("experimental_create_ad_group", {"budget": {"amount": []}}, "budget money amounts"),
    (
        "experimental_create_ad_group",
        {"bid": {"amount": {"value": "USD 10"}}},
        "bid money amounts",
    ),
    (
        "experimental_create_ad_group",
        {"budget": {"amount": ["USD 100"]}},
        "budget money amounts",
    ),
    ("experimental_create_ad_group", {"bid": {"max_amount": {}}}, "bid money amounts"),
    (
        "experimental_create_ad_group",
        {"budget": {"tiers": [{"amount": "USD 1"}, {"floor_amount": []}]}},
        "budget money amounts",
    ),
    # Schedule times must parse as zoned ISO-8601 and must not run backwards.
    (
        "experimental_create_ad_group",
        {"start_time": "tomorrow"},
        "start_time must be an ISO-8601 date and time with a UTC offset",
    ),
    (
        "experimental_create_ad_group",
        {"start_time": "2026-08-10"},
        "start_time must be an ISO-8601 date and time with a UTC offset",
    ),
    (
        "experimental_create_ad_group",
        {"start_time": "2026-08-10T09:00:00"},
        "start_time must be an ISO-8601 date and time with a UTC offset",
    ),
    (
        "experimental_create_ad_group",
        {"start_time": "2026-13-40T09:00:00-04:00"},
        "start_time must be an ISO-8601 date and time with a UTC offset",
    ),
    (
        "experimental_create_ad_group",
        {"end_time": "next week"},
        "end_time must be an ISO-8601 date and time with a UTC offset",
    ),
    (
        "experimental_create_ad_group",
        {"end_time": "2026-08-09T09:00:00-04:00"},
        "end_time must not be earlier than start_time",
    ),
    (
        "experimental_create_ad_group",
        {"end_time": "2026-08-10T12:59:59Z"},
        "end_time must not be earlier than start_time",
    ),
    # Recipient addresses with doubled dots or a malformed domain are refused.
    (
        "create_report",
        {"recipient_emails": ["person@example..com"]},
        "one email address per entry",
    ),
    (
        "create_report",
        {"recipient_emails": ["first..last@example.test"]},
        "one email address per entry",
    ),
    ("create_report", {"recipient_emails": ["person@.example.test"]}, "one email address"),
    ("create_report", {"recipient_emails": ["person@example.test."]}, "one email address"),
    ("create_report", {"recipient_emails": ["person@-example.test"]}, "one email address"),
    ("create_report", {"recipient_emails": ["person@example"]}, "one email address"),
    ("create_report", {"recipient_emails": [".person@example.test"]}, "one email address"),
    (
        "create_report",
        {"recipient_emails": ["ok@example.test", "person@example..com"]},
        "one email address per entry",
    ),
]


def sample(tool_name: str, **overrides: Any) -> dict[str, Any]:
    arguments = copy.deepcopy(WRITE_SAMPLES[tool_name])
    arguments.update(overrides)
    return arguments


def with_confirm(arguments: dict[str, Any], confirm: object) -> dict[str, Any]:
    return arguments if confirm == OMITTED else {**arguments, "confirm": confirm}


async def call(tool_name: str, arguments: dict[str, Any]) -> Any:
    async with Client(mcp) as client:
        return await client.call_tool(tool_name, arguments)


@pytest.mark.parametrize("confirm", [OMITTED, False], ids=["omitted", "false"])
@pytest.mark.parametrize("tool_name", WRITE_NAMES)
@respx.mock
@pytest.mark.asyncio
async def test_omitted_or_false_confirm_returns_preview_without_http(
    tool_name: str, confirm: object
) -> None:
    result = await call(tool_name, with_confirm(sample(tool_name), confirm))

    assert not result.is_error
    preview = result.structured_content
    assert preview["status"] == "confirmation_required"
    assert preview["action"] == tool_name
    assert preview["target"]
    assert preview["effect"]
    assert preview["reversible"] is False
    assert "Nextdoor Ads Manager" in preview["undo"]
    assert preview["retry_with"] == {"confirm": True}
    assert preview["request"]["advertiser_id"] == "advertiser-1"
    assert respx.calls.call_count == 0


@pytest.mark.parametrize("confirm", NON_BOOLEAN_CONFIRMS, ids=repr)
@pytest.mark.parametrize("tool_name", WRITE_NAMES)
@respx.mock
@pytest.mark.asyncio
async def test_non_boolean_confirm_is_rejected_before_coercion(
    tool_name: str, confirm: object
) -> None:
    result = await call(tool_name, sample(tool_name, confirm=confirm))

    assert result.is_error
    text = result.content[0].text
    assert text.startswith("VALIDATION_ERROR: confirm must be the JSON boolean true or false.")
    assert result.structured_content is None
    assert respx.calls.call_count == 0


@pytest.mark.parametrize("tool_name", WRITE_NAMES)
@respx.mock
@pytest.mark.asyncio
async def test_true_confirm_sends_the_previewed_request_once(tool_name: str) -> None:
    route = respx.post(f"{TEST_BASE_URL}{WRITE_PATHS[tool_name]}").mock(
        return_value=httpx.Response(200, json={"id": "created-1"})
    )

    preview = (await call(tool_name, sample(tool_name))).structured_content
    assert respx.calls.call_count == 0
    result = await call(tool_name, sample(tool_name, confirm=True))

    assert result.structured_content == {"id": "created-1"}
    assert route.call_count == 1
    assert respx.calls.call_count == 1
    assert json.loads(route.calls[0].request.content) == preview["request"]


@pytest.mark.parametrize("confirm", [OMITTED, False, True], ids=["omitted", "false", "true"])
@pytest.mark.parametrize(
    ("tool_name", "overrides", "expected"),
    INVALID_INPUTS,
    ids=[f"{case[0]}-{index}" for index, case in enumerate(INVALID_INPUTS)],
)
@respx.mock
@pytest.mark.asyncio
async def test_invalid_input_is_refused_before_preview_and_before_http(
    tool_name: str, overrides: dict[str, Any], expected: str, confirm: object
) -> None:
    arguments = with_confirm(sample(tool_name, **overrides), confirm)

    # Called on the server object so non-finite floats are not altered by JSON transport.
    with pytest.raises(ToolError) as raised:
        await mcp.call_tool(tool_name, arguments)

    message = str(raised.value)
    assert message.startswith("VALIDATION_ERROR: ")
    assert expected in message
    assert respx.calls.call_count == 0


@pytest.mark.parametrize(
    ("tool_name", "overrides"),
    [
        ("create_report", {"name": "   "}),
        ("create_campaign", {"objective": "CONVERSION", "sub_objective": "WEBSITE_VISITS"}),
        ("experimental_create_ad_group", {"budget": {"amount": "100"}}),
    ],
)
@respx.mock
@pytest.mark.asyncio
async def test_invalid_input_over_the_wire_is_a_coded_error(
    tool_name: str, overrides: dict[str, Any]
) -> None:
    result = await call(tool_name, sample(tool_name, **overrides))

    assert result.is_error
    assert result.content[0].text.startswith("VALIDATION_ERROR: ")
    assert "confirmation_required" not in result.content[0].text
    assert respx.calls.call_count == 0


@pytest.mark.parametrize(
    ("sent_as", "currency", "amount"),
    [
        ("USD 10", "USD", "10"),
        ("USD 10.50", "USD", "10.50"),
        ("USD 0.10", "USD", "0.10"),
        ("USD 100.000", "USD", "100.000"),
        ("USD 1234567.89", "USD", "1234567.89"),
        ("USD 0.000001", "USD", "0.000001"),
        ("CAD 99999999999999999999.99", "CAD", "99999999999999999999.99"),
        ("USD 0", "USD", "0"),
    ],
)
@respx.mock
@pytest.mark.asyncio
async def test_money_preview_keeps_exact_decimal_text(
    sent_as: str, currency: str, amount: str
) -> None:
    budget = {"budget_type": "DAILY_CAP_MONEY", "amount": sent_as}

    result = await call("experimental_create_ad_group", sample(AD_GROUP, budget=budget))

    preview = result.structured_content
    assert {
        "field": "budget.amount",
        "currency": currency,
        "amount": amount,
        "sent_as": sent_as,
    } in preview["money"]
    assert f"budget.amount = {sent_as}" in preview["effect"]
    assert preview["request"]["budget"]["amount"] == sent_as
    assert "e+" not in json.dumps(preview["money"]).lower()
    assert respx.calls.call_count == 0


AD_GROUP = "experimental_create_ad_group"


@respx.mock
@pytest.mark.asyncio
async def test_money_preview_lists_nested_amounts_in_order() -> None:
    bid = {"pricing_type": "CPM", "tiers": [{"amount": "USD 1.25"}, {"floor_amount": "USD 0.75"}]}

    preview = (await call(AD_GROUP, sample(AD_GROUP, bid=bid))).structured_content

    assert [entry["field"] for entry in preview["money"]] == [
        "bid.tiers[0].amount",
        "bid.tiers[1].floor_amount",
        "budget.amount",
    ]
    assert [entry["amount"] for entry in preview["money"]] == ["1.25", "0.75", "100"]


@respx.mock
@pytest.mark.asyncio
async def test_ad_group_preview_says_when_no_money_amount_was_found() -> None:
    arguments = sample(AD_GROUP, bid={"pricing_type": "CPM"}, budget={"budget_type": "DAILY"})

    preview = (await call(AD_GROUP, arguments)).structured_content

    assert preview["money"] == []
    assert "No money amount was found in bid or budget" in preview["effect"]


@respx.mock
@pytest.mark.asyncio
async def test_ad_group_preview_states_schedule_and_experimental_status() -> None:
    open_ended = (await call(AD_GROUP, sample(AD_GROUP))).structured_content
    ending = (
        await call(AD_GROUP, sample(AD_GROUP, end_time="2026-09-10T09:00:00-04:00"))
    ).structured_content

    assert "with no end time." in open_ended["effect"]
    assert "and ends 2026-09-10T09:00:00-04:00." in ending["effect"]
    assert "unverified" in open_ended["effect"]
    assert "spend the advertiser's money" in open_ended["effect"]
    assert "campaign campaign-1" in open_ended["target"]


@respx.mock
@pytest.mark.asyncio
async def test_report_preview_names_every_recipient_and_the_email_effect() -> None:
    recipients = ["reports@example.test", "partner@example.test"]

    preview = (
        await call("create_report", sample("create_report", recipient_emails=recipients))
    ).structured_content

    assert preview["recipients"] == recipients
    for recipient in recipients:
        assert recipient in preview["effect"]
    assert "2 recipients" in preview["effect"]
    assert "2026-07-01 through 2026-07-31 (inclusive)" in preview["effect"]
    assert "cannot be recalled" in preview["effect"]
    assert respx.calls.call_count == 0


@respx.mock
@pytest.mark.asyncio
async def test_campaign_preview_states_objective_and_that_nothing_is_activated() -> None:
    arguments = sample("create_campaign", sub_objective="LEAD_GENERATION")

    preview = (await call("create_campaign", arguments)).structured_content

    assert "objective CONSIDERATION with sub-objective LEAD_GENERATION" in preview["effect"]
    assert "nothing is activated" in preview["effect"]
    assert preview["request"]["sub_objective"] == "LEAD_GENERATION"


@pytest.mark.parametrize("confirm", ["true", 1, "yes"], ids=repr)
@respx.mock
@pytest.mark.asyncio
async def test_stray_non_boolean_confirm_on_a_read_is_refused_too(confirm: object) -> None:
    result = await call("get_advertiser", {"advertiser_id": "advertiser-1", "confirm": confirm})

    assert result.is_error
    assert result.content[0].text.startswith("VALIDATION_ERROR: confirm must be the JSON boolean")
    assert respx.calls.call_count == 0


def typed(tool_name: str) -> dict[str, Any]:
    arguments = sample(tool_name)
    if tool_name == "create_report":
        arguments["start_time"] = date.fromisoformat(arguments["start_time"])
        arguments["end_time"] = date.fromisoformat(arguments["end_time"])
    return arguments


@pytest.mark.parametrize("confirm", ["true", 1, "yes", None], ids=repr)
@pytest.mark.parametrize("tool_name", WRITE_NAMES)
@respx.mock
@pytest.mark.asyncio
async def test_tool_function_itself_refuses_a_non_boolean_confirm(
    tool_name: str, confirm: object
) -> None:
    tool = mcp._tool_manager.get_tool(tool_name)

    with pytest.raises(ToolError, match="confirm must be the JSON boolean true or false"):
        await tool.fn(**typed(tool_name), confirm=confirm)

    assert respx.calls.call_count == 0


@pytest.mark.parametrize(
    "recipient",
    [
        "reports@example.test",
        "first.last@mail.example.test",
        "o'brien+reports@example-law.test",
        "a_b@sub-domain.example.co.uk",
    ],
)
@respx.mock
@pytest.mark.asyncio
async def test_well_formed_recipient_addresses_still_reach_the_preview(recipient: str) -> None:
    result = await call("create_report", sample("create_report", recipient_emails=[recipient]))

    assert not result.is_error
    assert result.structured_content["recipients"] == [recipient]
    assert respx.calls.call_count == 0


@pytest.mark.parametrize(
    ("start_time", "end_time"),
    [
        ("2026-08-10T09:00:00-04:00[America/New_York]", None),
        ("2026-08-10T09:00:00-04:00", "2026-08-10T09:00:00-04:00"),
        ("2026-08-10T09:00-04:00", "2026-09-10T09:00:00.250-04:00[America/New_York]"),
        ("2026-08-10T13:00:00Z", "2026-08-10T09:00:01-04:00"),
    ],
)
@respx.mock
@pytest.mark.asyncio
async def test_valid_schedule_times_are_previewed_exactly_as_supplied(
    start_time: str, end_time: str | None
) -> None:
    arguments = sample(AD_GROUP, start_time=start_time)
    if end_time is not None:
        arguments["end_time"] = end_time

    preview = (await call(AD_GROUP, arguments)).structured_content

    assert preview["status"] == "confirmation_required"
    assert preview["request"]["start_time"] == start_time
    assert preview["request"].get("end_time") == end_time
    assert respx.calls.call_count == 0


@pytest.mark.parametrize("tool_name", WRITE_NAMES)
@respx.mock
@pytest.mark.asyncio
async def test_write_called_with_none_or_omitted_arguments_is_a_coded_error(
    tool_name: str,
) -> None:
    with pytest.raises(ToolError) as with_none:
        await mcp.call_tool(tool_name, None)
    with pytest.raises(ToolError) as omitted:
        await mcp.call_tool(tool_name)

    for raised in (with_none, omitted):
        message = str(raised.value)
        assert message.startswith("VALIDATION_ERROR: ")
        assert "confirmation_required" not in message
        assert "Traceback" not in message
    assert respx.calls.call_count == 0


@pytest.mark.parametrize("arguments", [[], ["advertiser-1"], "advertiser-1", 7, True])
@pytest.mark.parametrize("tool_name", [*WRITE_NAMES, "get_authenticated_context"])
@respx.mock
@pytest.mark.asyncio
async def test_non_object_arguments_are_refused_with_a_coded_error(
    tool_name: str, arguments: object
) -> None:
    with pytest.raises(ToolError) as raised:
        await mcp.call_tool(tool_name, arguments)

    assert str(raised.value).startswith("VALIDATION_ERROR: Tool arguments must be a JSON object.")
    assert respx.calls.call_count == 0


@pytest.mark.parametrize("arguments", [None, {}, OMITTED], ids=["none", "empty", "omitted"])
@respx.mock
@pytest.mark.asyncio
async def test_zero_input_read_works_with_none_empty_or_omitted_arguments(
    arguments: object,
) -> None:
    payload = {"user": {"id": "user-1"}}
    route = respx.get(f"{TEST_BASE_URL}/me").mock(return_value=httpx.Response(200, json=payload))

    if arguments == OMITTED:
        result = await mcp.call_tool("get_authenticated_context")
    else:
        result = await mcp.call_tool("get_authenticated_context", arguments)

    assert not result.is_error
    assert result.structured_content == payload
    assert route.call_count == 1


@respx.mock
@pytest.mark.asyncio
async def test_client_call_without_arguments_reaches_a_zero_input_read() -> None:
    payload = {"user": {"id": "user-1"}}
    route = respx.get(f"{TEST_BASE_URL}/me").mock(return_value=httpx.Response(200, json=payload))

    async with Client(mcp) as client:
        result = await client.call_tool("get_authenticated_context")

    assert not result.is_error
    assert result.structured_content == payload
    assert route.call_count == 1
