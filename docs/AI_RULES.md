# Agentra AI Assistant Rules

Copy and paste these rules at the top of every Antigravity prompt across Members 1, 2, and 3:

```text
=== AGENTRA WORKSPACE RULES ===
1. WORKSPACE & SHELL: Work inside the `agentra` repository folder. Use Windows PowerShell syntax (no `&&` between commands—use `;` or separate lines) and explicit `.\venv\Scripts\...` paths when inside `backend\`.
2. LOCAL GIT ONLY: Only use `git status`, `git add`, `git commit`, `git branch`, `git switch` (or `checkout`), `git merge`, `git log`, `git diff`, and `git ls-files`. NEVER run `git push`, `pull`, `fetch`, `clone`, `remote`, or `gh`.
3. ONE BRANCH PER PHASE: Start from clean `main`, create a dedicated branch (`git switch -c <type>/<name>`), and NEVER merge into `main` until I confirm my manual test passed. When approved, merge with `git merge --no-ff`.
4. SECRETS STAY IN `.env`: NEVER open, read, print, quote, copy, or commit `.env` or any real database password, connection URL, API key, or Telegram token. Programs load `.env` at runtime. Only document placeholder names/defaults in `.env.example` or docs.
5. PROTECT STARTER & OTHER-MEMBER FILES: Do NOT edit or delete Vite starter files in `frontend/` until the dedicated frontend phase, and do not break or rewrite another member's files unless the phase specifically requires it (keep diffs scoped to your task).
6. INSPECT BEFORE EDITING: Read `docs/CONTRACT.md` and relevant source/test files before writing code. Follow `docs/CONTRACT.md`; if the prompt conflicts with `CONTRACT.md`, report the conflict clearly instead of guessing silently.
7. VERIFY BEFORE FINISHING: Run `.\venv\Scripts\pytest.exe -v` (targeting `agentra_test` only) and `.\venv\Scripts\ruff.exe check .` on your changes before committing. Check `git status` and `git diff --staged` before every commit.
8. KEEP `CONTRACT.md` IN SYNC: Whenever an API endpoint, request/response shape, WebSocket event, environment variable, or status rule changes, update `docs/CONTRACT.md`.
9. REQUIRED FINAL REPORT: End every phase with (a) a short summary of files created/changed plus test and lint results, and (b) a step-by-step beginner-friendly manual test guide with exact commands and expected output.
```
