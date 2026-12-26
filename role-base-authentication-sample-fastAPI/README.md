# Role-Based Authentication Sample (FastAPI)

- Source article: https://rajansahu713.medium.com/securing-your-fastapi-application-with-role-based-authentication-44030357fa6f
- Original code: https://github.com/rajansahu713/FastAPI-Projects/tree/main/Role%20Base%20Authentication

## Endpoints

| Method | Path | Auth required | Description |
|---|---|---|---|
| `POST` | `/register` | None | Registers a user (JSON body: `username`, `password`). Saved with role `"user"` and a bcrypt password hash. |
| `POST` | `/token` | None | OAuth2 password login (**form-encoded** `username`, `password`, not JSON). Returns a JWT bearer token. |
| `GET` | `/check-all` | Bearer token, role `admin` or `superadmin` | Returns 200 for admin/superadmin, 403 for `user`. |
| `GET` | `/check-superadmin` | Bearer token, role `superadmin` | Returns 200 for superadmin, 403 for other roles. |
| `GET` | `/docs` | None | Swagger UI for interactive testing. |

Seeded users in `data.json` (all have password `password`):

| Username | Role | Password |
|---|---|---|
| `user1` | `superadmin` | `password` |
| `admin1` | `admin` | `password` |
| `user2` | `user` | `password` |
| `user5` | `user` | `password` |

## 1. Run the server

From the project root:

```powershell
uv sync
uv run uvicorn main:app --reload
```

Or activate `.venv` first and run `uvicorn` directly:

```powershell
.\.venv\Scripts\Activate.ps1
uvicorn main:app --reload
```

- Server: http://127.0.0.1:8000
- Swagger UI: http://127.0.0.1:8000/docs
- Stop with `Ctrl+C`. Run from the project root so relative `data.json` paths resolve correctly.

---

## 2. Option A: Automated end-to-end test cycle (recommended)

Open a **second terminal** (leave the server in Terminal 1 running, or stop it — the script starts its own server on port `8765`):

```powershell
uv run python test_cycle.py
```

What `test_cycle.py` does:

1. Starts its own `uvicorn` server on `127.0.0.1:8765` using a **temporary copy** of `data.json` (your real `data.json` is never modified).
2. Runs **20 checks** covering OpenAPI/Swagger UI, registration (new + duplicate), password hashing on disk, login (correct/wrong/nonexistent user), all role combinations on both protected endpoints, missing/malformed/invalid tokens, and Swagger UI.
3. Restarts its server once to verify newly registered users are loaded from disk, checks their role permissions, and cleans up the server process and temp files.

Exit code is `0` when all checks pass, `1` while the known application bugs below are unfixed.

### Current verified result: 17 passed, 3 failed

| Result | Feature | Observed outcome |
|---|---|---|
| PASS | OpenAPI schema, Swagger UI `/docs` | 200 OK, all 4 endpoints listed |
| PASS | `POST /register` (new user, duplicate, bcrypt hash + `role: "user"` saved) | Works as coded |
| **FAIL (bug #1)** | `POST /token` with **correct** password | Returns **401** instead of a token |
| **FAIL (bug #1)** | `POST /token` with **wrong** password | Returns **200 + token** instead of 401 |
| PASS | `POST /token` for nonexistent user | 401 |
| PASS | `GET /check-all` with `superadmin` / `admin` / `user` | 200 / 200 / 403 |
| PASS | `GET /check-superadmin` with `superadmin` / `admin` / `user` | 200 / 403 / 403 |
| PASS | Missing or non-bearer `Authorization` header | 401 |
| **FAIL (bug #2)** | Malformed/invalid JWT | **500 Internal Server Error** instead of 401 |
| PASS | Newly registered user after server restart | Loaded from `data.json`; gets 403 on admin/superadmin routes (`role="user"`) |

---

## 3. Web UI for all test flows

A browser dashboard (`ui.py` + `ui.html`, no extra dependencies) covering every flow in `test_cycle.py`.

```powershell
uv run python ui.py
```

Open **http://127.0.0.1:8080** in your browser (stop with `Ctrl+C`).

What the UI does:

- **Owns an isolated backend server**: automatically starts and manages its own `uvicorn` instance on a separate port (default `8010`) using a **temporary copy** of `data.json`, so the UI's start/stop/restart controls and registration tests never touch your real `data.json` or your server on port `8000`.
- **Top control bar**: start, restart, reset isolated `data.json` to pristine, or stop the backend, plus a direct link to the backend's Swagger UI (`/docs`).
- **Run full test cycle (20 checks)** button: runs the exact same 20 checks as `test_cycle.py` (including a mid-run server restart for the persistence flow) and renders a pass/fail summary bar, per-group results, `All / Failed only / Passed only` filters, and confirmation that your real `data.json` is untouched.
- **Interactive panels** (left sidebar) for exploring flows step by step:
  1. **Docs & OpenAPI** — fetches `/openapi.json`, verifies the 4 expected paths, and checks `GET /docs`.
  2. **Registration** — register or duplicate-register a user, inspect bcrypt hash preview/length, role (`user`), plaintext absence, and live `passlib` verification, plus a one-click restart button.
  3. **Login & JWT** — preset buttons for correct password, wrong password, and nonexistent user, a custom login form, token reveal/copy, and client-side decoded JWT payload (`sub`, `exp`).
  4. **RBAC matrix** — runs `/check-all` and `/check-superadmin` across `superadmin`, `admin`, `user`, any registered user, missing token, invalid JWT, and non-bearer scheme, color-coding status codes against expected values and showing each JSON response.
  5. **Restart & persistence** — 3-step wizard (or one-click run all): register → restart backend without resetting data → log in and verify 403 on both protected endpoints.

Process cleanup is handled on exit, and on Windows the backend runs inside a Job Object so it is terminated automatically even if `ui.py` is force-closed.

---

## 4. Option B: Manual command cycle (two terminals)

Start the server in Terminal 1 and run the test commands in a second terminal from the project root. Both workflows back up `data.json` at the start and restore it at step 8 so test registrations don't persist.

### Terminal 1 — start the server

PowerShell (on Linux, run `cd` into the project root and then `uv sync` / `uv run uvicorn main:app --reload`):

```powershell
cd D:\github-base\role-base-authentication-sample-fastAPI\role-base-authentication-sample-fastAPI
uv sync
uv run uvicorn main:app --reload
```

### Terminal 2 (PowerShell 7+) — run all test commands

Requires PowerShell 7+ (`pwsh`) so `-SkipHttpErrorCheck` is available on `Invoke-WebRequest`. Run from the project root.

**Part 1 — run while the server is running (steps 0–6):**

```powershell
# ---- 0. Setup & backup ----
Copy-Item data.json data.json.bak -Force
$base = "http://127.0.0.1:8000"

# ---- 1. Docs & OpenAPI ----
(Invoke-WebRequest "$base/docs" -SkipHttpErrorCheck).StatusCode                        # 200
(Invoke-RestMethod "$base/openapi.json").paths.PSObject.Properties.Name               # lists all 4 endpoints

# ---- 2. Register a user (JSON body) ----
Invoke-RestMethod -Uri "$base/register" -Method Post -ContentType "application/json" `
    -Body '{"username":"alice","password":"alice123"}'
# -> @{message='User registered successfully'}

# Duplicate registration
Invoke-RestMethod -Uri "$base/register" -Method Post -ContentType "application/json" `
    -Body '{"username":"alice","password":"alice123"}'
# -> @{message='User already exists'}

# ---- 3. Login (POST /token expects FORM data, not JSON) ----
# Current behavior (bug #1): correct password -> 401, wrong password -> 200 token.
(Invoke-WebRequest "$base/token" -Method Post -SkipHttpErrorCheck `
    -Body @{ username = "user1"; password = "password" }).StatusCode                  # currently 401 (expected 200 once fixed)
(Invoke-WebRequest "$base/token" -Method Post -SkipHttpErrorCheck `
    -Body @{ username = "user1"; password = "wrong" }).StatusCode                     # currently 200 (expected 401 once fixed)

# Obtain real JWTs per role via /token to exercise RBAC now (uses current login behavior;
# once bug #1 is fixed, change "x" below to "password"):
$tSuper = (Invoke-RestMethod "$base/token" -Method Post -Body @{ username = "user1"; password = "x" }).access_token
$tAdmin = (Invoke-RestMethod "$base/token" -Method Post -Body @{ username = "admin1"; password = "x" }).access_token
$tUser  = (Invoke-RestMethod "$base/token" -Method Post -Body @{ username = "user2"; password = "x" }).access_token

$hSuper = @{ Authorization = "Bearer $tSuper" }
$hAdmin = @{ Authorization = "Bearer $tAdmin" }
$hUser  = @{ Authorization = "Bearer $tUser" }

# ---- 4. GET /check-all (admin & superadmin -> 200, user -> 403, none -> 401) ----
(Invoke-WebRequest "$base/check-all" -Headers $hSuper -SkipHttpErrorCheck).StatusCode # 200
(Invoke-WebRequest "$base/check-all" -Headers $hAdmin -SkipHttpErrorCheck).StatusCode # 200
(Invoke-WebRequest "$base/check-all" -Headers $hUser  -SkipHttpErrorCheck).StatusCode # 403
(Invoke-WebRequest "$base/check-all" -SkipHttpErrorCheck).StatusCode                   # 401

# ---- 5. GET /check-superadmin (superadmin -> 200, others -> 403) ----
(Invoke-WebRequest "$base/check-superadmin" -Headers $hSuper -SkipHttpErrorCheck).StatusCode # 200
(Invoke-WebRequest "$base/check-superadmin" -Headers $hAdmin -SkipHttpErrorCheck).StatusCode # 403
(Invoke-WebRequest "$base/check-superadmin" -Headers $hUser  -SkipHttpErrorCheck).StatusCode # 403
(Invoke-WebRequest "$base/check-superadmin" -SkipHttpErrorCheck).StatusCode                   # 401

# ---- 6. Invalid token (currently 500, see bug #2; expected 401) ----
(Invoke-WebRequest "$base/check-all" -Headers @{ Authorization = "Bearer bad.token" } -SkipHttpErrorCheck).StatusCode
```

**Part 2 — restart the server, then run in the same Terminal 2 window (steps 7–8):**

In Terminal 1 press `Ctrl+C` and start it again with `uv run uvicorn main:app --reload`. This loads the newly registered `alice` into `USERS` (needed because `USERS` is only loaded at startup — bug #3). Then run this in the same PowerShell window so `$base` is still set:

```powershell
# ---- 7. Test newly persisted user 'alice' (change "x" to "alice123" once bug #1 is fixed) ----
$tAlice = (Invoke-RestMethod "$base/token" -Method Post -Body @{ username = "alice"; password = "x" }).access_token
(Invoke-WebRequest "$base/check-all" -Headers @{ Authorization = "Bearer $tAlice" } -SkipHttpErrorCheck).StatusCode          # 403 (role is "user")
(Invoke-WebRequest "$base/check-superadmin" -Headers @{ Authorization = "Bearer $tAlice" } -SkipHttpErrorCheck).StatusCode   # 403

# ---- 8. Restore original data.json ----
Move-Item data.json.bak data.json -Force
```

### Terminal 2 (Linux / bash) — run all test commands

Requires `curl` and `python3` (both commonly preinstalled; `python3` is used only to parse the JSON `access_token`, so `jq` is not needed). Run from the project root after starting the server as in Terminal 1.

**Part 1 — run while the server is running (steps 0–6):**

```bash
# ---- 0. Setup & backup ----
cp data.json data.json.bak
base="http://127.0.0.1:8000"

# Helper: print only the HTTP status code (curl -d sends form-urlencoded data)
status() {
    local method="$1" path="$2"
    shift 2
    curl -s -o /dev/null -w "%{http_code}\n" -X "$method" "$base$path" "$@"
}

# ---- 1. Docs & OpenAPI ----
status GET /docs                                                                  # 200
curl -s "$base/openapi.json" | python3 -c "import sys, json; print(list(json.load(sys.stdin)['paths'].keys()))"

# ---- 2. Register a user (JSON body) ----
curl -s -X POST "$base/register" -H "Content-Type: application/json" \
     -d '{"username":"alice","password":"alice123"}'; echo
# -> {"message":"User registered successfully"}

# Duplicate registration
curl -s -X POST "$base/register" -H "Content-Type: application/json" \
     -d '{"username":"alice","password":"alice123"}'; echo
# -> {"message":"User already exists"}

# ---- 3. Login (POST /token expects FORM data, not JSON) ----
# Current behavior (bug #1): correct password -> 401, wrong password -> 200 token.
status POST /token -d "username=user1&password=password"                          # currently 401 (expected 200 once fixed)
status POST /token -d "username=user1&password=wrong"                             # currently 200 (expected 401 once fixed)

# Obtain real JWTs per role via /token to exercise RBAC now (uses current login behavior;
# once bug #1 is fixed, change "x" below to "password"):
json_token() { python3 -c "import sys, json; print(json.load(sys.stdin)['access_token'])"; }

tSuper=$(curl -s -X POST "$base/token" -d "username=user1&password=x" | json_token)
tAdmin=$(curl -s -X POST "$base/token" -d "username=admin1&password=x" | json_token)
tUser=$(curl -s  -X POST "$base/token" -d "username=user2&password=x" | json_token)

# ---- 4. GET /check-all (admin & superadmin -> 200, user -> 403, none -> 401) ----
status GET /check-all -H "Authorization: Bearer $tSuper"                          # 200
status GET /check-all -H "Authorization: Bearer $tAdmin"                          # 200
status GET /check-all -H "Authorization: Bearer $tUser"                           # 403
status GET /check-all                                                             # 401

# ---- 5. GET /check-superadmin (superadmin -> 200, others -> 403) ----
status GET /check-superadmin -H "Authorization: Bearer $tSuper"                   # 200
status GET /check-superadmin -H "Authorization: Bearer $tAdmin"                   # 403
status GET /check-superadmin -H "Authorization: Bearer $tUser"                    # 403
status GET /check-superadmin                                                      # 401

# ---- 6. Invalid token (currently 500, see bug #2; expected 401) ----
status GET /check-all -H "Authorization: Bearer bad.token"                        # currently 500 (expected 401 once fixed)
```

**Part 2 — restart the server, then run in the same bash session (steps 7–8):**

In Terminal 1 press `Ctrl+C` and start it again with `uv run uvicorn main:app --reload`. This loads the newly registered `alice` into `USERS` (needed because `USERS` is only loaded at startup — bug #3). Then run this in the same bash shell so `$base`, `status`, and `json_token` are still defined:

```bash
# ---- 7. Test newly persisted user 'alice' (change "x" to "alice123" once bug #1 is fixed) ----
tAlice=$(curl -s -X POST "$base/token" -d "username=alice&password=x" | json_token)
status GET /check-all -H "Authorization: Bearer $tAlice"                          # 403 (role is "user")
status GET /check-superadmin -H "Authorization: Bearer $tAlice"                   # 403

# ---- 8. Restore original data.json ----
mv -f data.json.bak data.json
```

---

## 5. Known application issues (why 3 checks fail)

1. **Inverted password check** (`authentications.py:38`):
   `if not user or verify_password(password, user['password']): return False` rejects correct passwords and accepts wrong ones. Should be `if not user or not verify_password(password, user['password']):`.
2. **Invalid JWT causes 500 instead of 401** (`authentications.py:64` and `authorizations.py:8`):
   `get_current_user` catches `JWTError` and returns `None`; `authorize` then evaluates `kwargs.get("current_user")['role']` on `None` (`TypeError`). `get_current_user` should raise `HTTPException(status_code=401, ...)` instead of returning `None`.
3. **New users not available until restart** (`authentications.py:14-17` and `main.py:32-40`):
   `USERS` is read from `data.json` once at import time, while `/register` writes only to `data.json`. Reload `data.json` inside `authenticate_user`/`get_current_user` (or persist users in a database) to pick up new users immediately.
