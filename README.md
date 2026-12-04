# Agentra

**Agentra** is a real-time web dashboard to monitor, control, and audit AI agents. It displays live agent statuses (`active`, `fault`, `inactive`), system metrics (CPU %, memory %, error count), status history and uptime statistics, and fault alerts over WebSocket and optional Telegram notifications.

---

## Folder Structure

```text
agentra/
├── .env.example          # Environment variable template (safe to commit)
├── .gitignore            # Ignores venv, node_modules, .env, *.db, etc.
├── README.md
├── docs/
│   └── CONTRACT.md       # Shared schema, REST API, WebSocket, and interface contract
├── backend/
│   ├── pytest.ini        # Pytest configuration
│   ├── requirements.txt  # Pinned Python dependencies
│   ├── app/
│   │   ├── main.py       # FastAPI app, CORS, lifespan, router registration
│   │   ├── config.py     # Root .env loader and constants
│   │   ├── database.py   # PostgreSQL engine and short-lived session helper
│   │   ├── models.py     # SQLModel tables and UTC "Z" timestamp serializer
│   │   ├── seed.py       # Reusable idempotent default agent seeding
│   │   ├── status.py     # Status transitions and 5s background checker
│   │   ├── ws.py         # WebSocket manager and broadcaster
│   │   ├── notifier.py   # Telegram alert helper (Member 2)
│   │   ├── process_manager.py # Subprocess Start/Stop/Restart manager (Member 2)
│   │   └── routers/      # API routes (heartbeat, agents, alerts, control, history)
│   ├── scripts/
│   │   ├── check_db.py      # Verify PostgreSQL connection (--test for test DB)
│   │   ├── reset_db.py      # Safely drop, recreate, and re-seed Agentra tables
│   │   ├── send_heartbeat.py # Heartbeat simulator CLI (uses requests)
│   │   ├── show_state.py    # Read-only DB viewer (agents, history, alerts)
│   │   └── ws_listen.py     # Live WebSocket event listener (uses websockets)
│   └── tests/
│       ├── conftest.py   # Isolated PostgreSQL test DB fixture
│       ├── test_api.py   # FastAPI TestClient API & seeding tests
│       ├── test_checker.py # Background checker & startup reset tests
│       ├── test_alerts.py  # Alerts API & final GET /agents tests
│       └── test_ws.py      # WebSocket protocol, ConnectionManager & shutdown tests
├── agents/
│   └── agent.py          # Single agent script launched with agent name argument
└── frontend/
    ├── vite.config.js    # Vite + Tailwind CSS v4 plugin
    └── src/
        ├── App.jsx       # Main React dashboard
        ├── index.css     # Tailwind v4 entry
        └── components/
            └── History.jsx # Per-agent history & uptime view (Member 2)
```

---

## Team Ownership

- **Member 1:** Backend core (`main.py`, `config.py`, `database.py`, `models.py`, `seed.py`, `status.py`, `ws.py`, `scripts/`, `routers/heartbeat.py`, `routers/agents.py`, `routers/alerts.py`), API tests, `docs/CONTRACT.md`, and repo setup.
- **Member 2:** Agent runner (`agents/agent.py`), subprocess management (`process_manager.py`, `routers/control.py`), history endpoint (`routers/history.py`), Telegram alerts (`notifier.py`), and `frontend/src/components/History.jsx`.
- **Member 3:** Frontend dashboard UI/UX (`frontend/src/`), WebSocket live updates, status filter, alert bell, toasts, and browser notifications.

---

## Windows PostgreSQL Setup

1. **Install PostgreSQL and pgAdmin:**
   Install PostgreSQL (version 15 or 16+) for Windows along with **pgAdmin 4** (included in the standard EDB Windows installer). Keep the default port `5432` and ensure the PostgreSQL Windows service is running.
2. **Choose or create a PostgreSQL user:**
   You can either use your existing PostgreSQL user or create a dedicated user in pgAdmin (`Login/Group Roles > Create > Login/Group Role...`) with login privileges.
3. **Create the two databases (`agentra` and `agentra_test`):**
   - Open **pgAdmin 4** -> expand **Servers** -> **PostgreSQL** -> right-click **Databases** -> **Create > Database...**
   - Create `agentra` (for the live application).
   - Create `agentra_test` (isolated database for `pytest`; must end with `_test`).
4. **Configure root `.env`:**
   From `d:\Kushal\Projects\agentra`, copy `.env.example` to `.env`:
   ```powershell
   copy .env.example .env
   ```
   Set `DATABASE_URL` and `TEST_DATABASE_URL` in `.env` using this format (never commit `.env`):
   ```env
   DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost:5432/agentra
   TEST_DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost:5432/agentra_test
   ```
   > **Special Characters in Passwords:** If your database password contains special URL characters, you MUST URL-encode them in `.env`:
   > `@` -> `%40`, `:` -> `%3A`, `/` -> `%2F`, `#` -> `%23`, `?` -> `%3F`, `%` -> `%25`

---

## Setup & Run (Windows PowerShell)

### 1. Backend Setup & Database Checks
From `d:\Kushal\Projects\agentra\backend`:
```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe scripts\check_db.py
.\venv\Scripts\python.exe scripts\check_db.py --test
```
Start the backend server:
```powershell
.\venv\Scripts\uvicorn.exe app.main:app --port 8000
```
> **Important Windows `--reload` Note:** Always run `uvicorn` **without** `--reload` when testing Start/Stop/Restart of agent subprocesses. On Windows, `--reload` spawns a parent reloader process and can leave agent subprocesses running if reloaded or interrupted.

### 2. Run Tests (uses `agentra_test` only)
From `d:\Kushal\Projects\agentra\backend`:
```powershell
.\venv\Scripts\pytest.exe -v
```
(`conftest.py` aborts automatically unless `TEST_DATABASE_URL` ends in `_test` and differs from `DATABASE_URL`.)

### 3. Reset Main Database (`agentra`)
From `d:\Kushal\Projects\agentra\backend`:
```powershell
.\venv\Scripts\python.exe scripts\reset_db.py
```
This drops only the Agentra tables (`alert`, `statushistory`, `agent`), recreates them (including the partial unique index `uq_statushistory_one_open_per_agent`), and re-seeds the 3 default agents (after asking you to type `agentra` to confirm, or pass `--yes`). It refuses to run unless the host is `localhost` or `127.0.0.1`.
> **After pulling Phase 2 (`feat/status-engine`):** Always run `reset_db.py` once because `SQLModel.metadata.create_all()` does not add new indexes to tables that already exist.

### 4. Heartbeat Simulator & Read-Only State Viewer
With the backend running (`.\venv\Scripts\uvicorn.exe app.main:app --port 8000`), simulate heartbeats from `d:\Kushal\Projects\agentra\backend`:
```powershell
.\venv\Scripts\python.exe scripts\send_heartbeat.py "Support Bot" --status ok --count 5 --interval 2
.\venv\Scripts\python.exe scripts\send_heartbeat.py "Support Bot" --status error --message "Rate limit reached (429)" --count 3
.\venv\Scripts\python.exe scripts\send_heartbeat.py --all --status ok --count 3
```
Inspect the live PostgreSQL state (read-only) at any time:
```powershell
.\venv\Scripts\python.exe scripts\show_state.py
```

### 5. Background Heartbeat Checker & Startup Reset
- While the backend runs, the background checker polls every `CHECK_INTERVAL` seconds (default `5`). If an `active` agent goes silent for more than `HEARTBEAT_TIMEOUT` seconds (default `15`), it transitions to `fault` with reason `"heartbeat lost"` between **15 and 20 seconds** after its last heartbeat (creating one alert without incrementing `error_count`). Sending `"ok"` heartbeats recovers it to `active`.
- On backend startup, any agents left in `active` or `fault` from a previous run are reset to `inactive` (`"backend restarted"`) with no alert and no `error_count` change.
- Developers can disable the background loop by setting `CHECKER_ENABLED=false` in `.env` (it is disabled automatically during normal `pytest` runs).

### 6. Alerts API Examples (`Invoke-RestMethod`)
With the backend running (`.\venv\Scripts\uvicorn.exe app.main:app --port 8000`):
```powershell
# List all alerts (newest first), unacknowledged only, or filtered by agent_id
Invoke-RestMethod -Uri "http://127.0.0.1:8000/alerts" | ConvertTo-Json -Depth 5
Invoke-RestMethod -Uri "http://127.0.0.1:8000/alerts?acknowledged=false" | ConvertTo-Json -Depth 5
Invoke-RestMethod -Uri "http://127.0.0.1:8000/alerts?agent_id=1&limit=10" | ConvertTo-Json -Depth 5

# Acknowledge a single alert (idempotent)
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/alerts/1/ack" | ConvertTo-Json -Depth 5

# Acknowledge all unacknowledged alerts
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/alerts/ack-all" | ConvertTo-Json -Depth 5
```

### 7. Live WebSocket Listener (`ws_listen.py` & Browser Console)
With the backend running (`.\venv\Scripts\uvicorn.exe app.main:app --port 8000`), watch live `status`, `alert`, and `metrics` events from `d:\Kushal\Projects\agentra\backend`:
```powershell
.\venv\Scripts\python.exe scripts\ws_listen.py
```
`ws_listen.py` connects to `ws://127.0.0.1:8000/ws` (or `MONITOR_WS_URL`), prints each JSON event on one line with a local timestamp prefix, sends `"ping"` every 20 seconds, and exits cleanly on `Ctrl+C` or server shutdown (`1001`).

From an allowed browser origin (`http://localhost:5173` or `http://127.0.0.1:5173`), you can also test `/ws` in DevTools Console:
```javascript
const ws = new WebSocket("ws://127.0.0.1:8000/ws");
ws.onmessage = (e) => console.log("WS:", JSON.parse(e.data));
ws.onopen = () => ws.send("ping");
```

### 8. Frontend Setup & Run
From `d:\Kushal\Projects\agentra\frontend`:
```powershell
npm.cmd install
npm.cmd run dev
```
*(If PowerShell does not block `.ps1` scripts on your machine, `npm install` and `npm run dev` also work.)*
