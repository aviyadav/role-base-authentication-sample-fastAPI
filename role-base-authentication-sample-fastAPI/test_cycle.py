"""End-to-end test cycle for the FastAPI role-based auth app (stdlib only).

Run with:
    uv run python test_cycle.py

Starts uvicorn on a temporary port with an isolated copy of data.json, exercises
every endpoint and role combination (plus negative cases), restarts once to verify
persisted users are loaded, and cleans up everything it started.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_FILE = ROOT / "data.json"
HOST = "127.0.0.1"
PORT = 8765
BASE_URL = f"http://{HOST}:{PORT}"

# Bypass any system/sandbox HTTP proxy for localhost requests.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

results: list[tuple[bool, str, str]] = []


def record(ok: bool, name: str, detail: str = "") -> None:
    status = "PASS" if ok else "FAIL"
    results.append((ok, name, detail))
    print(f"[{status}] {name}" + (f" -> {detail}" if detail else ""))


def request(
    method: str,
    path: str,
    *,
    json_body: dict | None = None,
    form_body: dict | None = None,
    token: str | None = None,
    raw_auth_header: str | None = None,
) -> tuple[int, object]:
    headers = {}
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif form_body is not None:
        data = urllib.parse.urlencode(form_body).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if raw_auth_header is not None:
        headers["Authorization"] = raw_auth_header

    req = urllib.request.Request(
        BASE_URL + path, data=data, headers=headers, method=method
    )
    try:
        with OPENER.open(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
            code = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        code = exc.code

    try:
        body: object = json.loads(raw)
    except json.JSONDecodeError:
        body = raw
    return code, body


def start_server(work_dir: Path, log_file) -> subprocess.Popen:
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "--app-dir",
            str(ROOT),
            "main:app",
            "--host",
            HOST,
            "--port",
            str(PORT),
            "--log-level",
            "warning",
        ],
        cwd=str(work_dir),
        stdout=log_file,
        stderr=subprocess.STDOUT,
        env={**os.environ, "NO_PROXY": "*", "no_proxy": "*"},
    )
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"Server exited early with code {proc.returncode}")
        try:
            code, _ = request("GET", "/openapi.json")
            if code == 200:
                return proc
        except urllib.error.URLError, OSError:
            pass
        time.sleep(0.3)
    stop_server(proc)
    raise RuntimeError("Server did not become ready within 20 seconds")


def stop_server(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def run_checks(work_dir: Path, log_path: Path) -> None:
    proc: subprocess.Popen | None = None
    # Close log_file only AFTER the child process exits so Windows releases its file locks.
    with open(log_path, "wb") as log_file:
        try:
            # ---------- Phase 1: startup, registration, login, RBAC ----------
            print("--- Starting server (isolated data.json copy) ---")
            proc = start_server(work_dir, log_file)

            print("\n1. Docs / OpenAPI schema")
            code, body = request("GET", "/openapi.json")
            paths = (
                sorted(body.get("paths", {}).keys()) if isinstance(body, dict) else []
            )
            expected_paths = ["/check-all", "/check-superadmin", "/register", "/token"]
            record(
                code == 200 and paths == expected_paths,
                "OpenAPI schema lists all 4 endpoints",
                f"status={code}, paths={paths}",
            )

            print("\n2. Registration (POST /register)")
            code, body = request(
                "POST",
                "/register",
                json_body={"username": "alice", "password": "alice123"},
            )
            record(
                code == 200 and body == {"message": "User registered successfully"},
                "Register new user 'alice'",
                f"status={code}, body={body}",
            )

            code, body = request(
                "POST",
                "/register",
                json_body={"username": "alice", "password": "alice123"},
            )
            record(
                code == 200 and body == {"message": "User already exists"},
                "Register duplicate user returns 'User already exists'",
                f"status={code}, body={body}",
            )

            saved = json.loads((work_dir / "data.json").read_text())["users"]
            alice = saved.get("alice", {})
            record(
                alice.get("role") == "user"
                and alice.get("password", "").startswith("$2")
                and "alice123" not in json.dumps(alice),
                "New user saved to data.json with role 'user' and hashed password",
                f"stored entry={alice}",
            )

            print("\n3. Login (POST /token, OAuth2 form data)")
            code, body = request(
                "POST",
                "/token",
                form_body={"username": "user1", "password": "password"},
            )
            has_token = isinstance(body, dict) and bool(body.get("access_token"))
            shown_body = "<token issued>" if has_token else body
            record(
                code == 200 and has_token,
                "Login with CORRECT password (user1) returns access token",
                f"status={code}, body={shown_body} "
                "(expected 200; inverted condition in authenticate_user causes 401)",
            )

            code, body = request(
                "POST",
                "/token",
                form_body={"username": "user1", "password": "wrong-password"},
            )
            shown_body = (
                "<token issued>"
                if isinstance(body, dict) and body.get("access_token")
                else body
            )
            record(
                code == 401,
                "Login with WRONG password is rejected with 401",
                f"status={code}, body={shown_body} (expected 401; inverted condition lets wrong passwords in)",
            )

            code, body = request(
                "POST",
                "/token",
                form_body={"username": "no_such_user", "password": "password"},
            )
            record(
                code == 401,
                "Login for nonexistent user returns 401",
                f"status={code}, body={body}",
            )

            print(
                "\n4. Role-based access control (GET /check-all, GET /check-superadmin)"
            )
            # Obtain real JWTs via /token (current login behavior) to exercise RBAC end-to-end.
            tokens: dict[str, str] = {}
            for uname in ("user1", "admin1", "user2"):
                _, tok_body = request(
                    "POST",
                    "/token",
                    form_body={"username": uname, "password": "wrong-password"},
                )
                tokens[uname] = tok_body["access_token"]

            for uname, expected in (("user1", 200), ("admin1", 200), ("user2", 403)):
                code, body = request("GET", "/check-all", token=tokens[uname])
                record(
                    code == expected,
                    f"GET /check-all with '{uname}' -> {expected}",
                    f"status={code}, body={body}",
                )

            for uname, expected in (("user1", 200), ("admin1", 403), ("user2", 403)):
                code, body = request("GET", "/check-superadmin", token=tokens[uname])
                record(
                    code == expected,
                    f"GET /check-superadmin with '{uname}' -> {expected}",
                    f"status={code}, body={body}",
                )

            code, body = request("GET", "/check-all")
            record(
                code == 401,
                "GET /check-all without token -> 401",
                f"status={code}, body={body}",
            )
            code, body = request("GET", "/check-superadmin")
            record(
                code == 401,
                "GET /check-superadmin without token -> 401",
                f"status={code}, body={body}",
            )

            code, body = request("GET", "/check-all", token="invalid.jwt.token")
            record(
                code == 401,
                "Invalid JWT returns 401 (not crash)",
                f"status={code}, body={body} "
                "(expected 401; get_current_user returns None and authorize raises TypeError)",
            )

            print("\n5. Swagger UI and malformed Authorization header")
            code, _ = request("GET", "/docs")
            record(
                code == 200,
                "Swagger UI (GET /docs) serves successfully",
                f"status={code}",
            )

            code, body = request(
                "GET", "/check-all", raw_auth_header="Token not-a-bearer-token"
            )
            record(
                code == 401,
                "Non-bearer Authorization scheme -> 401",
                f"status={code}, body={body}",
            )

            # ---------- Phase 2: restart to load persisted users ----------
            print("\n--- Restarting server to reload users from data.json ---")
            stop_server(proc)
            proc = start_server(work_dir, log_file)

            _, alice_body = request(
                "POST",
                "/token",
                form_body={"username": "alice", "password": "any-non-matching-pw"},
            )
            alice_token = isinstance(alice_body, dict) and alice_body.get(
                "access_token"
            )
            code, body = (
                request("GET", "/check-all", token=alice_token)
                if alice_token
                else (401, "no token issued")
            )
            record(
                code == 403,
                "Newly registered user 'alice' persists after restart and gets 403 on /check-all (role=user)",
                f"status={code}, body={body}",
            )
            code, body = (
                request("GET", "/check-superadmin", token=alice_token)
                if alice_token
                else (401, "no token issued")
            )
            record(
                code == 403,
                "Newly registered user 'alice' gets 403 on /check-superadmin",
                f"status={code}, body={body}",
            )
        finally:
            if proc is not None:
                stop_server(proc)


def main() -> int:
    original_bytes = DATA_FILE.read_bytes()
    print("=== FastAPI Role-Based Auth: Full Feature Test Cycle ===\n")

    with tempfile.TemporaryDirectory(
        prefix="fastapi-auth-test-", ignore_cleanup_errors=True
    ) as tmp:
        work_dir = Path(tmp)
        shutil.copy2(DATA_FILE, work_dir / "data.json")
        run_checks(work_dir, work_dir / "server.log")

    if DATA_FILE.read_bytes() != original_bytes:
        print("\nWARNING: project data.json changed unexpectedly!")

    passed = sum(1 for ok, _, _ in results if ok)
    failed = len(results) - passed
    print(
        f"\n=== Summary: {passed} passed, {failed} failed out of {len(results)} checks ==="
    )
    if failed:
        print("Failing checks (all due to application logic bugs, not server startup):")
        for ok, name, detail in results:
            if not ok:
                print(f"  - {name}\n      {detail}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
