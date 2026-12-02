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
│   ├── requirements.txt  # Pinned Python dependencies
│   ├── app/
│   │   ├── main.py       # FastAPI app, CORS, lifespan, router registration
│   │   ├── config.py     # Root .env loader and constants
│   │   ├── database.py   # SQLite engine and short-lived session helper
│   │   ├── models.py     # SQLModel tables and UTC "Z" timestamp serializer
│   │   ├── status.py     # Status transitions and 5s background checker
│   │   ├── ws.py         # WebSocket manager and broadcaster
│   │   ├── notifier.py   # Telegram alert helper (Member 2)
│   │   ├── process_manager.py # Subprocess Start/Stop/Restart manager (Member 2)
│   │   └── routers/      # API routes (heartbeat, agents, alerts, control, history)
│   └── tests/
│       └── test_api.py   # FastAPI TestClient API tests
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

- **Member 1:** Backend core (`main.py`, `config.py`, `database.py`, `models.py`, `status.py`, `ws.py`, `routers/heartbeat.py`, `routers/agents.py`, `routers/alerts.py`), API tests, `docs/CONTRACT.md`, and repo setup.
- **Member 2:** Agent runner (`agents/agent.py`), subprocess management (`process_manager.py`, `routers/control.py`), history endpoint (`routers/history.py`), Telegram alerts (`notifier.py`), and `frontend/src/components/History.jsx`.
- **Member 3:** Frontend dashboard UI/UX (`frontend/src/`), WebSocket live updates, status filter, alert bell, toasts, and browser notifications.

---

## Setup & Run (Windows PowerShell)

### 1. Environment File
From `d:\Kushal\Projects\agentra`:
```powershell
copy .env.example .env
```
By default `LLM_PROVIDER=mock` works without any API keys.

### 2. Backend Setup & Run
From `d:\Kushal\Projects\agentra\backend`:
```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\uvicorn.exe app.main:app --port 8000
```
> **Important Windows `--reload` Note:** Always run `uvicorn` **without** `--reload` when testing Start/Stop/Restart of agent subprocesses. On Windows, `--reload` spawns a parent reloader process and can leave agent subprocesses running if reloaded or interrupted.

If your PowerShell Execution Policy allows activating the virtual environment directly, you can also run:
```powershell
.\venv\Scripts\Activate.ps1
uvicorn app.main:app --port 8000
```

### 3. Frontend Setup & Run
From `d:\Kushal\Projects\agentra\frontend`:
```powershell
npm.cmd install
npm.cmd run dev
```
*(If PowerShell does not block `.ps1` scripts on your machine, `npm install` and `npm run dev` also work.)*

---

## Manual Smoke Test Steps (Current Scaffold)

1. **Start Backend (Terminal 1):**
   Run `.\venv\Scripts\uvicorn.exe app.main:app --port 8000` inside `backend\`.
   Open `http://127.0.0.1:8000/health` and `http://127.0.0.1:8000/docs`.
2. **Verify Seeded Agents:**
   In `/docs`, execute `GET /agents`. Confirm 3 agents (`Support Bot`, `Data Analyzer`, `Code Helper`), all with status `"inactive"` and UTC timestamps ending in `"Z"` (or `null` for `last_heartbeat`).
3. **Verify Stub Route:**
   In `/docs`, execute `POST /heartbeat` and confirm it returns HTTP `501`.
4. **Start Frontend (Terminal 2):**
   Run `npm.cmd run dev` inside `frontend\` and open `http://localhost:5173`.
   Confirm `Backend: connected` appears in green. Stop the backend (`Ctrl+C`) and refresh the page to confirm `Backend: not reachable` appears in red.
5. **Run Backend Tests:**
   From `backend\`, run `.\venv\Scripts\pytest.exe`.
6. **Reset Database:**
   Stop the backend, delete `backend\agentra.db`, and start the backend again to re-seed fresh tables.
