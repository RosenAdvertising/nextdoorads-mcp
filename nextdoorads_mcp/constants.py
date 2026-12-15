"""Shared limits, enum values, and tool metadata for the Nextdoor Ads MCP server."""

from __future__ import annotations

from typing import Any, Literal, get_args

# Paging. A list call returns up to `limit` records in total; the vendor caps one page.
DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 1000
MAX_PAGE_SIZE = 500
MAX_POSTAL_CODES = 500

# A rendered prompt longer than this is refused, never truncated.
MAX_PROMPT_CHARACTERS = 4000

# Retry behavior of the HTTP client, published in the instructions and safety reference.
# MAX_RETRIES applies to GET reads only. A write is sent once and never retried.
MAX_RETRIES = 3
REQUEST_TIMEOUT_SECONDS = 30.0
RATE_LIMIT_REQUESTS = 100
RATE_LIMIT_PERIOD_SECONDS = 60.0

Objective = Literal["AWARENESS", "CONSIDERATION", "CONVERSION"]
SubObjective = Literal["WEBSITE_VISITS", "LEAD_GENERATION"]
Placement = Literal["FEED", "FSF", "RHR"]
ReportDimension = Literal["CAMPAIGN", "AD_GROUP", "AD", "PLACEMENT"]
ReportTimeGranularity = Literal["DAY", "WEEK", "MONTH"]
ReportMetric = Literal[
    "CLICKS",
    "IMPRESSIONS",
    "CTR",
    "CONVERSIONS",
    "SPEND",
    "CPM",
    "CPC",
    "BILLABLE_SPEND",
]

SUB_OBJECTIVE_PARENT: Objective = "CONSIDERATION"

# Keyed by the tool parameter that accepts each value set.
ENUMS: dict[str, tuple[str, ...]] = {
    "objective": get_args(Objective),
    "sub_objective": get_args(SubObjective),
    "placements": get_args(Placement),
    "dimension_granularity": get_args(ReportDimension),
    "time_granularity": get_args(ReportTimeGranularity),
    "metrics": get_args(ReportMetric),
}

# Cursor paging shared by every list tool: `limit` bounds the total, `cursor` continues.
CURSOR_PAGINATION: dict[str, Any] = {
    "parameters": {
        "limit": {"default": DEFAULT_LIST_LIMIT, "maximum": MAX_LIST_LIMIT},
        "cursor": {"default": None},
    },
    "response_cursor": "next_cursor",
    "vendor_page_size": MAX_PAGE_SIZE,
}

# Paging class published for each list tool. The parameters and bounds above are shared.
PAGINATION_CLASSES: dict[str, str] = {
    "list_campaigns": "PG-A",
    "list_ad_groups": "PG-A",
    "list_creatives": "PG-B",
}

# The full paging entry served in the capability map, keyed by list tool.
TOOL_PAGINATION: dict[str, dict[str, Any]] = {
    name: {"class": paging_class, **CURSOR_PAGINATION}
    for name, paging_class in PAGINATION_CLASSES.items()
}

PAGINATED_TOOLS: tuple[str, ...] = tuple(PAGINATION_CLASSES)

TOOL_GROUPS: dict[str, str] = {
    "get_authenticated_context": "account",
    "get_advertiser": "account",
    "list_campaigns": "campaigns",
    "get_campaign": "campaigns",
    "create_campaign": "campaigns",
    "list_ad_groups": "ad-groups",
    "experimental_create_ad_group": "ad-groups",
    "experimental_get_campaign_stats": "performance",
    "get_ad_group_stats": "performance",
    "get_ad_stats": "performance",
    "list_creatives": "creatives",
    "match_postal_targeting": "targeting",
    "experimental_get_report": "reports",
    "create_report": "reports",
}

CONFIRM_GATED_TOOLS: frozenset[str] = frozenset(
    {"create_report", "create_campaign", "experimental_create_ad_group"}
)

ERROR_CODES: tuple[str, ...] = (
    "AUTH_FAILED",
    "PERMISSION_DENIED",
    "NOT_FOUND",
    "VALIDATION_ERROR",
    "RATE_LIMITED",
    "UPSTREAM_ERROR",
    "TIMEOUT",
    "UNSUPPORTED",
)
