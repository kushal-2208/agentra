# Agentra Handoff Guide (Member 1 -> Member 2)

Welcome to **Agentra**! Member 1 has completed **Phases 1–6** of the backend core and merged everything into `main`. This guide walks you through setting up your Windows laptop, understanding what already works, and building your Member 2 features safely.

---

## 1. What Agentra Is & What Is Already Built

Agentra is a real-time dashboard and backend service that monitors AI agents, tracks their health (`active`, `fault`, `inactive`) and CPU/memory metrics, records status history intervals, and raises fault alerts over WebSocket and optional Telegram notifications.

**Already built and tested on `main` (Phases 1–6):**
- PostgreSQL database tables (`agent`, `statushistory`, `alert`) with automatic seeding for `"Support Bot"`, `"Data Analyzer"`, and `"Code Helper"`.
- `POST /heartbeat` ingestion endpoint and `GET /agents` endpoint.
- Row-locked status engine (`status.py`) that records contiguous `statushistory` intervals, raises fault alerts cleanly, increments `error_count` on reported errors, and enforces a 10-second post-stop cooldown.
- Background timeout checker (polls every `CHECK_INTERVAL = 5` seconds; marks stale `active` agents as `fault` after `HEARTBEAT_TIMEOUT = 15` seconds) and backend-restart status reset.
- Alerts API (`GET /alerts`, `POST /alerts/{id}/ack`, `POST /alerts/ack-all`).
- WebSocket live event stream (`/ws`) with `Origin` validation and clean shutdown.
- Secret-redacting logging, `GET /health` & `GET /health/ready`, consistent `500`/`503` error handling, OpenAPI documentation (`/docs`), helper scripts, and 55 passing pytest tests.

---

## 2. One-Time Setup on Windows

### Software You Need
Install these on your Windows machine:
1. **Git for Windows**
2. **Python 3.10+** (project tested with Python 3.12; make sure Python is in PATH)
3. **Node.js 18+** (needed later for `History.jsx` / frontend)
4. **PostgreSQL 15/16+ with pgAdmin 4** (keep default port `5432`, ensure the Windows service runs)
5. **VS Code**
6. **Antigravity**

### Clone & Create Backend Virtual Environment
1. Manually clone the repository yourself in PowerShell into your projects folder (never let Antigravity run `git clone` or `git pull`).
2. Create the backend virtual environment and install dependencies from `agentra\backend`:
   ```powershell
   cd d:\<your-path>\agentra\backend
   python -m venv venv
   .\venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

### Create Your Local PostgreSQL Databases
Open **pgAdmin 4** -> **Servers** -> **PostgreSQL** -> right-click **Databases** -> **Create > Database...** and create two empty databases owned by your local PostgreSQL user:
1. `agentra` (main development database)
2. `agentra_test` (isolated test database for `pytest`; must end with `_test`)

### Create Your Own `.env` File
From the project root (`agentra\`):
```powershell
copy .env.example .env
```
Open `.env` in VS Code and set your own `DATABASE_URL` and `TEST_DATABASE_URL` values:
```env
DATABASE_URL=postgresql+psycopg://YOUR_USER:YOUR_PASSWORD@localhost:5432/agentra
TEST_DATABASE_URL=postgresql+psycopg://YOUR_USER:YOUR_PASSWORD@localhost:5432/agentra_test
```
> **Rules for `.env`:**
> - **Never** share, paste, print, or commit `.env`. Each developer keeps their own `.env` locally (it is git-ignored).
> - If your PostgreSQL password contains special characters, URL-encode them: `@` -> `%40`, `:` -> `%3A`, `/` -> `%2F`, `#` -> `%23`, `?` -> `%3F`, `%` -> `%25`.
> - For initial testing without external API keys, leave `LLM_PROVIDER=mock`.

### Telegram Setup (Optional)
Telegram fault alerts are disabled automatically when `TELEGRAM_TOKEN` or `TELEGRAM_CHAT_ID` is empty. To enable them:
1. Open Telegram, search for **`@BotFather`**, send `/newbot`, and follow the prompts to create a bot. Copy the bot token it gives you (keep it secret).
2. Open your new bot's chat in Telegram and press **Start** (or send `/start`). Telegram will not let a bot message you until you do this.
3. Find your numeric **chat ID** by messaging your bot once and opening `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates` in your browser (replace `<YOUR_TOKEN>` locally — do not share that URL or screenshots of it), then look for `"chat":{"id":...}` in the reply.
4. Put both placeholder values into your root `.env` file (never commit `.env` or paste real values into chat/issues):
   ```env
   TELEGRAM_TOKEN=<your-bot-token>
   TELEGRAM_CHAT_ID=<your-chat-id>
   ```
5. From `agentra\backend`, send a test message:
   ```powershell
   .\venv\Scripts\python.exe scripts\send_telegram_test.py
   ```
   It prints only `Sent` or a short failure reason and never prints your token or chat ID.

### Important Windows PowerShell Notes
- **Virtual environment scripts (`venv` execution policy):** Windows PowerShell blocks `.\venv\Scripts\Activate.ps1` by default (`running scripts is disabled on this system`). You do **not** need to activate the venv if you run tools explicitly with `.\venv\Scripts\python.exe`, `.\venv\Scripts\uvicorn.exe`, `.\venv\Scripts\pytest.exe`, and `.\venv\Scripts\ruff.exe` (recommended!). If you want `Activate.ps1` to work, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once in PowerShell.
- **`npm.cmd` instead of `npm`:** For the exact same PowerShell script-policy reason, use `npm.cmd install` and `npm.cmd run dev` inside `frontend\` if `npm` is blocked.
- **No `&&` in Windows PowerShell 5.1:** Separate multiple commands with newlines or `;` (for example `git status; git branch`), not `&&`.

Verify PostgreSQL connectivity before starting:
```powershell
.\venv\Scripts\python.exe scripts\check_db.py
.\venv\Scripts\python.exe scripts\check_db.py --test
```

---

## 3. How to Run the Backend, Tests, Lint, and Scripts

Run all commands below from inside `agentra\backend`:

- **Start the backend API server:**
  ```powershell
  .\venv\Scripts\uvicorn.exe app.main:app --port 8000
  ```
  > **Always omit `--reload`** on Windows when testing Start/Stop/Restart of agent subprocesses. Using `--reload` spawns a reloader parent process that can orphan running `agent.py` child processes.
  Open `http://127.0.0.1:8000/docs` (Swagger UI), `http://127.0.0.1:8000/health`, and `http://127.0.0.1:8000/health/ready`.

- **Run the test suite (targets `agentra_test` only):**
  ```powershell
  .\venv\Scripts\pytest.exe -v
  .\venv\Scripts\pytest.exe --cov=app --cov-report=term-missing -v
  ```

- **Run the linter (`ruff`):**
  ```powershell
  .\venv\Scripts\ruff.exe check .
  ```
  *(Note: `ruff check .` currently prints 69 pre-existing style/framework-convention items—such as `Optional[...]` annotations, FastAPI `Depends()`/`Body()` defaults, error-boundary `Exception` catches, and `# noqa: E402` in scripts—that were intentionally kept to keep diffs small, while zero unused-import/syntax/`F` errors exist. Keep any new code you write clean of unused imports, unused variables, and bugs.)*

- **Helper scripts in `backend\scripts\`:**
  - `scripts\check_db.py`: Verifies connection to `agentra` (or `agentra_test` with `--test`).
  - `scripts\reset_db.py`: Safely drops/recreates only Agentra tables and seeds the 3 default agents (`--yes` skips confirmation).
  - `scripts\show_state.py`: Read-only snapshot of `agent`, open/recent `statushistory`, and recent `alert` rows.
  - `scripts\send_heartbeat.py`: Sends simulated `POST /heartbeat` requests (`--status ok|error`, `--all`, `--count`, `--interval`).
  - `scripts\ws_listen.py`: Connects to `ws://127.0.0.1:8000/ws` and prints live JSON events with timestamps.
  - `scripts\check_invariants.py`: Read-only check verifying all 6 database relational invariants (`0` on `OK`, `1` on `FAIL`).
  - `scripts\send_telegram_test.py`: Sends `"Agentra test message"` via `notifier.py` and prints only `Sent` or a short failure reason.
  - `scripts\soak_test.py`: Sends concurrent worker heartbeats plus a 13–17s boundary agent, prints latencies, and checks invariants.

---

## 4. Backend Layout (`backend\app\`)

- `config.py`: Loads root `.env` (`Path(__file__).resolve()`), holds pool/timeout constants, and runs `validate_settings()` at startup.
- `database.py`: Builds the PostgreSQL engine (`pool_pre_ping=True`, pool 5+5, timeouts) and yields per-request `Session` objects.
- `logging_config.py`: Configures `LOG_LEVEL` and attaches `RedactingFormatter` to mask secrets across root and Uvicorn loggers.
- `models.py`: Defines `Agent`, `StatusHistory`, `Alert` SQLModel tables, Pydantic schemas, and UTC `"Z"` formatter `serialize_utc()`.
- `seed.py`: Idempotently inserts the 3 default agents and their initial open `"inactive"` history rows.
- `status.py`: Implements `set_status()` (`SELECT ... FOR UPDATE`), `handle_heartbeat()`, 10s stop cooldown (`mark_stopped`/`clear_stopped`), startup reset, and 5s timeout checker.
- `ws.py`: `ConnectionManager` broadcasting live JSON events concurrently with per-client locks, timeouts, and clean shutdown.
- `notifier.py`: Telegram Bot API alert sender `send_telegram_alert()` (**owned by Member 2**).
- `process_manager.py`: Stub `start`/`stop`/`restart`/`stop_all` subprocess manager (**owned by Member 2**).
- `main.py`: FastAPI entrypoint (`AgentraAPI`), CORS, lifespan startup/shutdown, `/ws` endpoint, `/health`, `/health/ready`, `500`/`503` handlers, and OpenAPI schema polish.
- `routers/agents.py`: `GET /agents` returning all agents ordered by `id` with `status_since`.
- `routers/heartbeat.py`: `POST /heartbeat` delegating to `status.handle_heartbeat()`.
- `routers/alerts.py`: `GET /alerts`, `POST /alerts/{id}/ack`, and `POST /alerts/ack-all`.
- `routers/control.py`: `POST /agents/{id}/start`, `/stop`, `/restart` returning `501` (**owned by Member 2**).
- `routers/history.py`: `GET /agents/{id}/history` returning `501` (**owned by Member 2**).

---

## 5. What Is Done vs What Member 2 Must Build

| Status | Component / Endpoint | Location |
| :--- | :--- | :--- |
| **Done** | Seed data (`Support Bot`, `Data Analyzer`, `Code Helper`) | [seed.py](file:///d:/Kushal/Projects/agentra/backend/app/seed.py) |
| **Done** | `POST /heartbeat`, `GET /agents` | [heartbeat.py](file:///d:/Kushal/Projects/agentra/backend/app/routers/heartbeat.py), [agents.py](file:///d:/Kushal/Projects/agentra/backend/app/routers/agents.py) |
| **Done** | Status engine, history row maintenance, alerts, 5s timeout checker, 10s stop cooldown | [status.py](file:///d:/Kushal/Projects/agentra/backend/app/status.py) |
| **Done** | `GET /alerts`, `POST /alerts/{id}/ack`, `POST /alerts/ack-all` | [alerts.py](file:///d:/Kushal/Projects/agentra/backend/app/routers/alerts.py) |
| **Done** | Live WebSocket stream (`/ws`) | [ws.py](file:///d:/Kushal/Projects/agentra/backend/app/ws.py), [main.py](file:///d:/Kushal/Projects/agentra/backend/app/main.py) |
| **Done** | `/health`, `/health/ready`, redacting logs, 500/503 error handlers | [main.py](file:///d:/Kushal/Projects/agentra/backend/app/main.py), [logging_config.py](file:///d:/Kushal/Projects/agentra/backend/app/logging_config.py) |
| **To Build** | Agent runner CLI (`agents/agent.py`, non-blocking 5s heartbeats + worker-thread LLM calls) | [agent.py](file:///d:/Kushal/Projects/agentra/agents/agent.py) |
| **To Build** | Process manager (`start`, `stop`, `restart`, `stop_all`) using `sys.executable` & `Path` | [process_manager.py](file:///d:/Kushal/Projects/agentra/backend/app/process_manager.py) |
| **To Build** | `POST /agents/{id}/start`, `POST /agents/{id}/stop`, `POST /agents/{id}/restart` (replace `501` stubs) | [control.py](file:///d:/Kushal/Projects/agentra/backend/app/routers/control.py) |
| **To Build** | `GET /agents/{id}/history` (replace `501` stub) | [history.py](file:///d:/Kushal/Projects/agentra/backend/app/routers/history.py) |
| **Done** | `send_telegram_alert()` Bot API call (never log the bot token!) | [notifier.py](file:///d:/Kushal/Projects/agentra/backend/app/notifier.py) |
| **To Build** | `History.jsx` component (currently placeholder; Recharts donut, uptime %, rows) | [History.jsx](file:///d:/Kushal/Projects/agentra/frontend/src/components/History.jsx) |

---

## 6. Important Behaviours Member 2 Must Not Break

Always consult [CONTRACT.md](file:///d:/Kushal/Projects/agentra/docs/CONTRACT.md) as the single source of truth before implementing or changing anything:

- **Status values:** Strictly lowercase `"active"`, `"fault"`, `"inactive"`.
- **15-second heartbeat timeout:** The backend checker marks any `"active"` agent as `"fault"` (`"heartbeat lost"`) when its last sign of life is older than `HEARTBEAT_TIMEOUT = 15` seconds (`error_count` is NOT incremented by timeout faults). Therefore, `agents/agent.py` **must send heartbeats every `BEAT_EVERY=5` seconds independently of LLM calls** (run LLM calls in a background worker thread using defaults `TASK_EVERY=120`, `RETRY_AFTER_FAIL=30`, `MOCK_FAIL_RATE=0.05`, `MOCK_DELAY=1` so a 15s AI timeout never delays a heartbeat).
- **One open history row per agent:** PostgreSQL enforces `uq_statushistory_one_open_per_agent` (`WHERE ended_at IS NULL`). Always transition statuses via `await status.set_status(...)`—never update `agent.status` or `statushistory` directly in raw SQL—and verify with `scripts\check_invariants.py`.
- **WebSocket event order:** Transitions broadcast `"status"` first, then `"alert"` (only when transitioning to `"fault"` creates an alert), and `handle_heartbeat()` broadcasts `"metrics"` last.
- **Stop cooldown (`mark_stopped` / `clear_stopped`):**
  - On `POST /agents/{id}/start` and `/restart`: call `status.clear_stopped(agent.id)` **before** spawning the child process so its first heartbeats are accepted.
  - On `POST /agents/{id}/stop`: terminate the child process, call `status.mark_stopped(agent.id)` (ignoring late heartbeats for `STOP_IGNORE_SECONDS = 10` seconds), then call `await status.set_status(session, agent, "inactive", reason="stopped by user", count_error=False)`.
- **UTC `"Z"` timestamps:** Store timezone-aware UTC datetimes and always serialize JSON timestamps with `models.serialize_utc()` (ending in `"Z"`).
- **Secret redaction (`notifier.py`):** Because `RedactingFormatter` masks `/bot<token>` in logs, keep Telegram exceptions handled gracefully in `notifier.py` (`timeout=5`) and never print `TELEGRAM_TOKEN` or full API URLs manually.

---

## 7. Policy for Changing Core Backend Code

You **may** change core backend code (`app/main.py`, `app/status.py`, `app/config.py`, `app/models.py`, etc.) yourself on your own local feature branch if you hit a genuine need—you do not need to wait for Member 1's approval beforehand. When you do:
1. Keep **all existing tests passing** (`.\venv\Scripts\pytest.exe -v`).
2. Add or update pytest tests covering your change.
3. Update [CONTRACT.md](file:///d:/Kushal/Projects/agentra/docs/CONTRACT.md) if any API route, payload field, status rule, WebSocket event, or env var changed.
4. Clearly explain the core change in **both your Git commit message and your team handoff note** to Member 1 and Member 3.

---

## 8. Git Workflow

1. Start from an up-to-date `main` and create **one branch per phase** (e.g. `git switch -c feat/agent-runner`).
2. Before every commit, run `git status` and `git diff --staged` and confirm `.env`, `venv/`, `*.db`, `__pycache__/`, and secrets are NOT included.
3. Commit small logical steps often with clear commit messages.
4. Once manual testing passes on your branch, switch to `main` and merge using:
   ```powershell
   git switch main
   git merge --no-ff <your-branch>
   ```
5. **Pushing/pulling/fetching is always done manually by you**, never by Antigravity.

---

## 9. Suggested Phases for Member 2

1. **Agent Runner (`agents/agent.py`):** Non-blocking 5s heartbeat loop + worker-thread LLM runner (`mock`, `groq`, `gemini`), failure/retry state, and tests.
2. **Process Control (`process_manager.py` & `routers/control.py`):** Spawn/stop/restart agent subprocesses (`sys.executable`), integrate `clear_stopped`/`mark_stopped`, `stop_all()` on shutdown, and tests.
3. **History Endpoint (`routers/history.py`):** Implement `GET /agents/{id}/history` returning newest-first rows, `seconds_by_status` (including live open row duration), `uptime_percent`, and tests.
4. **Telegram Notifier (`notifier.py`):** Implement `send_telegram_alert()` with `timeout=5`, empty-token no-op, and unit tests.
5. **History Dashboard Component (`frontend/src/components/History.jsx`):** Build Recharts donut chart, uptime %, and history table matching `CONTRACT.md` Section 5 & 7.

---

## 10. Using Real AI Providers (Groq and Gemini)

By default, `LLM_PROVIDER=mock` runs locally with no network calls and no API key. When you are ready to test real AI calls:

1. **Get a free-tier API key:**
   - **Groq:** Create an API key in the GroqCloud Console (`https://console.groq.com/keys`).
   - **Gemini:** Create an API key in Google AI Studio (`https://aistudio.google.com/apikey`).
2. **Update these three lines in your root `.env` file** (never commit `.env` or share keys):
   ```env
   LLM_PROVIDER=groq
   LLM_API_KEY=<your-api-key>
   LLM_MODEL=openai/gpt-oss-20b
   ```
   *(For Gemini, use `LLM_PROVIDER=gemini`, your Gemini key in `LLM_API_KEY`, and a Gemini model such as `LLM_MODEL=gemini-3.5-flash-lite`. Optional `LLM_MAX_TOKENS` defaults to `1024` so reasoning/thinking models have enough token budget.)*
3. **Verify with a single safe check** from `agentra\backend`:
   ```powershell
   .\venv\Scripts\python.exe scripts\check_llm.py
   ```
   This prints only the provider, model, elapsed seconds, the first 80 characters of the answer, and `OK` (or `FAILED: <short reason>`), and never prints your key.
4. **Expected free-tier limits:** Both Groq and Gemini free tiers limit requests per minute (RPM) and requests per day (RPD). Keeping the default `TASK_EVERY=120` (one call every 2 minutes per agent) keeps all 3 agents well below free-tier limits.
5. **Switch back to `mock` anytime:** Set `LLM_PROVIDER=mock` in `.env` (you can clear `LLM_API_KEY=` or leave it; `mock` makes no network calls).

---

## 11. History Component (`frontend/src/components/History.jsx`) — For Member 3

- **Import & usage:**
  ```jsx
  import History from './components/History'

  <History agentId={selectedAgentId} refreshKey={historyRefreshKey} />
  ```
- **Props:**
  - `agentId` (`number | null | undefined`): The selected agent's ID. When missing, the component shows a prompt to select an agent.
  - `refreshKey` (`number`): Increment this whenever the selected agent's status changes (for example after clicking Start/Stop/Restart or when a WebSocket `status` event arrives for that agent) so `History` re-fetches `GET /agents/{id}/history`.
- **API base URL:** Uses `import.meta.env.VITE_API_URL`, falling back to `http://127.0.0.1:8000` when unset.
- **Standalone preview page:** Start the frontend dev server from `frontend\` with `npm.cmd run dev` and open `http://localhost:5173/history-preview.html` to test `History` independently with an agent picker (`1`, `2`, `3`) and a `Refresh` button.
