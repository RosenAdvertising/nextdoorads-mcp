"""Lazy client creation and a safe boundary for MCP tool failures."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError

from nextdoorads_mcp.client import NextdoorAdsAPIError, NextdoorAdsClient
from nextdoorads_mcp.config import ConfigError, Settings
from nextdoorads_mcp.constants import ERROR_CODES
from nextdoorads_mcp.paths import validate_path_arguments

CONFIGURATION_HELP = (
    "nextdoorads is not configured or its configuration is invalid. "
    "Set NEXTDOOR_ADS_ACCESS_TOKEN. "
    "Run nextdoorads-mcp-setup for instructions, then restart the MCP server."
)

# Every public failure reads "CODE: what happened. What to do next." with fixed text.
AUTH_FAILED_MESSAGE = (
    "AUTH_FAILED: Nextdoor Ads rejected the access token. "
    "Check NEXTDOOR_ADS_ACCESS_TOKEN with nextdoorads-mcp-setup, then restart the server."
)
PERMISSION_DENIED_MESSAGE = (
    "PERMISSION_DENIED: Nextdoor Ads denied access to this advertiser or operation. "
    "Check the account permissions and API approval behind this token."
)
NOT_FOUND_MESSAGE = (
    "NOT_FOUND: Nextdoor Ads found no record for that ID. "
    "Check the ID and whether this login can see the advertiser."
)
REQUEST_REJECTED_MESSAGE = (
    "VALIDATION_ERROR: Nextdoor Ads rejected the request or returned an unreadable response. "
    "Check the inputs and the account's API configuration."
)
INVALID_INPUT_MESSAGE = (
    "VALIDATION_ERROR: Invalid tool input or response. "
    "Check the tool schema and the supplied values."
)
# Reads reach these two after the automatic retries; a write reaches them on its only attempt.
RATE_LIMITED_MESSAGE = (
    "RATE_LIMITED: Nextdoor Ads rate limit reached. "
    "Reads were already retried and writes are sent once, so wait a minute and check whether "
    "any write completed before repeating it."
)
UPSTREAM_MESSAGE = (
    "UPSTREAM_ERROR: Nextdoor Ads service error. "
    "Reads were already retried and writes are sent once, so check whether any write completed "
    "before repeating it."
)
CONNECTION_MESSAGE = (
    "UPSTREAM_ERROR: Connection to Nextdoor Ads failed, so the outcome is unknown. "
    "Check connectivity and whether any write completed before retrying."
)
UNREADABLE_MESSAGE = (
    "UPSTREAM_ERROR: The operation could not be completed. "
    "Check configuration and service availability, then check whether any write completed "
    "before retrying."
)
TIMEOUT_MESSAGE = (
    "TIMEOUT: The request to Nextdoor Ads timed out, so the outcome is unknown. "
    "Check whether any write completed before retrying."
)
UNSUPPORTED_MESSAGE = (
    "UNSUPPORTED: Nextdoor Ads does not support this operation for this account or endpoint. "
    "Check the account's API approval and whether the tool is marked experimental."
)
UNKNOWN_TOOL_MESSAGE = (
    "UNSUPPORTED: This server has no tool by that name. "
    "Check the registered tool names and retry with one of them."
)
CONFIRM_TYPE_MESSAGE = (
    "VALIDATION_ERROR: confirm must be the JSON boolean true or false. "
    "Omit confirm to preview the write, then send confirm=true only after the user approves."
)
ARGUMENTS_TYPE_MESSAGE = (
    "VALIDATION_ERROR: Tool arguments must be a JSON object. "
    "Send the parameters as named fields, or omit arguments for a tool that takes none."
)

_TIMEOUT_STATUSES = frozenset({408, 504})
_UNSUPPORTED_STATUSES = frozenset({405, 501})


class LazyClient:
    """Create a client only on tool use, never during initialize or tools/list."""

    def __init__(self) -> None:
        self._client: NextdoorAdsClient | None = None

    def __getattr__(self, name: str) -> Any:
        if self._client is None:
            self._client = NextdoorAdsClient(Settings.from_env())
        return getattr(self._client, name)

    async def __aenter__(self) -> LazyClient:
        return self

    async def __aexit__(self, *_args: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._client is not None:
            close = getattr(self._client, "aclose", None)
            if close is not None:
                await close()
            self._client = None


def validation_error(problem: str, next_step: str) -> ToolError:
    """Build a VALIDATION_ERROR from fixed, caller-authored sentences."""
    return ToolError(f"VALIDATION_ERROR: {problem} {next_step}")


def is_coded(message: str) -> bool:
    """Report whether a message already starts with a published error code."""
    return message.partition(": ")[0] in ERROR_CODES


def _status_message(status: object) -> str:
    if status == 401:
        return AUTH_FAILED_MESSAGE
    if status == 403:
        return PERMISSION_DENIED_MESSAGE
    if status == 404:
        return NOT_FOUND_MESSAGE
    if status == 429:
        return RATE_LIMITED_MESSAGE
    if status in _TIMEOUT_STATUSES:
        return TIMEOUT_MESSAGE
    if status in _UNSUPPORTED_STATUSES:
        return UNSUPPORTED_MESSAGE
    if isinstance(status, int) and 500 <= status <= 599:
        return UPSTREAM_MESSAGE
    return REQUEST_REJECTED_MESSAGE


def safe_error(exc: Exception) -> ToolError:
    """Map error types/status codes; never interpolate exception or vendor text."""
    if isinstance(exc, ConfigError):
        return ToolError(f"AUTH_FAILED: {CONFIGURATION_HELP}")
    if isinstance(exc, NextdoorAdsAPIError):
        return ToolError(_status_message(exc.status_code))
    if isinstance(exc, httpx.TimeoutException):
        return ToolError(TIMEOUT_MESSAGE)
    if isinstance(exc, httpx.RequestError):
        return ToolError(CONNECTION_MESSAGE)
    if type(exc) is ToolError:
        message = str(exc)
        if is_coded(message):
            return exc
        if message.startswith("Unknown tool"):
            return ToolError(UNKNOWN_TOOL_MESSAGE)
        return ToolError(UNREADABLE_MESSAGE)
    if isinstance(exc, ValueError):
        return ToolError(INVALID_INPUT_MESSAGE)
    return ToolError(UNREADABLE_MESSAGE)


def validate_confirm_argument(arguments: dict[str, Any]) -> None:
    """Reject a non-boolean confirm before the SDK can coerce it into approval.

    The SDK validates in lax mode, where "true", "yes" and 1 all become True. This runs
    first, on the raw arguments of every tool call, so no write can be approved that way.
    """
    if "confirm" in arguments and type(arguments["confirm"]) is not bool:
        raise ToolError(CONFIRM_TYPE_MESSAGE)


class SafeMCPServer(MCPServer):
    """Translate failures before the SDK logs or returns their private details."""

    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None, context: Any = None
    ) -> Any:
        """Run one tool, treating omitted or null arguments as an empty object.

        Every check sits inside the try block, so a missing or malformed arguments value
        becomes a coded error rather than an unhandled exception.
        """
        try:
            if arguments is None:
                arguments = {}
            elif not isinstance(arguments, Mapping):
                raise ToolError(ARGUMENTS_TYPE_MESSAGE)
            else:
                arguments = dict(arguments)
            validate_confirm_argument(arguments)
            validate_path_arguments(name, arguments)
            return await super().call_tool(name, arguments, context)
        except UnexpectedToolError as exc:
            raise safe_error(exc.__cause__ or exc) from None
        except ToolError as exc:
            # The SDK wraps deliberate ToolErrors; classify the original typed failure.
            raise safe_error(exc.__cause__ or exc) from None
        except Exception as exc:
            raise safe_error(exc) from None
