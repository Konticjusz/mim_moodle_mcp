# mim-moodle-mcp

Strictly **read-only** [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) server for **MIM UW Moodle** (`https://moodle.mimuw.edu.pl/`), designed to run persistently on a private/LAN machine with **[OpenAI Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)** (`openai/tunnel-client`), direct LAN Streamable HTTP, or local `stdio`.

## Read-Only Guarantees

- **Hardcoded Moodle function allowlist (`READ_ONLY_FUNCTIONS`)**: every call to `/webservice/rest/server.php` is checked before any network request is sent. All write, submit, post, delete, and even read-receipt (`*_view_*`, `*_mark_*`) functions are blocked.
- **MCP read-only tool annotations**: every exposed tool declares `readOnlyHint=True`, `destructiveHint=False`, `idempotentHint=True`.
- **Private by default**: with OpenAI Secure MCP Tunnel, zero inbound ports are opened and the server stays completely off the public internet.
- **Token redaction**: `MOODLE_TOKEN` is sent only in POST form bodies and redacted from all error messages.

## Quick Start

### 1. Install dependencies
```bash
uv sync
```

### 2. Connect your MIMoodle account (CAS UW SSO)
First sign in to `https://moodle.mimuw.edu.pl/` via **Konto centralne (CAS UW)** in your browser, then run:
```bash
uv run mim-moodle-mcp login --open
```
On the confirmation page, right-click the *"Kliknij tutaj, aby uruchomić aplikację"* (*"Click here to launch the app"*) link → **Copy Link Address** (`moodlemobile://token=...`), and paste it into the prompt.

*(Note: on Moodle 4.5+, `https://moodle.mimuw.edu.pl/user/managetoken.php` does not display the plaintext mobile token — use it only if you want to **reset/revoke** an existing token.)*

To print `.env` lines for your persistent server:
```bash
uv run mim-moodle-mcp login --print-env --no-save
```

Verify available read-only API functions on your account:
```bash
uv run mim-moodle-mcp doctor
```

---

## Persistent Hosting with OpenAI Secure MCP Tunnel

Official guide: <https://developers.openai.com/api/docs/guides/secure-mcp-tunnels>

### Prerequisites in OpenAI Platform
1. Create a tunnel in [Platform tunnel settings](https://platform.openai.com/settings/organization/tunnels) to get your `CONTROL_PLANE_TUNNEL_ID` (`tunnel_...`).
2. Associate the tunnel with your Platform organization (and ChatGPT workspace if using ChatGPT Plugins).
3. Create a runtime API key (`CONTROL_PLANE_API_KEY`) in [Platform API keys](https://platform.openai.com/settings/organization/api-keys) with **Tunnels Read + Use** permissions.

### Option A: Docker Compose (recommended for Linux / Raspberry Pi / Mac home server)
`docker-compose.yml` runs both `mim-moodle-mcp` and OpenAI's official multi-arch `ghcr.io/openai/tunnel-client:latest` over a private Docker network (outbound HTTPS only, no public ports):

```bash
cp .env.example .env
chmod 600 .env
# Fill in MOODLE_TOKEN, CONTROL_PLANE_TUNNEL_ID, and CONTROL_PLANE_API_KEY in .env

docker compose up -d --build
```

Verify both services are healthy and polling:
```bash
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8080/readyz
docker compose logs -f tunnel-client
```

### Option B: `tunnel-client` binary + `stdio` (single persistent daemon, no HTTP port)
Download the latest `tunnel-client` binary from <https://github.com/openai/tunnel-client/releases/latest>, then initialize a `stdio` profile pointing at `mim-moodle-mcp`:

```bash
export CONTROL_PLANE_API_KEY="sk-..."

tunnel-client init \
  --sample sample_mcp_stdio_local \
  --profile mim-moodle \
  --tunnel-id tunnel_0123456789abcdef0123456789abcdef \
  --mcp-command "/opt/mim_moodle_mcp/.venv/bin/mim-moodle-mcp serve --transport stdio --env-file /opt/mim_moodle_mcp/.env"

tunnel-client doctor --profile mim-moodle --explain
tunnel-client run --profile mim-moodle
```

To keep it running persistently on Linux with `systemd`, see [deploy/openai-tunnel-client.service](deploy/openai-tunnel-client.service).

### Connect from OpenAI Responses API
Pass `tunnel_id` (not `server_url`) in your MCP tool definition:

```python
from openai import OpenAI

client = OpenAI()
resp = client.responses.create(
    model="gpt-5",
    input="Check what's new on my MIMoodle in the last 7 days and list upcoming deadlines.",
    tools=[
        {
            "type": "mcp",
            "server_label": "mim_moodle",
            "tunnel_id": "tunnel_0123456789abcdef0123456789abcdef",
            "require_approval": "never",
        }
    ],
)
print(resp.output_text)
```

### Connect from ChatGPT
While `tunnel-client` is running, open [ChatGPT Plugins](https://chatgpt.com/plugins) → **Add custom MCP server** → **Connection: Tunnel** → select your tunnel (or paste `tunnel_id`).

---

## Alternative: Direct LAN / Local Usage (without OpenAI Tunnel)
- **Local `stdio`**: `uv run mim-moodle-mcp serve --transport stdio`
- **Direct LAN Streamable HTTP**: set `MCP_API_KEY` (via `uv run mim-moodle-mcp gen-key`) and `MCP_HOST=0.0.0.0` in `.env`, then run `uv run mim-moodle-mcp serve --transport http --stateless` (or use [deploy/mim-moodle-mcp.service](deploy/mim-moodle-mcp.service)).

## Available Read-Only Tools

| Tool | Purpose |
|---|---|
| `get_whats_new` | One-call digest of new grades, forum discussions, updated assignments, course module changes, unread notifications, and upcoming deadlines |
| `get_account_info` | Authenticated MIMoodle user info and enabled read-only API capabilities |
| `list_courses` | Enrolled courses (`inprogress`, `future`, `past`, `all`, `favourites`, `hidden`) |
| `get_upcoming_events` | Upcoming Moodle calendar events |
| `get_action_events` | Actionable deadlines (timeline) sorted by due date |
| `get_calendar_month` | All calendar events for a given year/month |
| `list_assignments` | Assignments across courses with due dates, descriptions, and attachments |
| `get_assignment_status` | Read-only submission status, grade, and teacher feedback for an assignment |
| `list_quizzes` | Quizzes with open/close times and time limits |
| `get_course_grades` | Overall course grades across enrolled courses |
| `get_grade_items` | Detailed per-activity grades, percentages, feedback, and grading timestamps |
| `list_forums` | Forums (including Announcements / Ogłoszenia) across courses |
| `list_forum_discussions` | Recent discussions in a forum sorted by latest activity |
| `get_discussion_posts` | Full thread posts and attachments for a forum discussion |
| `get_course_contents` | Sections, files, and modules in a course |
| `get_notifications` | Moodle bell notifications (read-only; never marks read) |

## Development & Tests

```bash
uv run pytest
uv run ruff check src tests
```
