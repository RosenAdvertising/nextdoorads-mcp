"""Confirmed writes reach Nextdoor exactly once; only GET reads are retried.

Each test installs a client built with the production retry count, so a regression that
retries a POST would show up as a second recorded request, not as a slow test.
"""

from __future__ import annotations

import copy
import inspect
from typing import Any

import httpx
import pytest
import respx
from mcp import Client

from nextdoorads_mcp.client import NextdoorAdsClient
from nextdoorads_mcp.config import Settings
from nextdoorads_mcp.constants import MAX_RETRIES
from nextdoorads_mcp.server import configure_client, mcp
from tests.conftest import TEST_BASE_URL, WRITE_SAMPLES

WRITE_PATHS = {
    "create_report": "/reporting/create",
    "create_campaign": "/campaign/create",
    "experimental_create_ad_group": "/adgroup/create",
}
WRITE_NAMES = sorted(WRITE_SAMPLES)
WRITE_FAILURES = [
    (429, "RATE_LIMITED"),
    (503, "UPSTREAM_ERROR"),
    (504, "TIMEOUT"),
    (501, "UNSUPPORTED"),
]
READ_FAILURES = [
    (429, "RATE_LIMITED"),
    (503, "UPSTREAM_ERROR"),
    (504, "TIMEOUT"),
]
VENDOR_DETAIL = "private-vendor-detail"


@pytest.fixture
def retry_delays(settings: Settings) -> list[float]:
    """Install a client with production retry defaults and return the delays it requests."""
    delays: list[float] = []

    async def record_sleep(delay: float) -> None:
        delays.append(delay)

    configure_client(NextdoorAdsClient(settings, sleep=record_sleep))
    return delays


def confirmed(tool_name: str) -> dict[str, Any]:
    return {**copy.deepcopy(WRITE_SAMPLES[tool_name]), "confirm": True}


def test_production_retry_default_is_three() -> None:
    default = inspect.signature(NextdoorAdsClient).parameters["max_retries"].default

    assert default == MAX_RETRIES == 3


@pytest.mark.parametrize(("status", "code"), WRITE_FAILURES)
@pytest.mark.parametrize("tool_name", WRITE_NAMES)
@respx.mock
@pytest.mark.asyncio
async def test_confirmed_write_sends_exactly_one_post_on_a_retryable_status(
    tool_name: str, status: int, code: str, retry_delays: list[float]
) -> None:
    failure = httpx.Response(status, json={"message": VENDOR_DETAIL})
    route = respx.post(f"{TEST_BASE_URL}{WRITE_PATHS[tool_name]}").mock(return_value=failure)

    async with Client(mcp) as client:
        result = await client.call_tool(tool_name, confirmed(tool_name))

    assert result.is_error
    text = result.content[0].text
    assert text.startswith(f"{code}: ")
    assert VENDOR_DETAIL not in text
    assert route.call_count == 1
    assert respx.calls.call_count == 1
    assert respx.calls[0].request.method == "POST"
    assert retry_delays == []


@pytest.mark.parametrize("tool_name", WRITE_NAMES)
@respx.mock
@pytest.mark.asyncio
async def test_confirmed_write_sends_exactly_one_post_on_a_timeout(
    tool_name: str, retry_delays: list[float]
) -> None:
    route = respx.post(f"{TEST_BASE_URL}{WRITE_PATHS[tool_name]}").mock(
        side_effect=httpx.ReadTimeout
    )

    async with Client(mcp) as client:
        result = await client.call_tool(tool_name, confirmed(tool_name))

    assert result.is_error
    assert result.content[0].text.startswith("TIMEOUT: ")
    assert route.call_count == 1
    assert respx.calls.call_count == 1
    assert retry_delays == []


@pytest.mark.parametrize("tool_name", WRITE_NAMES)
@respx.mock
@pytest.mark.asyncio
async def test_confirmed_write_is_not_repeated_after_a_transient_failure(
    tool_name: str, retry_delays: list[float]
) -> None:
    route = respx.post(f"{TEST_BASE_URL}{WRITE_PATHS[tool_name]}").mock(
        side_effect=[
            httpx.Response(503, json={"message": VENDOR_DETAIL}),
            httpx.Response(200, json={"id": "created-on-a-second-attempt"}),
        ]
    )

    async with Client(mcp) as client:
        result = await client.call_tool(tool_name, confirmed(tool_name))

    assert result.is_error
    assert result.content[0].text.startswith("UPSTREAM_ERROR: ")
    assert "created-on-a-second-attempt" not in result.content[0].text
    assert route.call_count == 1
    assert retry_delays == []


@pytest.mark.parametrize(("status", "code"), READ_FAILURES)
@respx.mock
@pytest.mark.asyncio
async def test_read_is_still_retried_up_to_the_production_default(
    status: int, code: str, retry_delays: list[float]
) -> None:
    route = respx.get(f"{TEST_BASE_URL}/advertiser/get/advertiser-1").mock(
        return_value=httpx.Response(status, json={"message": VENDOR_DETAIL})
    )

    async with Client(mcp) as client:
        result = await client.call_tool("get_advertiser", {"advertiser_id": "advertiser-1"})

    assert result.is_error
    assert result.content[0].text.startswith(f"{code}: ")
    assert route.call_count == MAX_RETRIES + 1 == 4
    assert len(retry_delays) == MAX_RETRIES


@respx.mock
@pytest.mark.asyncio
async def test_read_recovers_when_a_retry_succeeds(retry_delays: list[float]) -> None:
    route = respx.get(f"{TEST_BASE_URL}/advertiser/get/advertiser-1").mock(
        side_effect=[
            httpx.Response(503, json={"message": VENDOR_DETAIL}),
            httpx.Response(429, json={"message": VENDOR_DETAIL}, headers={"Retry-After": "0"}),
            httpx.Response(200, json={"id": "advertiser-1", "name": "Example Law"}),
        ]
    )

    async with Client(mcp) as client:
        result = await client.call_tool("get_advertiser", {"advertiser_id": "advertiser-1"})

    assert not result.is_error
    assert result.structured_content == {"id": "advertiser-1", "name": "Example Law"}
    assert route.call_count == 3
    assert len(retry_delays) == 2


@respx.mock
@pytest.mark.asyncio
async def test_list_read_is_retried_but_its_pages_are_never_posted(
    retry_delays: list[float],
) -> None:
    page = {"campaigns": [{"id": "campaign-1"}], "page_info": {"end_cursor": None}}
    route = respx.get(f"{TEST_BASE_URL}/advertiser/campaign/list").mock(
        side_effect=[
            httpx.Response(503, json={"message": VENDOR_DETAIL}),
            httpx.Response(200, json=page),
        ]
    )

    async with Client(mcp) as client:
        result = await client.call_tool("list_campaigns", {"advertiser_id": "advertiser-1"})

    assert not result.is_error
    assert result.structured_content["campaigns"] == [{"id": "campaign-1"}]
    assert route.call_count == 2
    assert len(retry_delays) == 1
    assert {call.request.method for call in respx.calls} == {"GET"}
