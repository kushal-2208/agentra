# Agentra Shared System Contract

> **Purpose:** Single source of truth for database tables, status rules, REST API endpoints, WebSocket events, and cross-member code interfaces across all three laptops. Any change to a table, endpoint, or event format MUST update this document.

---

## 1. Architecture & Local URLs
**Owner: Member 1**

- **Backend URL:** `http://127.0.0.1:8000` (FastAPI + Uvicorn + PostgreSQL)
- **Frontend URL:** `http://localhost:5173` (React + Vite + Tailwind CSS v4)
- **Allowed CORS Origins:**
  - `http://localhost:5173`
  - `http://127.0.0.1:5173`
- **Pre-seeded Agents:**
  On startup, if the `agent` table is empty, the backend creates these 3 agents with status `"inactive"`, `cpu = 0.0`, `memory = 0.0`, `error_count = 0`, `last_heartbeat = null`, and creates one initial `statushistory` row per agent (`status = "inactive"`, `started_at = now (UTC)`, `ended_at = null`):
  1. `Support Bot` — Handles customer support Q&A prompts.
  2. `Data Analyzer` — Summarizes and analyzes structured metrics.
  3. `Code Helper` — Assists with code explanation and snippets.
- **Cross-OS / Windows Rules:**
  - All team laptops run Windows (commands written for Windows PowerShell without `&&`).
  - Subprocess spawning MUST use `sys.executable` and `pathlib.Path` computed from file location (`Path(__file__).resolve()`), never hard-coded `"python"` or relative working directory paths.
  - Run `uvicorn app.main:app --port 8000` **without** `--reload` when testing process Start/Stop/Restart on Windows so the reloader does not leave orphaned agent subprocesses.

---

## 2. Environment Variables (`.env`)
**Owner: Member 1**

- A `.env` file lives at the project root (`agentra/.env`) and is **never committed**.
- `.env.example` at the project root **is committed** and contains no real secrets.
- Both `backend/app/config.py` and `agents/agent.py` load the root `.env` using an explicit path computed from `Path(__file__).resolve()`, so execution works from any working directory.
- `config.validate_settings()` validates settings **at application startup** (not import time), stopping with a single clear message naming only the variable and allowed range without leaking secrets.

| Variable | Default | Allowed Range / Rule | Description |
| :--- | :--- | :--- | :--- |
| `DATABASE_URL` | *(required)* | Non-empty string | PostgreSQL connection URL for main DB (`postgresql+psycopg://USER:PASSWORD@localhost:5432/agentra`). URL-encode special password characters (`@`=`%40`, `:`=`%3A`, `/`=`%2F`, `#`=`%23`, `?`=`%3F`, `%`=`%25`). |
| `TEST_DATABASE_URL` | *(required for tests)* | Non-empty, ends with `_test`, differs from `DATABASE_URL` | PostgreSQL connection URL for tests (`postgresql+psycopg://USER:PASSWORD@localhost:5432/agentra_test`). |
| `LLM_PROVIDER` | `mock` | `mock`, `groq`, `gemini` | LLM client provider used by `agents/agent.py`. |
| `LLM_API_KEY` | `""` | Optional string | API key for Groq or Gemini. Empty in `mock` mode and `.env.example`. |
| `LLM_MODEL` | `openai/gpt-oss-20b` | Non-empty string | Model name used by the hosted LLM client. |
| `BEAT_EVERY` | `5` | Positive number | Seconds between agent `POST /heartbeat` calls in `agents/agent.py` (3s request timeout). |
| `TASK_EVERY` | `120` | Positive integer | Seconds between scheduled LLM calls in `agents/agent.py` when healthy. |
| `RETRY_AFTER_FAIL` | `30` | Positive integer | Seconds before retrying a failed LLM call in `agents/agent.py`. |
| `MOCK_FAIL_RATE` | `0.05` | `0.0` to `1.0` | Optional failure simulation rate when `LLM_PROVIDER=mock`. |
| `MOCK_DELAY` | `1` | Non-negative float | Optional simulated latency (seconds) when `LLM_PROVIDER=mock`. |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` | Root and Uvicorn log verbosity (falls back to `INFO`). All logs and tracebacks pass through `RedactingFormatter`. |
| `HEARTBEAT_TIMEOUT` | `15` | `>= 10` and strictly `> CHECK_INTERVAL` | Seconds without a heartbeat before an `active` agent is marked `fault`. |
| `CHECK_INTERVAL` | `5` | `>= 1` | Seconds between background timeout checker ticks. |
| `CHECKER_ENABLED` | `true` | Boolean flag | Enables (`true`) or disables (`false`) the background checker loop on app startup (disabled in normal tests). |
| `STOP_IGNORE_SECONDS` | `10` | `0` to `60` | Post-stop window (seconds) where late `/heartbeat` calls return `{"ok": true, "status": "ignored"}`. |
| `WS_SEND_TIMEOUT` | `2.0` | `0.1` to `30` | Seconds allowed per WebSocket send before disconnecting a slow or stalled client. |
| `TELEGRAM_TOKEN` | `""` | Optional string | Telegram Bot token for fault alerts. Empty disables Telegram silently. |
| `TELEGRAM_CHAT_ID` | `""` | Optional string | Target Telegram chat ID for fault alerts. |

### Logging & Secret Redaction (`app/logging_config.py`)
- `setup_logging()` runs at startup and attaches `RedactingFormatter` to the root logger plus `uvicorn`, `uvicorn.error`, and `uvicorn.access` handlers.
- Every formatted log message (including full exception tracebacks) masks:
  - Passwords inside URLs (`scheme://user:password@host` -> `scheme://user:***@host`),
  - Telegram bot tokens inside `/bot<token>` URLs (`/bot***/...`),
  - `Bearer <token>` values (`Bearer ***`),
  - Query parameters and JSON/dict fields named `api_key`, `apikey`, `token`, `password`, or `secret`.

---

## 3. Database Schema (PostgreSQL / SQLModel)
**Owner: Member 1**

- **Database engine:** PostgreSQL (`agentra` for app runtime, `agentra_test` for `pytest` runs) via `psycopg` (`postgresql+psycopg://...`) with `pool_pre_ping=True`, `pool_size=5`, `max_overflow=5`, `pool_timeout=10`, `pool_recycle=1800`, and `connect_timeout=5` so the backend recovers automatically after transient DB outages and fails fast when PostgreSQL is down.
- **Concurrency rule:** Open a short-lived SQLModel `Session` inside each request handler and each background checker tick; never share a single `Session` across async tasks or requests.
- **Timestamp rule:** Store all datetimes as timezone-aware UTC (`TIMESTAMP WITH TIME ZONE` in PostgreSQL via `datetime.now(timezone.utc)` / `models.utc_now()`). Return all timestamps in JSON responses as ISO-8601 UTC strings ending in `"Z"` (for example, `2026-12-02T10:15:30Z`) via `models.serialize_utc()` so JavaScript `Date` does not interpret strings as local time.

### Table: `agent`
| Column | Python Type | PostgreSQL Type | Constraints / Default | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `int` | `integer` | Primary key | Auto-increment |
| `name` | `str` | `character varying` | Unique (`uq_agent_name`), not null | Exact match for `agent.py` CLI arg and `/heartbeat` |
| `description` | `str` | `character varying` | Not null | Shown on dashboard card |
| `status` | `str` | `character varying` | Not null, default `"inactive"` | Lowercase only: `"active"`, `"fault"`, `"inactive"` |
| `cpu` | `float` | `double precision` | Not null, default `0.0` | Last reported CPU % |
| `memory` | `float` | `double precision` | Not null, default `0.0` | Last reported memory % |
| `error_count` | `int` | `integer` | Not null, default `0` | Increments ONLY on transition into `"fault"` caused by `"error"` heartbeat |
| `last_heartbeat` | `datetime \| None` | `timestamp with time zone` | Nullable | UTC timestamp of last accepted heartbeat |

### Table: `statushistory`
| Column | Python Type | PostgreSQL Type | Constraints / Default | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `int` | `integer` | Primary key | Auto-increment |
| `agent_id` | `int` | `integer` | Foreign key (`agent.id`), indexed, not null | Owner agent |
| `status` | `str` | `character varying` | Not null | `"active"`, `"fault"`, or `"inactive"` |
| `started_at` | `datetime` | `timestamp with time zone` | Not null | Period start (UTC) |
| `ended_at` | `datetime \| None` | `timestamp with time zone` | Nullable | `null` while this status period is currently open |

- **Partial unique index (`statushistory`):** `uq_statushistory_one_open_per_agent` (`CREATE UNIQUE INDEX uq_statushistory_one_open_per_agent ON statushistory (agent_id) WHERE ended_at IS NULL`) enforces at most **one** open history row per agent in PostgreSQL. *(Note: `SQLModel.metadata.create_all()` does not add new indexes to existing tables; run `scripts/reset_db.py` after pulling schema/index updates.)*

### Table: `alert`
| Column | Python Type | PostgreSQL Type | Constraints / Default | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `int` | `integer` | Primary key | Auto-increment |
| `agent_id` | `int` | `integer` | Foreign key (`agent.id`), indexed, not null | Owner agent |
| `message` | `str` | `character varying` | Not null | Format: `"<agent name> FAULT: <reason>"` |
| `created_at` | `datetime` | `timestamp with time zone` | Not null | Alert timestamp (UTC) |
| `acknowledged` | `bool` | `boolean` | Not null, default `false` | Set to `true` via `POST /alerts/{id}/ack` |

---

## 4. Status Rules & Lifecycle Behavior
**Owner: Member 1**

Valid status values are strictly lowercase: `"active"`, `"fault"`, `"inactive"`.

1. **State-change-only history, row locking, and post-commit side effects:**
   - Status transitions acquire a PostgreSQL row lock on the `agent` row (`SELECT ... FOR UPDATE`) so concurrent heartbeats or checker ticks cannot produce duplicate transitions or duplicate alerts.
   - A status change closes the open `statushistory` row (`ended_at = now`), flushes the update so the partial unique index stays valid, inserts the new open `statushistory` row (`started_at = now`), updates `agent.status`, and (on fault) inserts the `alert` row — all inside **one database transaction**.
   - If the incoming status equals the agent's current status, update ONLY `cpu`, `memory`, and `last_heartbeat` (and emit `"metrics"` over WebSocket after commit). Do NOT create a history row, alert, or `error_count` change.
   - Side effects (Telegram `asyncio.to_thread` notification and `await ws.broadcast(...)`) run **only after** `session.commit()` succeeds; Telegram errors are caught and logged as warnings so heartbeats still return HTTP `200`.
2. **Heartbeat with `status: "error"`:**
   - Target status is `"fault"`.
   - Reason defaults to `"agent reported an error"` when `error` is omitted or blank.
   - Increment `error_count` by `1`, create an `alert` row, trigger `notifier.send_telegram_alert()`, and broadcast `"alert"` + `"status"` WebSocket events **ONLY if the status actually changed into `"fault"`**.
   - Repeated `"error"` heartbeats while the agent is already in `"fault"` update ONLY `cpu`, `memory`, and `last_heartbeat` (and broadcast `"metrics"`).
3. **Heartbeat with `status: "ok"` (including auto-recovery):**
   - Target status is `"active"`.
   - If the agent was `"fault"` or `"inactive"`, this transitions it to `"active"` (closes the old history row, opens an `"active"` history row, broadcasts `"status"` over WebSocket, and creates **NO alert** and **NO `error_count` change**).
4. **Background timeout checker:**
   - Runs every `CHECK_INTERVAL = 5` seconds as an asyncio lifespan task when `CHECKER_ENABLED` is `true` (cancelled cleanly on shutdown).
   - Applies ONLY to agents whose current status is `"active"` (an `"inactive"` or `"fault"` agent is never touched by the checker).
   - An agent is stale when `(now_utc - last_sign_of_life) > HEARTBEAT_TIMEOUT` (strictly older than `15` seconds, not equal to). If `last_heartbeat` is `null`, the checker uses the `started_at` timestamp of the agent's open `statushistory` row as its last sign of life.
   - Race safety: `mark_if_stale(agent_id, now)` acquires `SELECT ... FOR UPDATE`, re-checks under the lock that the agent is still `"active"` and still stale, and transitions it to `"fault"` via `set_status(..., "fault", reason="heartbeat lost", count_error=False)`.
   - Creates an `"<agent name> FAULT: heartbeat lost"` alert, triggers Telegram via `asyncio.to_thread`, and emits `"status"` + `"alert"` WebSocket events, while **NOT** incrementing `error_count` (`error_count` tracks reported errors only).
   - Each tick uses short-lived sessions and processes each stale agent in its own transaction, catching per-agent and per-tick failures with `WARNING` logs so the loop never dies.
   - Agent remains `"fault"` until an `"ok"` heartbeat arrives or the user stops/restarts it.
5. **Stop & 10-second post-stop cooldown:**
   - `Stop` sets status to `"inactive"` with reason `"stopped by user"` and `count_error=False` (never creates an alert or changes `error_count`), closes the current history row, opens an `"inactive"` history row, and records an in-memory `stopped_at[agent_id]` timestamp.
   - For `STOP_IGNORE_SECONDS = 10` seconds after Stop, `POST /heartbeat` for that agent is ignored, changes nothing, and returns HTTP `200` with `{"ok": true, "status": "ignored"}` (never an error), preventing late in-flight heartbeats from flipping a stopped agent back to `"active"`.
   - After 10 seconds, heartbeats are accepted normally (allowing manual CLI testing of `agent.py`).
   - `Start` and `Restart` MUST immediately clear `stopped_at[agent_id]` via `status.clear_stopped(agent_id)` so the newly started process is never ignored.
6. **Alert message format:**
   - Always `"<agent name> FAULT: <reason>"` (for example, `"Support Bot FAULT: heartbeat lost"` or `"Data Analyzer FAULT: Groq 429 rate limit"`).
7. **Startup reset (`reset_agents_on_startup`):**
   - On backend startup (before the checker task starts), every agent whose status is not `"inactive"` (`"active"` or `"fault"`) is reset to `"inactive"` with reason `"backend restarted"`, closing its open `statushistory` row and opening a new `"inactive"` row in one transaction per agent.
   - Creates **NO alert**, **NO Telegram notification**, and **NO `error_count` change**; already-`"inactive"` agents get no extra history rows.
   - Reason: after a backend restart or crash, previously started child processes are no longer tracked, and without this reset the checker would emit false faults; any agent still running in a separate terminal returns to `"active"` on its next heartbeat.

---

## 5. REST API Endpoints
**Owner: Member 1**

OpenAPI groups endpoints under `health`, `agents` (including `POST /heartbeat`), `alerts`, `control`, and `history` (`/ws` is documented in the API description because OpenAPI 3.1 does not model WebSockets interactively).

### Standard Error Responses
- **`404 Not Found`:** `{"detail": "..."}` (unknown agent name/ID or alert ID).
- **`422 Unprocessable Entity`:** FastAPI/Pydantic request or query parameter validation error payload.
- **`500 Internal Server Error`:** `{"detail": "Internal server error"}` (traceback and secrets are never returned; full redacted traceback is logged server-side).
- **`503 Service Unavailable`:** `{"detail": "Database unavailable"}` with `Retry-After: 5` header whenever PostgreSQL connection/pool errors (`OperationalError`, `InterfaceError`, `DisconnectionError`, `TimeoutError`) occur, logged as `WARNING` without connection URLs. *(Exception: `GET /health/ready` returns its dedicated `not_ready` schema below.)*

### `GET /health` *(Member 1)*
- **Response `200`:** `{"status": "ok", "service": "agentra"}` (liveness check; does not touch PostgreSQL).

### `GET /health/ready` *(Member 1)*
- Runs `SELECT 1` with a short timeout (`<= 5s`).
- **Response `200`:** `{"status": "ready", "database": "ok"}`
- **Response `503`:** `{"status": "not_ready", "database": "unavailable"}`

### `POST /heartbeat` *(Member 1)*
- **Request JSON:**
  ```json
  {
    "name": "Support Bot",
    "status": "ok",
    "cpu": 12.4,
    "memory": 41.2,
    "error": null
  }
  ```
  - `name`: required non-empty, non-blank string.
  - `status`: `"ok"` or `"error"`.
  - `cpu`: required finite float between `0.0` and `100.0`.
  - `memory`: required finite float between `0.0` and `100.0`.
  - `error`: optional string (max `500` characters) describing the failure when `status == "error"`.
  - `last_heartbeat` is always recorded using the server's UTC time (never any client-supplied timestamp).
- **Responses:**
  - `200` `{"status": "<current agent status>"}` when accepted (`"active"` or `"fault"`).
  - `200` `{"ok": true, "status": "ignored"}` if within `STOP_IGNORE_SECONDS` of a Stop command (changes nothing).
  - `404` if `name` does not match an existing seeded agent (never auto-create agents).
  - `422` if request validation fails (missing/blank `name`, invalid `status`, `cpu`/`memory` outside `0..100`, `error` > 500 chars).

### `GET /agents` *(Member 1)*
- **Response `200`:** JSON array of agents ordered by `id`:
  ```json
  [
    {
      "id": 1,
      "name": "Support Bot",
      "description": "Handles customer support Q&A prompts.",
      "status": "inactive",
      "cpu": 0.0,
      "memory": 0.0,
      "error_count": 0,
      "last_heartbeat": null,
      "status_since": "2026-12-02T10:00:00Z"
    }
  ]
  ```
  - `status_since`: `started_at` of the agent's currently open `statushistory` row as a UTC `"Z"` ISO-8601 string.
  - `last_heartbeat`: `null` until the first accepted heartbeat, then UTC `"Z"` ISO-8601 string.

### `POST /agents/{id}/start` | `POST /agents/{id}/stop` | `POST /agents/{id}/restart` *(Member 2)*
- **Responses:**
  - `200` with `{"id": 1, "name": "Support Bot", "status": "inactive"}` (`AgentControlResponse`: `id`, `name`, `status` only).
  - `404` if `id` does not exist.
  - `422` if `id` is not an integer.
- **Behavior & Edge Cases:**
  - **`POST /agents/{id}/start`:** Calls `status.clear_stopped(agent.id)`, starts the agent subprocess (`agents/agent.py "<name>"`) via `asyncio.to_thread(process_manager.start, agent.name)` if not already running, and returns the current DB status immediately (typically `"inactive"` until the agent's first `"ok"` heartbeat transitions it to `"active"` over WebSocket). Calling `start` when already running returns `200` without spawning a second process.
  - **`POST /agents/{id}/stop`:** Terminates any running subprocess for that agent via `asyncio.to_thread(process_manager.stop, agent.name)` (waits up to 5s, then kills), calls `status.mark_stopped(agent.id)` so late heartbeats are ignored for `STOP_IGNORE_SECONDS` (`10s`), and calls `await status.set_status(session, agent, "inactive", reason="stopped by user", count_error=False)` (never creates a fault alert or increments `error_count`). Safe/idempotent when no subprocess is tracked or the agent is already `"inactive"`.
  - **`POST /agents/{id}/restart`:** Calls `status.clear_stopped(agent.id)` before spawning, stops any running subprocess then starts a fresh one via `asyncio.to_thread(process_manager.restart, agent.name)`, and returns the current DB status immediately.

### `GET /agents/{id}/history` *(Member 2)*
- **Responses:**
  - `404` if `id` does not exist.
  - `422` if `id` is not an integer.
  - `200`:
    ```json
    {
      "rows": [
        {
          "id": 2,
          "status": "active",
          "started_at": "2026-12-02T10:00:00Z",
          "ended_at": null
        }
      ],
      "seconds_by_status": {
        "active": 120.5,
        "fault": 15.0,
        "inactive": 45.0
      },
      "uptime_percent": 66.76
    }
    ```
- **Behavior:**
  - Strictly read-only (does not modify any database state).
  - `rows` returns **all** `statushistory` intervals for that agent (no pagination), ordered **newest first** (`started_at` descending, then `id` descending), with UTC `"Z"` ISO-8601 timestamps via `serialize_utc()`.
  - The currently open row has `ended_at: null`, and its elapsed seconds are computed up to a single `now (UTC)` timestamp captured once per request so all returned values are consistent.
  - `seconds_by_status` always includes all three keys `"active"`, `"fault"`, and `"inactive"`, starting at `0.0` and rounded to 2 decimal places.
  - `uptime_percent = round((active_seconds / total_seconds) * 100, 2)` when `total_seconds > 0`, else `0.0` (computed from the three status totals in `seconds_by_status`).

### `GET /alerts` *(Member 1)*
- **Query Parameters:**
  - `acknowledged` *(optional `bool`)*: filter by `true` or `false`.
  - `agent_id` *(optional `int`)*: filter to alerts for one agent (returns `[]` if no match).
  - `limit` *(optional `int`, default `50`, min `1`, max `200`)*: maximum number of alerts returned.
- **Ordering:** Newest first (`created_at` descending, then `id` descending).
- **Responses:**
  - `200`: List of alert objects:
    ```json
    [
      {
        "id": 1,
        "agent_id": 1,
        "agent": "Support Bot",
        "message": "Support Bot FAULT: heartbeat lost",
        "created_at": "2026-12-02T10:15:30Z",
        "acknowledged": false
      }
    ]
    ```
  - `422`: Invalid query parameter (e.g. `limit=0`, `limit=201`, invalid `acknowledged` or `agent_id`).

### `POST /alerts/{id}/ack` *(Member 1)*
- **Path Parameter:** `id` (`int`).
- **Behavior:** Marks the alert acknowledged (idempotent: acknowledging an already-acknowledged alert returns `200`). Never changes agent status, history rows, or `error_count`.
- **Responses:**
  - `200`:
    ```json
    {
      "ok": true,
      "alert": {
        "id": 1,
        "agent_id": 1,
        "agent": "Support Bot",
        "message": "Support Bot FAULT: heartbeat lost",
        "created_at": "2026-12-02T10:15:30Z",
        "acknowledged": true
      }
    }
    ```
  - `404` if alert `id` does not exist.
  - `422` if `id` is not an integer.

### `POST /alerts/ack-all` *(Member 1)*
- **Behavior:** Acknowledges all unacknowledged alerts in a single database update statement.
- **Response `200`:**
  ```json
  {
    "ok": true,
    "acknowledged": 2
  }
  ```
  *(Returns `"acknowledged": 0` if no unacknowledged alerts remain.)*

---

## 6. WebSocket Protocol (`/ws`)
**Owner: Member 1**

- **Endpoint:** `ws://127.0.0.1:8000/ws`
- **Origin Validation:** If the WebSocket handshake includes an `Origin` header, it must match `ALLOWED_ORIGINS` (`http://localhost:5173` or `http://127.0.0.1:5173`). Disallowed origins are rejected immediately with close code `1008` (Policy Violation) without registering the client. Handshakes without an `Origin` header (such as local CLI dev listeners) are permitted.
- **Client Frames & Keepalive:**
  - Sending the plain text frame `"ping"` receives `{"type": "pong"}`.
  - Any other text or binary frames sent by clients are ignored silently without closing the connection.
- **Server-Emitted Event Shapes:** Every pushed event is JSON containing `type`, `agent_id`, and `agent` (the exact agent name):
  1. **Status change (`status`):**
     ```json
     {"type": "status", "agent_id": 1, "agent": "Support Bot", "old_status": "active", "status": "fault", "status_since": "2026-12-02T10:15:30Z"}
     ```
  2. **Fault alert (`alert`):**
     ```json
     {"type": "alert", "id": 1, "agent_id": 1, "agent": "Support Bot", "message": "Support Bot FAULT: heartbeat lost", "created_at": "2026-12-02T10:15:30Z", "acknowledged": false}
     ```
  3. **Metrics update (`metrics`):**
     ```json
     {"type": "metrics", "agent_id": 1, "agent": "Support Bot", "cpu": 14.2, "memory": 42.1, "error_count": 0, "last_heartbeat": "2026-12-02T10:15:30Z"}
     ```
- **Event Ordering & Silence Rules:**
  - **Accepted heartbeat (`POST /heartbeat`):** emits `status` (only if status changed) -> `alert` (only if a `"fault"` transition created an alert row) -> `metrics` (always).
  - **Background checker fault (`heartbeat lost`):** emits `status` -> `alert` (no `metrics` event).
  - **Rejected or ignored inputs:** `404` unknown agent, `422` invalid payload, post-stop 10-second ignore window hits, and backend startup stale-status resets emit **zero** WebSocket events.
  - **No Replay Buffer:** Missed events during a disconnect are not replayed on reconnect.
- **Slow/Broken Clients & Shutdown:** Each client write uses an independent per-connection lock and times out after `WS_SEND_TIMEOUT` seconds (default `2.0`), disconnecting unresponsive sockets without affecting other clients. On backend shutdown, the server closes every active WebSocket connection cleanly with code `1001` (Going Away) before stopping the background checker.
- **Frontend Reconnect Rule:** Whenever `/ws` closes unexpectedly, reconnect using exponential backoff (`1s`, `2s`, `4s`, capped at `10s`, resetting once connected). Whenever `/ws` connects or reconnects, the frontend MUST re-fetch `GET /agents` and `GET /alerts` so UI state never stays stale after a backend restart or missed events.

---

## 7. Cross-Member Module & Component Interfaces
**Owner: Member 1**

- **`backend/app/status.py` (`Member 1`):**
  - `async def set_status(session: Session, agent: Agent, new_status: str, reason: str | None = None, count_error: bool = False) -> bool`
  - Handles `SELECT ... FOR UPDATE` row locking, status-change detection, closing/opening `statushistory` in one transaction, `error_count` (only when `count_error=True` and transitioning into `"fault"`), `alert` creation (only on `"fault"` transitions), transaction commit, and post-commit `ws.broadcast` + `asyncio.to_thread(notifier.send_telegram_alert, ...)` calls.
  - Exposes `mark_stopped(agent_id: int)`, `clear_stopped(agent_id: int)`, `is_stop_ignored(agent_id: int) -> bool`, `mark_if_stale(agent_id: int, now: datetime | None = None) -> bool`, `check_once(now: datetime | None = None) -> list[str]`, `reset_agents_on_startup() -> int`, `checker_loop()`, `start_checker()`, and `stop_checker()`.
  - **When Member 2 must call these from `routers/control.py`:**
    - On **`POST /agents/{id}/start`** and **`POST /agents/{id}/restart`**: call `status.clear_stopped(agent.id)` before launching the subprocess so early heartbeats are never ignored.
    - On **`POST /agents/{id}/stop`**: terminate the subprocess, call `status.mark_stopped(agent.id)` so late in-flight heartbeats are ignored for 10 seconds, then call `await status.set_status(session, agent, "inactive", reason="stopped by user", count_error=False)`.
  - **Member 2 note on heartbeat-lost detection:** Heartbeat-lost faults apply **only once an agent has become `"active"`** (by sending an `"ok"` heartbeat). An `"inactive"` agent that was never started or failed before its first `"ok"` heartbeat is not marked `"fault"` by the timeout checker.
- **`backend/app/notifier.py` (`Member 2`):**
  - `def send_telegram_alert(text: str) -> None`
  - Uses `requests.post(..., timeout=5)`. Silently does nothing if `TELEGRAM_TOKEN` (or `TELEGRAM_CHAT_ID`) is empty. Called via `asyncio.to_thread` so it never blocks the event loop.
- **`backend/app/process_manager.py` (`Member 2`):**
  - `def start(agent_name: str) -> int | None` — idempotently spawns `sys.executable` running `config.AGENT_SCRIPT_PATH` with `cwd=config.ROOT_DIR` in a new process group (`CREATE_NEW_PROCESS_GROUP` on Windows), redirecting output to git-ignored `logs/agents/<name>.log`.
  - `def stop(agent_name: str) -> bool` — terminates the tracked subprocess (waiting up to 5s before killing) and returns `True` if one was stopped, `False` otherwise.
  - `def restart(agent_name: str) -> int | None` — stops any running subprocess then starts a new one.
  - `def is_running(agent_name: str) -> bool` — cleans exited processes and reports whether `agent_name` currently has a live subprocess.
  - `def stop_all() -> None` — terminates every agent subprocess started by this backend; called in FastAPI's lifespan shutdown handler.
- **`frontend/src/components/History.jsx` (`Member 2`):**
  - Accepts `agentId` prop (`function History({ agentId })`) and fetches `GET http://127.0.0.1:8000/agents/${agentId}/history` to render the Recharts donut chart, uptime %, and history table.

---

## 8. Agent Runner CLI & Runtime Contract (`agents/agent.py`)
**Owner: Member 1** *(runtime implementation built by Member 2)*

- **CLI Invocation:**
  `<backend venv python> agents/agent.py "<Agent Name>"`
  Example: `.\backend\venv\Scripts\python.exe agents\agent.py "Support Bot"`
- **Non-Blocking Heartbeat Requirement (Critical):**
  - The agent's heartbeat loop **MUST NEVER be blocked by AI/LLM calls**.
  - AI/LLM calls MUST run inside a **separate worker thread**, while the main loop sends `POST http://127.0.0.1:8000/heartbeat` every `BEAT_EVERY = 5` seconds with a **3-second request timeout** (`timeout=3`), reading the latest cached LLM result. This keeps consecutive heartbeat gaps under ~`8` seconds, safely below the backend's `HEARTBEAT_TIMEOUT = 15` second limit.
  - The heartbeat JSON payload format is unchanged (`{"name", "status", "cpu", "memory", "error"}` with `psutil` CPU % and memory %).
- **LLM Cadence, Providers & Failure Behavior:**
  - The worker thread executes a lightweight role-specific prompt with a **15-second AI call timeout** every `TASK_EVERY = 120` seconds while healthy, and retries after `RETRY_AFTER_FAIL = 30` seconds following a failure.
  - Providers:
    - `mock` (`LLM_PROVIDER=mock`, default): uses no network and no API key; `MOCK_FAIL_RATE=0.05` and `MOCK_DELAY=1` (seconds) are optional defaults/overrides for testing.
    - `groq`: primary hosted provider using `LLM_MODEL` (default `openai/gpt-oss-20b`; sends `"reasoning_effort": "low"` when the model name contains `"gpt-oss"`).
    - `gemini`: backup provider using OpenAI-compatible endpoint `https://generativelanguage.googleapis.com/v1beta/openai/chat/completions`.
    - `LLM_MAX_TOKENS` (default `1024`): optional positive integer override for `max_tokens` sent in LLM requests.
  - Remembers the result of its most recent AI call:
    - While the latest AI call failed (`401`, `429`, `15s` timeout, or simulated error), **every** 5-second heartbeat sends `status: "error"` with that same error message until the next AI call succeeds (and retries every `RETRY_AFTER_FAIL = 30` seconds).
    - Once the next AI call succeeds, the agent resumes sending `status: "ok"` on every 5-second heartbeat and returns to the normal `TASK_EVERY = 120` second interval.
