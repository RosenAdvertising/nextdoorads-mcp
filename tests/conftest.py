from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any

import httpx
import pytest
from mcp import Client

from nextdoorads_mcp import server as server_module
from nextdoorads_mcp.client import NextdoorAdsClient
from nextdoorads_mcp.config import Settings
from nextdoorads_mcp.constants import TOOL_GROUPS, TOOL_PAGINATION
from nextdoorads_mcp.server import configure_client

TEST_BASE_URL = "https://ads.nextdoor.test/v2/api"
TEST_TOKEN = "offline-test-token"

# The paging class each list tool must publish, written out here on purpose rather than
# read from the server constants, so a silent change to either side fails the suite.
EXPECTED_PAGINATION_CLASSES: dict[str, str] = {
    "list_campaigns": "PG-A",
    "list_ad_groups": "PG-A",
    "list_creatives": "PG-B",
}

REPORT_SAMPLE: dict[str, Any] = {
    "advertiser_id": "advertiser-1",
    "name": "July lead report",
    "recipient_emails": ["reports@example.test"],
    "dimension_granularity": ["CAMPAIGN"],
    "time_granularity": ["WEEK"],
    "metrics": ["SPEND", "CLICKS", "CONVERSIONS"],
    "start_time": "2026-07-01",
    "end_time": "2026-07-31",
}
CAMPAIGN_SAMPLE: dict[str, Any] = {
    "advertiser_id": "advertiser-1",
    "name": "Local injury leads",
    "objective": "CONSIDERATION",
}
AD_GROUP_SAMPLE: dict[str, Any] = {
    "advertiser_id": "advertiser-1",
    "campaign_id": "campaign-1",
    "name": "Brooklyn ZIPs",
    "placements": ["FEED"],
    "bid": {"pricing_type": "CPM", "amount": "USD 10"},
    "budget": {"budget_type": "DAILY_CAP_MONEY", "amount": "USD 100"},
    "start_time": "2026-08-10T09:00:00-04:00[America/New_York]",
}
WRITE_SAMPLES: dict[str, dict[str, Any]] = {
    "create_report": REPORT_SAMPLE,
    "create_campaign": CAMPAIGN_SAMPLE,
    "experimental_create_ad_group": AD_GROUP_SAMPLE,
}
PROMPT_SAMPLES: dict[str, dict[str, str]] = {
    "account_access_check": {},
    "campaign_performance_review": {
        "advertiser_id": "advertiser-1",
        "start_date": "2026-07-01",
        "end_date": "2026-07-31",
    },
    "service_area_zip_check": {"zip_codes": "10001, 11201, 11215"},
    "creative_review_status": {"advertiser_id": "advertiser-1"},
    "email_performance_report": {
        "advertiser_id": "advertiser-1",
        "start_date": "2026-07-01",
        "end_date": "2026-07-31",
        "recipient_emails": "reports@example.test, partner@example.test",
    },
}
PROBE_STATUS = {
    "AUTH_FAILED": 401,
    "PERMISSION_DENIED": 403,
    "NOT_FOUND": 404,
    "VALIDATION_ERROR": 422,
    "RATE_LIMITED": 429,
    "UPSTREAM_ERROR": 503,
    "UNSUPPORTED": 501,
}


@pytest.fixture
def settings() -> Settings:
    return Settings(access_token=TEST_TOKEN, base_url=TEST_BASE_URL)


@pytest.fixture(autouse=True)
def configured_tool_client(settings: Settings) -> None:
    configure_client(
        NextdoorAdsClient(
            settings,
            max_retries=0,
            backoff_base_seconds=0,
        )
    )


class ContractApp:
    """The in-process server and session behind one recording mock vendor."""

    stdio = "nextdoorads_mcp.server:cli"
    stdio_env = {"NEXTDOOR_ADS_ACCESS_TOKEN": "synthetic-offline-token"}  # noqa: RUF012
    prompt_samples = PROMPT_SAMPLES
    tool_samples = WRITE_SAMPLES
    metadata = {  # noqa: RUF012
        name: {"group": group, "pagination": TOOL_PAGINATION.get(name)}
        for name, group in TOOL_GROUPS.items()
    }

    def __init__(self, client: Client) -> None:
        self.server = server_module.mcp
        self.client = client
        self.requests: list[httpx.Request] = []
        self.mutations: list[str] = []
        self.failure: tuple[str, str] | None = None

    def respond(self, request: httpx.Request) -> httpx.Response:
        """Record each vendor request; any request that is not a GET counts as a mutation."""
        self.requests.append(request)
        if request.method != "GET":
            self.mutations.append(f"{request.method} {request.url.path}")
        if self.failure is None:
            return httpx.Response(200, json={"id": "synthetic-1"})
        code, marker = self.failure
        if code == "TIMEOUT":
            raise httpx.ReadTimeout(marker, request=request)
        return httpx.Response(
            PROBE_STATUS[code],
            json={"message": marker, "detail": f"Authorization: Bearer {marker}"},
        )

    async def error_probe(self, code: str, marker: str) -> str:
        """Fail one real tool call with the given class and return the public error text."""
        self.failure = (code, marker)
        try:
            result = await self.client.call_tool(
                "get_advertiser", {"advertiser_id": "advertiser-1"}
            )
        finally:
            self.failure = None
        assert result.is_error
        return result.content[0].text


ContractFactory = Callable[[dict[str, Any]], AbstractAsyncContextManager[ContractApp]]


@pytest.fixture
def gold_adapter(settings: Settings) -> ContractFactory:
    """Offline adapter for the shared contract: real server, mock vendor, no sockets."""

    @asynccontextmanager
    async def factory(_contract: dict[str, Any]) -> AsyncIterator[ContractApp]:
        assert ContractApp.metadata["list_campaigns"]["pagination"]["class"] == "PG-A"
        assert ContractApp.metadata["list_ad_groups"]["pagination"]["class"] == "PG-A"
        assert ContractApp.metadata["list_creatives"]["pagination"]["class"] == "PG-B"
        assert {
            name: entry["pagination"]["class"]
            for name, entry in ContractApp.metadata.items()
            if entry["pagination"] is not None
        } == EXPECTED_PAGINATION_CLASSES
        previous = server_module._client
        async with Client(server_module.mcp) as client:
            app = ContractApp(client)
            configure_client(
                NextdoorAdsClient(
                    settings,
                    max_retries=0,
                    backoff_base_seconds=0,
                    transport=httpx.MockTransport(app.respond),
                )
            )
            try:
                yield app
            finally:
                server_module._client = previous

    return factory
