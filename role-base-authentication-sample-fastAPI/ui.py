"""Web UI for exploring and running every flow in test_cycle.py.

Run with:
    uv run python ui.py

Open http://127.0.0.1:8080

Starts and manages its own isolated backend uvicorn instance (with a temporary copy
of data.json) so all UI actions and restarts are safe for your real data.json.
"""

from __future__ import annotations

import atexit
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from passlib.context import CryptContext
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent
PROJECT_DATA_FILE = ROOT / "data.json"
HTML_FILE = ROOT / "ui.html"
UI_HOST = "127.0.0.1"
UI_PORT = 8080
DEFAULT_BACKEND_PORT = 8010

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def _pick_port(preferred: int) -> int:
    for candidate in (preferred, 0):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind(("127.0.0.1", candidate))
                return s.getsockname()[1]
        except OSError:
            continue
    raise RuntimeError("Could not find a free local port")


def _assign_kill_on_close_job(proc: subprocess.Popen):
    """Put child in a Windows Job Object that kills it when this process exits for any reason.

    Returns the job HANDLE (must stay open while child should run), or None if unavailable.
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class BasicLimitInfo(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class IoCounters(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        class ExtendedLimitInfo(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BasicLimitInfo),
                ("IoInfo", IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = ExtendedLimitInfo()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
        if ok and kernel32.AssignProcessToJobObject(job, wintypes.HANDLE(int(proc._handle))):
            return job
        kernel32.CloseHandle(job)
    except Exception:
        pass
    return None


class ManagedBackend:
    """Owns one backend uvicorn subprocess using an isolated working directory."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.work_dir = Path(tempfile.mkdtemp(prefix="fastapi-rbac-ui-"))
        self.data_file = self.work_dir / "data.json"
        self.log_path = self.work_dir / "backend.log"
        self.port = DEFAULT_BACKEND_PORT
        self.proc: subprocess.Popen | None = None
        self._log_handle = None
        self._job_handle = None
        self.reset_data_sync()
        atexit.register(self.shutdown)

    def reset_data_sync(self) -> None:
        shutil.copy2(PROJECT_DATA_FILE, self.data_file)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def status(self) -> dict:
        with self.lock:
            running = self.is_running()
            users = []
            if self.data_file.exists():
                try:
                    raw = json.loads(self.data_file.read_text(encoding="utf-8")).get("users", {})
                    users = [
                        {"username": name, "role": info.get("role", "?")} for name, info in raw.items()
                    ]
                except (OSError, json.JSONDecodeError):
                    pass
            return {
                "running": running,
                "port": self.port if running else None,
                "base_url": self.base_url if running else None,
                "isolated_data_file": str(self.data_file),
                "users": users,
            }

    def start(self) -> dict:
        with self.lock:
            if self.is_running():
                return self.status()
            for _ in range(3):
                self.port = _pick_port(self.port)
                self._log_handle = open(self.log_path, "ab")
                self.proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "uvicorn",
                        "--app-dir",
                        str(ROOT),
                        "main:app",
                        "--host",
                        "127.0.0.1",
                        "--port",
                        str(self.port),
                        "--log-level",
                        "warning",
                    ],
                    cwd=str(self.work_dir),
                    stdout=self._log_handle,
                    stderr=subprocess.STDOUT,
                    env={**os.environ, "NO_PROXY": "*", "no_proxy": "*"},
                )
                self._job_handle = _assign_kill_on_close_job(self.proc)
                deadline = time.monotonic() + 20
                ready = False
                while time.monotonic() < deadline:
                    if self.proc.poll() is not None:
                        break
                    code, _ = self.request("GET", "/openapi.json")
                    if code == 200:
                        ready = True
                        break
                    time.sleep(0.25)
                if ready:
                    return self.status()
                self._stop_locked()
            raise HTTPException(status_code=500, detail="Managed backend server failed to start")

    def _close_job_handle(self) -> None:
        if self._job_handle is not None and sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.kernel32.CloseHandle(self._job_handle)
            except Exception:
                pass
        self._job_handle = None

    def _stop_locked(self) -> None:
        # Closing the job handle with KILL_ON_JOB_CLOSE kills the child immediately on Windows.
        self._close_job_handle()
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        elif self.proc is not None:
            self.proc.wait(timeout=5)
        self.proc = None
        if self._log_handle is not None:
            self._log_handle.close()
            self._log_handle = None

    def stop(self) -> dict:
        with self.lock:
            self._stop_locked()
            return self.status()

    def restart(self) -> dict:
        with self.lock:
            self._stop_locked()
            time.sleep(0.2)
            return self.start()

    def reset_data_and_restart(self) -> dict:
        with self.lock:
            self._stop_locked()
            self.reset_data_sync()
            time.sleep(0.2)
            return self.start()

    def shutdown(self) -> None:
        try:
            with self.lock:
                self._stop_locked()
            shutil.rmtree(self.work_dir, ignore_errors=True)
        except Exception:
            pass

    def request(
        self,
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
        if token is not None and token != "":
            headers["Authorization"] = f"Bearer {token}"
        if raw_auth_header is not None and raw_auth_header != "":
            headers["Authorization"] = raw_auth_header

        req = urllib.request.Request(
            self.base_url + path, data=data, headers=headers, method=method
        )
        try:
            with OPENER.open(req, timeout=15) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                code = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            code = exc.code
        except (urllib.error.URLError, OSError) as exc:
            return 0, {"error": f"Could not reach backend server: {exc}"}

        try:
            return code, json.loads(raw)
        except json.JSONDecodeError:
            return code, raw


class ProxyRequest(BaseModel):
    method: str = "GET"
    path: str
    json_body: dict | None = None
    form_body: dict | None = None
    token: str | None = None
    raw_auth_header: str | None = None


class StoredCheckRequest(BaseModel):
    username: str
    password: str


manager = ManagedBackend()
cycle_lock = threading.Lock()


def run_full_cycle() -> dict:
    """Run the exact same 20 checks as test_cycle.py against the managed backend."""
    project_before = PROJECT_DATA_FILE.read_bytes()
    results: list[dict] = []

    def record(group: str, ok: bool, name: str, detail: str = "") -> None:
        results.append({"group": group, "ok": bool(ok), "name": name, "detail": detail})

    def call(method: str, path: str, **kwargs):
        return manager.request(method, path, **kwargs)

    with manager.lock:
        # Deterministic clean slate so 'alice' is guaranteed not to pre-exist.
        manager.reset_data_and_restart()

        # 1. Docs / OpenAPI schema
        code, body = call("GET", "/openapi.json")
        paths = sorted(body.get("paths", {}).keys()) if isinstance(body, dict) else []
        expected_paths = ["/check-all", "/check-superadmin", "/register", "/token"]
        record(
            "1. Docs & OpenAPI",
            code == 200 and paths == expected_paths,
            "OpenAPI schema lists all 4 endpoints",
            f"status={code}, paths={paths}",
        )

        # 2. Registration
        code, body = call("POST", "/register", json_body={"username": "alice", "password": "alice123"})
        record(
            "2. Registration",
            code == 200 and body == {"message": "User registered successfully"},
            "Register new user 'alice'",
            f"status={code}, body={body}",
        )

        code, body = call("POST", "/register", json_body={"username": "alice", "password": "alice123"})
        record(
            "2. Registration",
            code == 200 and body == {"message": "User already exists"},
            "Register duplicate user returns 'User already exists'",
            f"status={code}, body={body}",
        )

        saved = json.loads(manager.data_file.read_text(encoding="utf-8"))["users"]
        alice = saved.get("alice", {})
        record(
            "2. Registration",
            alice.get("role") == "user"
            and alice.get("password", "").startswith("$2")
            and "alice123" not in json.dumps(alice),
            "New user saved to data.json with role 'user' and hashed password",
            f"stored role={alice.get('role')}, hash prefix={alice.get('password', '')[:7]}..., length={len(alice.get('password', ''))}",
        )

        # 3. Login
        code, body = call("POST", "/token", form_body={"username": "user1", "password": "password"})
        has_token = isinstance(body, dict) and bool(body.get("access_token"))
        record(
            "3. Login (/token)",
            code == 200 and has_token,
            "Login with CORRECT password (user1) returns access token",
            f"status={code} (expected 200; inverted condition in authenticate_user causes 401)",
        )

        code, body = call("POST", "/token", form_body={"username": "user1", "password": "wrong-password"})
        record(
            "3. Login (/token)",
            code == 401,
            "Login with WRONG password is rejected with 401",
            f"status={code} (expected 401; inverted condition lets wrong passwords in)",
        )

        code, body = call(
            "POST", "/token", form_body={"username": "no_such_user", "password": "password"}
        )
        record(
            "3. Login (/token)",
            code == 401,
            "Login for nonexistent user returns 401",
            f"status={code}, body={body}",
        )

        # 4. RBAC
        tokens: dict[str, str] = {}
        for uname in ("user1", "admin1", "user2"):
            _, tok_body = call("POST", "/token", form_body={"username": uname, "password": "wrong-password"})
            tokens[uname] = tok_body["access_token"]

        for uname, expected in (("user1", 200), ("admin1", 200), ("user2", 403)):
            code, body = call("GET", "/check-all", token=tokens[uname])
            record(
                "4. Role-Based Access Control",
                code == expected,
                f"GET /check-all with '{uname}' -> {expected}",
                f"status={code}, body={body}",
            )

        for uname, expected in (("user1", 200), ("admin1", 403), ("user2", 403)):
            code, body = call("GET", "/check-superadmin", token=tokens[uname])
            record(
                "4. Role-Based Access Control",
                code == expected,
                f"GET /check-superadmin with '{uname}' -> {expected}",
                f"status={code}, body={body}",
            )

        code, body = call("GET", "/check-all")
        record("4. Role-Based Access Control", code == 401, "GET /check-all without token -> 401", f"status={code}, body={body}")
        code, body = call("GET", "/check-superadmin")
        record("4. Role-Based Access Control", code == 401, "GET /check-superadmin without token -> 401", f"status={code}, body={body}")

        code, body = call("GET", "/check-all", token="invalid.jwt.token")
        record(
            "4. Role-Based Access Control",
            code == 401,
            "Invalid JWT returns 401 (not crash)",
            f"status={code}, body={body} (expected 401; get_current_user returns None and authorize raises TypeError)",
        )

        # 5. Swagger UI & malformed Authorization header
        code, _ = call("GET", "/docs")
        record("5. Swagger UI & Headers", code == 200, "Swagger UI (GET /docs) serves successfully", f"status={code}")
        code, body = call("GET", "/check-all", raw_auth_header="Token not-a-bearer-token")
        record("5. Swagger UI & Headers", code == 401, "Non-bearer Authorization scheme -> 401", f"status={code}, body={body}")

        # Restart (same flow as test_cycle.py Phase 2)
        manager.restart()

        _, alice_body = call(
            "POST", "/token", form_body={"username": "alice", "password": "any-non-matching-pw"}
        )
        alice_token = isinstance(alice_body, dict) and alice_body.get("access_token")
        code, body = (
            call("GET", "/check-all", token=alice_token) if alice_token else (401, "no token issued")
        )
        record(
            "6. Persistence after restart",
            code == 403,
            "Newly registered user 'alice' persists after restart and gets 403 on /check-all (role=user)",
            f"status={code}, body={body}",
        )
        code, body = (
            call("GET", "/check-superadmin", token=alice_token) if alice_token else (401, "no token issued")
        )
        record(
            "6. Persistence after restart",
            code == 403,
            "Newly registered user 'alice' gets 403 on /check-superadmin",
            f"status={code}, body={body}",
        )

    project_after = PROJECT_DATA_FILE.read_bytes()
    passed = sum(1 for r in results if r["ok"])
    return {
        "passed": passed,
        "failed": len(results) - passed,
        "total": len(results),
        "results": results,
        "project_data_untouched": project_before == project_after,
    }


@asynccontextmanager
async def lifespan(app: FastAPI):
    manager.start()
    yield
    manager.shutdown()


app = FastAPI(title="RBAC Test Flow UI", lifespan=lifespan)


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return HTML_FILE.read_text(encoding="utf-8")


@app.get("/api/status")
def get_status() -> dict:
    return manager.status()


@app.post("/api/server/start")
def server_start() -> dict:
    return manager.start()


@app.post("/api/server/stop")
def server_stop() -> dict:
    return manager.stop()


@app.post("/api/server/restart")
def server_restart() -> dict:
    return manager.restart()


@app.post("/api/server/reset")
def server_reset() -> dict:
    """Restore isolated data.json from the pristine project copy and restart."""
    return manager.reset_data_and_restart()


@app.post("/api/request")
def proxy_request(req: ProxyRequest) -> dict:
    if not req.path.startswith("/") or req.path.startswith("//"):
        raise HTTPException(status_code=400, detail="path must be a local API path starting with '/'")
    if req.method.upper() not in {"GET", "POST", "PUT", "DELETE", "PATCH"}:
        raise HTTPException(status_code=400, detail="Unsupported HTTP method")

    start = time.perf_counter()
    code, body = manager.request(
        req.method.upper(),
        req.path,
        json_body=req.json_body,
        form_body=req.form_body,
        token=req.token,
        raw_auth_header=req.raw_auth_header,
    )
    elapsed_ms = round((time.perf_counter() - start) * 1000, 1)
    # Redact token in bulk text display only on client; return full body so UI can store/copy it.
    return {"status": code, "body": body, "elapsed_ms": elapsed_ms, "server_port": manager.port}


@app.post("/api/verify-stored")
def verify_stored(req: StoredCheckRequest) -> dict:
    """Check the stored record for a user in the isolated data.json (flow 2 check #3)."""
    data = json.loads(manager.data_file.read_text(encoding="utf-8"))
    entry = data.get("users", {}).get(req.username)
    if entry is None:
        return {"exists": False}
    stored_hash = entry.get("password", "")
    hash_ok = stored_hash.startswith("$2") and len(stored_hash) >= 50
    plaintext_absent = req.password not in json.dumps(entry)
    try:
        hash_matches = bool(pwd_context.verify(req.password, stored_hash))
    except Exception:
        hash_matches = False
    return {
        "exists": True,
        "role": entry.get("role"),
        "role_is_user": entry.get("role") == "user",
        "hash_is_bcrypt": hash_ok,
        "plaintext_absent": plaintext_absent,
        "bcrypt_hash_matches_password": hash_matches,
        "hash_preview": f"{stored_hash[:10]}…{stored_hash[-4:]}" if len(stored_hash) >= 14 else stored_hash,
        "hash_length": len(stored_hash),
    }


@app.post("/api/run-cycle")
def run_cycle_endpoint() -> dict:
    if cycle_lock.locked():
        raise HTTPException(status_code=409, detail="A full test cycle is already running.")
    with cycle_lock:
        return run_full_cycle()


if __name__ == "__main__":
    print(f"\n  RBAC Flow UI:  http://{UI_HOST}:{UI_PORT}")
    print(f"  Managed backend server (isolated data.json): port {DEFAULT_BACKEND_PORT} (or next free)\n")
    try:
        uvicorn.run(app, host=UI_HOST, port=UI_PORT, log_level="info")
    finally:
        manager.shutdown()
