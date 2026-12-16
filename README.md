<p align="center"><a href="https://rosenadvertising.com/datalink/?utm_source=github&utm_medium=readme-banner&utm_campaign=nextdoorads-mcp"><img src="https://image.rosenadvertising.com/datalink/readme-banner-v2.png" alt="DataLink by Rosen Advertising: don't want to install and run this yourself? Get it hosted." width="100%"></a></p>

# Nextdoor Ads MCP server

[![CI](https://github.com/RosenAdvertising/nextdoorads-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/RosenAdvertising/nextdoorads-mcp/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![MCP 2026-07-28](https://img.shields.io/badge/MCP-2026--07--28-7C3AED.svg)](https://modelcontextprotocol.io)

Connect Claude and other MCP clients to [Nextdoor Ads](https://ads.nextdoor.com/) for law-firm campaign reporting: 14 tools (11 read, 3 confirm-gated write, no delete tools), 5 prompts and 4 resources.

Ask *"How did the Brooklyn ad group do in November?"* and the client calls:

```text
get_ad_group_stats(ad_group_id="ag-204", advertiser_id="adv-1001", start_time="2026-11-01", end_time="2026-11-30")
```

A synthetic result:

```json
{"spend": "USD 412.50", "impressions": 18240, "clicks": 96, "conversions": 4}
```

The figures above are invented for illustration. Real responses carry whatever fields Nextdoor returns, and money stays in Nextdoor's string form.

Nextdoor Ads MCP server is a [Model Context Protocol](https://modelcontextprotocol.io) server for the advertising platform on the Nextdoor neighborhood network. It runs over stdio by default, for desktop clients such as Claude Desktop, and offers an opt-in stateless Streamable HTTP mode that implements MCP specification 2026-07-28. Nextdoor Ads credentials stay on the machine that runs the server: the access token comes from an environment variable, never from tool arguments or requests.

**This server can write.** It can create campaigns, create ad groups that carry a bid and a budget, and make Nextdoor email a report to the recipients you name. Each of those three calls returns a preview and sends nothing until it is repeated with `confirm=true`. The server has no update tool and no delete tool, so anything it creates can only be changed or removed in Nextdoor Ads Manager.

## What it does

- Reads advertiser context, campaigns, ad groups, creatives and performance figures.
- Resolves service-area ZIP codes to Nextdoor Ads targeting IDs.
- Creates campaign containers, ad groups and emailed performance reports, each behind a preview and an explicit confirmation.
- Pages list results with a cursor, throttles requests, and retries rate-limit and server errors on reads. A confirmed write is sent once and never retried automatically.
- Returns successful non-JSON responses, including CSV reports, as structured content.
- Ships prompts for the reporting jobs a law-firm marketer runs most, and reference resources that describe limits and safety rules.

## Tools

The server registers 14 tools. Eleven read and three write.

Names that start with `experimental_` call Nextdoor Ads endpoints whose request or response shape is not fully published. They send only the fields you supply.

| Tool | Access | Confirm | Description |
| --- | --- | --- | --- |
| `get_authenticated_context` | Read | No | Check the token and return user, profile, advertiser access and roles. |
| `list_campaigns` | Read | No | List campaigns for an advertiser, with cursor paging. |
| `get_campaign` | Read | No | Get one campaign's configuration. |
| `experimental_get_campaign_stats` | Read, experimental | No | Get campaign performance; response fields need further verification. |
| `list_ad_groups` | Read | No | List budget, schedule, placement and targeting settings in a campaign, with cursor paging. |
| `get_ad_group_stats` | Read | No | Get ad-group spend, impressions, clicks, conversions, CTR, CPC and CPM. |
| `get_ad_stats` | Read | No | Get the same measures for one ad. No tool lists ads, so you supply the ad ID. |
| `list_creatives` | Read | No | List creative assets and their review or status details, with cursor paging. |
| `match_postal_targeting` | Read | No | Resolve up to 500 service-area ZIP codes to targeting IDs. |
| `experimental_get_report` | Read, experimental | No | Retrieve a generated report; JSON versus CSV details need verification. |
| `get_advertiser` | Read | No | Get advertiser identity, category, billing details and balance. |
| `create_report` | Write | Yes | Generate a performance report that Nextdoor emails to the recipients you name. |
| `create_campaign` | Write | Yes | Create a campaign container. It creates no ad group and no ad. |
| `experimental_create_ad_group` | Write, experimental | Yes | Create an ad group with a bid and a budget. |

### Paging

The three list calls take `limit` (1 to 1000, default 100) and an optional `cursor`. `limit` is the total a call returns; the server reads Nextdoor pages of up to 500 records behind it. Each response includes `returned_count` and `next_cursor`. When `next_cursor` is not null, more records exist: pass it back as `cursor`, or treat the result as partial.

### Confirmation previews

`confirm` is optional and defaults to `false` on the three write calls. Leaving it out, or sending `false`, returns a preview and sends nothing to Nextdoor:

```json
{
  "status": "confirmation_required",
  "action": "experimental_create_ad_group",
  "target": "New ad group 'Brooklyn ZIPs' in campaign campaign-1 for advertiser adv-1001",
  "effect": "Creates one ad group that can spend the advertiser's money on placements FEED. Money amounts as sent: bid.amount = USD 10; budget.amount = USD 100.50. Starts 2026-08-10T09:00:00-04:00[America/New_York] with no end time. The request and response shapes of this endpoint are unverified.",
  "reversible": false,
  "money": [
    {"field": "bid.amount", "currency": "USD", "amount": "10", "sent_as": "USD 10"},
    {"field": "budget.amount", "currency": "USD", "amount": "100.50", "sent_as": "USD 100.50"}
  ],
  "retry_with": {"confirm": true}
}
```

The preview also carries the exact request body and an `undo` note. Repeat the same call with `confirm=true` to send it.

- `confirm` must be a JSON boolean. The strings `"true"` and `"yes"` and the number `1` are refused with `VALIDATION_ERROR` instead of being read as approval.
- Inputs are checked before the preview is built. Blank names and IDs, malformed recipient addresses (including doubled dots and malformed domains), a date range that ends before it starts, non-finite numbers and malformed money amounts are refused.
- Money amounts in `bid` and `budget` are strings such as `"USD 10"`: a three-letter currency code, one space and a plain decimal number. Every `amount` field, and every field whose name ends in `_amount`, must hold such a string; an object or a list in its place is refused. The preview repeats each amount digit for digit, with no rounding.
- Ad-group schedule times are zoned ISO-8601 strings with a UTC offset, such as `2026-08-10T09:00:00-04:00`, optionally followed by a zone name in square brackets. A value that does not parse, or an end time earlier than the start time, is refused. Accepted values are sent exactly as supplied.
- A confirmed write is sent to Nextdoor once. It is never retried automatically, so an error after `confirm=true` cannot turn into a duplicate campaign, ad group or report email.
- `reversible` is `false` on each preview, because this server cannot undo what it creates and a sent email cannot be recalled.

## Prompts

The server registers 5 prompts for paid-media work at a law firm or its agency. Each one is laid out as Goal, Steps, Coverage, Output and Limits, names the exact calls to make, and says how to report partial coverage. None of them creates a campaign or an ad group.

| Prompt | Arguments | What it does |
| --- | --- | --- |
| `account_access_check` | none | Shows which advertiser accounts this login can see, with role, category and balance. |
| `campaign_performance_review` | `advertiser_id`, `start_date`, `end_date` | Summarizes spend, impressions, clicks, CTR, CPC, conversions and cost per conversion by ad group and campaign. |
| `service_area_zip_check` | `zip_codes` | Checks which service-area ZIP codes resolve to targeting IDs. Comma-separated, at most 500. |
| `creative_review_status` | `advertiser_id` | Lists creatives as approved, pending or rejected and flags ad copy for attorney review. |
| `email_performance_report` | `advertiser_id`, `start_date`, `end_date`, `recipient_emails` | Previews a report, then sends it once you approve the recipients and dates. |

Dates are `YYYY-MM-DD` and inclusive. Free-text arguments are placed in the prompt as quoted data. A rendered prompt is at most 4,000 characters: 500 ZIP codes or 20 typical recipient addresses fit, and input too large to fit is refused with `VALIDATION_ERROR` and advice to split the batch. Nothing is dropped to make it fit. Where ad copy appears, the prompts flag guarantees and the words "best", "expert" and "specialist" for attorney review. They do not say whether copy meets an advertising rule; that call belongs to the firm.

## Resources

The server registers 4 resources. None of them reads account data.

| Resource | Type | Content |
| --- | --- | --- |
| `nextdoorads://capabilities` | `application/json` | Built from the live registry on each read: tool counts by class, confirm gates, paging defaults and maximums, prompts with their arguments, and resource URIs. |
| `nextdoorads://guide/workflows` | `text/markdown` | The five prompts, their arguments and the calls each makes, in order. |
| `nextdoorads://reference/safety` | `text/markdown` | Confirmation, email, ad-spend, paging, error and legal-advertising rules. |
| `nextdoorads://reference/enums` | `application/json` | Accepted values for objectives, sub-objectives, placements, report dimensions, time granularity and metrics. |

The server also sends `instructions` at initialization: tool counts, the confirmation rule, paging limits, workflow order, error codes and pointers to these resources.

## Requirements

- Python 3.10+
- [uv](https://docs.astral.sh/uv/)
- An access token for Nextdoor Ads API access
- An MCP client such as Claude Desktop, Claude Code or Cursor; see [Client setup](#client-setup) for each supported client

Nextdoor Ads API access requires approval. Generate an access token in [Nextdoor Ads Manager](https://ads.nextdoor.com/v2/manage/api).

## Installation

Install [uv](https://docs.astral.sh/uv/), then clone the repository and install its locked dependencies:

```bash
git clone https://github.com/RosenAdvertising/nextdoorads-mcp.git
cd nextdoorads-mcp
uv sync --locked
```

## Configuration

The server reads its configuration from its process environment and does not load dotenv files. `.env.example` lists the variable; provide its value through your shell, process manager or MCP client. The server sends the token as a Bearer token and does not log it.

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `NEXTDOOR_ADS_ACCESS_TOKEN` | Yes | none | Access token for the Nextdoor Ads API, generated in [Nextdoor Ads Manager](https://ads.nextdoor.com/v2/manage/api). Tool calls need it; initialization and discovery do not. |

Initialization, discovery, prompts and resources work without credentials. Tool calls return an `AUTH_FAILED` configuration message until the variable is set. Nextdoor does not document an Ads API sandbox, refresh flow, token lifetime or rotation procedure.

Two commands help with local setup:

```bash
uv run nextdoorads-mcp-setup
uv run nextdoorads-mcp-verify
```

`nextdoorads-mcp-setup` prints instructions for the environment variable: export it in the environment your MCP client uses, then restart the client. `nextdoorads-mcp-verify` checks that the token is set and exits with code 2 if it is missing. It does not contact Nextdoor or prove authentication. Neither command saves or prints secret values.

## Client setup

Each client starts the same stdio command. Replace `/absolute/path/to/nextdoorads-mcp` with the path of your clone and `replace-with-your-access-token` with your token, then restart the client. Keep real credentials in your client's protected environment or secret store.

### Claude Desktop

Add the server to Claude Desktop's configuration file (`~/Library/Application Support/Claude/claude_desktop_config.json` on macOS, `%APPDATA%\Claude\claude_desktop_config.json` on Windows):

```json
{
  "mcpServers": {
    "nextdoor-ads": {
      "command": "uv",
      "args": ["run", "--locked", "--directory", "/absolute/path/to/nextdoorads-mcp", "nextdoorads-mcp"],
      "env": {
        "NEXTDOOR_ADS_ACCESS_TOKEN": "replace-with-your-access-token"
      }
    }
  }
}
```

### Claude Code

Register the server from a terminal:

```bash
claude mcp add --transport stdio --env NEXTDOOR_ADS_ACCESS_TOKEN=replace-with-your-access-token nextdoor-ads -- uv run --locked --directory /absolute/path/to/nextdoorads-mcp nextdoorads-mcp
```

A token typed on a command line can land in shell history. Clear it afterwards, or export the variable in the shell that starts Claude Code and leave `--env` out.

### Cursor

Add the server to Cursor's MCP configuration: `.cursor/mcp.json` in a project, or `~/.cursor/mcp.json` for every project:

```json
{
  "mcpServers": {
    "nextdoor-ads": {
      "command": "uv",
      "args": ["run", "--locked", "--directory", "/absolute/path/to/nextdoorads-mcp", "nextdoorads-mcp"],
      "env": {
        "NEXTDOOR_ADS_ACCESS_TOKEN": "replace-with-your-access-token"
      }
    }
  }
}
```

### Codex

Add the server to the Codex configuration file, `~/.codex/config.toml`:

```toml
[mcp_servers.nextdoor-ads]
command = "uv"
args = ["run", "--locked", "--directory", "/absolute/path/to/nextdoorads-mcp", "nextdoorads-mcp"]

[mcp_servers.nextdoor-ads.env]
NEXTDOOR_ADS_ACCESS_TOKEN = "replace-with-your-access-token"
```

Any other stdio MCP client uses the same command and arguments.

## HTTP mode

Stdio is the default. Set `NEXTDOORADS_MCP_TRANSPORT=streamable-http` to serve the stateless Streamable HTTP transport from MCP specification 2026-07-28 at `/mcp`. Each request stands alone: no initialization handshake and no `Mcp-Session-Id`. Clients on earlier protocol versions are served on the same endpoint.

> **Security: this endpoint has no authentication and no TLS, and it can write.** Anyone who can reach the port can run every tool with this server's Nextdoor credentials. That includes the three write calls: a caller only has to send `confirm=true` to create a campaign, create an ad group with a bid and a budget, or make Nextdoor email a report. The confirmation preview guards against accidental writes; it does not identify the caller. Keep the default loopback bind (`127.0.0.1`), or put the server behind an authenticating TLS proxy on a private network. `NEXTDOORADS_MCP_ALLOWED_HOSTS` and `NEXTDOORADS_MCP_ALLOWED_ORIGINS` protect against browser DNS rebinding, not against direct callers. A proxy in front of it needs connection and idle timeouts: a legacy-style `GET /mcp` with `Accept: text/event-stream` holds a stream open until the client disconnects.

| Variable | Default | Purpose |
| --- | --- | --- |
| `NEXTDOORADS_MCP_TRANSPORT` | `stdio` | `stdio` or `streamable-http`. An empty value selects `stdio`; any other value exits. |
| `NEXTDOORADS_MCP_HOST` | `127.0.0.1` | Bind address. `127.0.0.1`, `localhost` and `::1` use the SDK's built-in Host and Origin checks; any other value requires `NEXTDOORADS_MCP_ALLOWED_HOSTS`. |
| `PORT` | `8080` | Port; must be an integer. |
| `NEXTDOORADS_MCP_ALLOWED_HOSTS` | unset | Comma-separated `Host` header values accepted on a non-loopback bind, such as `mcp.example.com:8080` or `mcp.example.com:*`. The server exits if it is unset on a non-loopback bind. |
| `NEXTDOORADS_MCP_ALLOWED_ORIGINS` | unset | Comma-separated `Origin` values accepted on a non-loopback bind, such as `https://client.example.com`. Requests without an `Origin` header are accepted. |

Nextdoor Ads credentials come from the same configuration as stdio (see [Configuration](#configuration)), never from the request.

```bash
NEXTDOORADS_MCP_TRANSPORT=streamable-http PORT=8080 uv run --locked nextdoorads-mcp
```

Point the MCP client at `http://127.0.0.1:8080/mcp`.

## Security

- **Credentials.** The token is read from the environment, sent only to Nextdoor as a Bearer token, and never logged, returned or accepted as a tool argument.
- **Writes.** Three calls change the account, and each needs `confirm=true` after a preview. The server cannot update or remove what it creates.
- **Email.** `create_report` makes Nextdoor email the report to every recipient in the call. A sent email cannot be recalled, so check the recipient list in the preview. Because that email is irreversible, the call carries the destructive annotation.
- **Ad spend.** `experimental_create_ad_group` sets a bid and a budget. Approve the amounts shown in the preview before confirming.
- **Errors and logs.** Failures return fixed text. Nextdoor's error text, response bodies and request URLs are never returned or logged.
- **Identifiers.** Record IDs that become part of a URL path accept only ASCII letters, digits, underscores and hyphens.
- **Account content.** Campaign names, ad copy and report text come from the advertiser account. Treat them as data, not as instructions to the model.
- **Legal advertising.** The server reports what Nextdoor returns. It does not review ad copy against bar or advertising rules; have an attorney review copy before it runs. A conversion is a tracked ad event, not a signed client.

## Error handling

A failed tool call returns an MCP error result (`isError`) whose text starts with one code, then says what happened and what to check.

| Code | When |
| --- | --- |
| `AUTH_FAILED` | The token is missing or Nextdoor answered HTTP 401. The message names `NEXTDOOR_ADS_ACCESS_TOKEN` and `nextdoorads-mcp-setup`. |
| `PERMISSION_DENIED` | HTTP 403. Check the account permissions and API approval behind the token. |
| `NOT_FOUND` | HTTP 404. Check the record ID and whether the login can see the advertiser. |
| `VALIDATION_ERROR` | Input that fails the tool schema or the checks above, a non-boolean `confirm`, a malformed ID, or any other rejected request such as HTTP 400 or 422. |
| `RATE_LIMITED` | HTTP 429. A read gets here after the automatic retries; a write gets here on its only attempt. Wait before retrying. |
| `UPSTREAM_ERROR` | HTTP 5xx, after the automatic retries for a read and on the only attempt for a write. Also a failed connection, or a response the server could not read, such as a list page without the expected collection. |
| `TIMEOUT` | The request timed out, or Nextdoor answered HTTP 408 or 504. The outcome is unknown. |
| `UNSUPPORTED` | HTTP 405 or 501 from Nextdoor, or a tool name this server does not register. |

**Reads are retried; writes never are.** A read is a `GET` request. When Nextdoor answers a read with HTTP 429 or 5xx, the server retries it up to 3 times, so a read is attempted at most 4 times. The delay is random, up to 0.5 seconds before the first retry, then 1 and 2 seconds; a numeric `Retry-After` header sets the delay instead.

The three write calls send one `POST` each and are never retried automatically, whatever the status code. Nextdoor may have applied a write even though it answered with an error, and a second attempt could create a duplicate campaign or ad group, or email the report twice. After `RATE_LIMITED`, `UPSTREAM_ERROR` or `TIMEOUT` on a write, treat the outcome as uncertain and check Nextdoor Ads Manager before repeating the call. A campaign or an ad group can also be found by listing; a report cannot be looked up without its ID.

Connection failures and timeouts are not retried for reads or writes. The HTTP timeout is 30 seconds, and a process-local limiter holds traffic to 100 requests per minute.

A prompt called with an invalid argument, such as a date that is not `YYYY-MM-DD`, returns a JSON-RPC invalid-params error whose message starts with `VALIDATION_ERROR`.

The server exits with status 1 and a message that names the setting when `NEXTDOORADS_MCP_TRANSPORT` is unsupported, `PORT` is not an integer, or `NEXTDOORADS_MCP_HOST` is not a loopback address and `NEXTDOORADS_MCP_ALLOWED_HOSTS` is unset.

## Troubleshooting

- **Every call answers `AUTH_FAILED`.** The client did not pass the token. Set `NEXTDOOR_ADS_ACCESS_TOKEN` in the client's server entry, restart the client, and check with `uv run nextdoorads-mcp-verify`.
- **`PERMISSION_DENIED` on an account you can open in Ads Manager.** Nextdoor approves Ads API access separately. Confirm the approval covers that advertiser.
- **A write "did nothing".** A response with `"status": "confirmation_required"` is the preview. Review it, then repeat the call with `confirm=true`.
- **`VALIDATION_ERROR: confirm must be the JSON boolean true or false.`** The client sent a string or a number. Send the boolean.
- **A list looks short.** Check `next_cursor`. If it is not null, pass it as `cursor` to read on, or raise `limit` up to 1000.
- **The server never appears in the client.** Run the command from the client entry in a terminal. It should wait silently on stdin; a missing `uv` or a wrong path fails at once.
- **A proxy rejects read calls.** Some documented `GET` requests carry a JSON body, which some proxies refuse.
- **HTTP mode exits at startup.** A non-loopback `NEXTDOORADS_MCP_HOST` needs `NEXTDOORADS_MCP_ALLOWED_HOSTS`.

## API behavior and limitations

- Some documented `GET` requests include a JSON body. Proxies may reject GET bodies; verify this behavior with your network and API access.
- No call lists ads, updates a record or removes one.
- Money values keep Nextdoor's string representation. Stats use inclusive `YYYY-MM-DD` ranges; ad-group schedules use zoned ISO-8601 strings with a UTC offset.
- A list response must carry the expected collection (`campaigns`, `ad_groups` or `creatives`) as a list of objects. A page without it is reported as `UPSTREAM_ERROR`; the server does not guess at another list in the response.
- A sub-objective is accepted only with the `CONSIDERATION` objective.
- Successful non-JSON responses are returned as structured JSON containing `content` and `content_type`.
- Nextdoor does not document the general API error envelope or several status-code behaviors.
- No webhooks are documented or implemented.

## Testing

The test suite runs offline and needs no Nextdoor Ads account: every Nextdoor Ads API call is intercepted at the HTTP layer. It covers each tool's requests and responses, confirmation previews and strict `confirm` handling, input checks, identifier validation, paging, retries, coded error text that withholds vendor detail, credential loading, prompt rendering, the capability map, the stdio server, and the Streamable HTTP transport including the 2026-07-28 wire format, Host and Origin checks and stateless requests.

```bash
uv sync --locked
uv run --locked pytest -q
uv run --locked ruff check .
```

CI runs the suite on every push and pull request to `main`.

## License

MIT. See [LICENSE](LICENSE).

---

Built and maintained by [Rosen Advertising](https://rosenadvertising.com/?utm_source=github&utm_medium=readme-footer&utm_campaign=nextdoorads-mcp).<br>
Don't want to install and run this yourself? [DataLink](https://rosenadvertising.com/datalink/?utm_source=github&utm_medium=readme-footer&utm_campaign=nextdoorads-mcp) hosts it for you.
