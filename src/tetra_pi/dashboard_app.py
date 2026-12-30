"""Optional FastAPI dashboard for Tetra-pi.

Install the dashboard extra and run with:
    uvicorn tetra_pi.dashboard_app:app --host 0.0.0.0 --port 8766
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
from io import BytesIO
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from zipfile import ZIP_DEFLATED, ZipFile

from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from .receiver_sync_log import get_receiver_sync_status
from .timeslot_status import build_timeslot_snapshot

from .dashboard_db import (
    delete_group,
    delete_radio_user,
    export_ttt_records,
    get_radio_context,
    import_ttt_records,
    initialize_database,
    list_groups,
    list_mcc_names,
    list_radio_users,
    list_recording_gssis,
    set_group_recording,
    set_groups_recording,
    upsert_group,
    upsert_radio_user,
    validate_ttt_import,
)

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "dashboard_static"
MCC_FILE = Path(os.environ.get(
    "TETRA_PI_MCC_FILE",
    str(APP_DIR.parents[1] / "data" / "ttt" / "TETRA_mcc.txt"),
))
DATA_DIR = Path(os.environ.get("TETRA_PI_DATA_DIR", "/var/lib/tetra-pi"))
WATERFALL_URL = os.environ.get(
    "TETRA_PI_WATERFALL_URL", "http://127.0.0.1:8765"
).rstrip("/")
DB_PATH = Path(os.environ.get("TETRA_PI_DASHBOARD_DB", str(DATA_DIR / "dashboard.sqlite3")))
RECORDINGS_DIR = Path(os.environ.get("TETRA_PI_RECORDINGS_DIR", str(DATA_DIR / "recordings"))).resolve()
RECEIVER_SYNC_LOG = Path(os.environ.get(
    "TETRA_PI_RECEIVER_SYNC_LOG", str(DATA_DIR / "receiver-sync.log")
))
COOKIE_NAME = "tetra_pi_session"
SESSION_TTL_SECONDS = 12 * 60 * 60

app = FastAPI(title="Tetra-pi Dashboard", version="0.1.0")
class LoginInput(BaseModel):
    password: str = Field(min_length=1, max_length=1024)


class GroupInput(BaseModel):
    gssi: str = Field(pattern=r"^[0-9]{1,12}$")
    mcc: str = Field(pattern=r"^[0-9]{1,3}$")
    mnc: str = Field(pattern=r"^[0-9]{1,3}$")
    label: str = Field(default="", max_length=30)
    priority: int = Field(default=0, ge=0, le=9)
    lockout_skip: bool = False


class GroupDelete(BaseModel):
    gssi: str = Field(pattern=r"^[0-9]{1,12}$")
    mcc: str = Field(pattern=r"^[0-9]{1,3}$")
    mnc: str = Field(pattern=r"^[0-9]{1,3}$")


class RecordingSelection(BaseModel):
    enabled: bool


class GroupRecordingBatchInput(BaseModel):
    gssis: list[str] = Field(min_length=1, max_length=5000)
    enabled: bool


class RecordingBatchInput(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)


class RecordingJoinInput(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=10)


class RecordingMetadataInput(BaseModel):
    starred: bool | None = None
    comment: str | None = Field(default=None, max_length=500)


class UserInput(BaseModel):
    issi: str = Field(pattern=r"^[0-9]{1,12}$")
    gssi: str = Field(pattern=r"^[0-9]{1,12}$")
    mcc: str = Field(pattern=r"^[0-9]{1,3}$")
    mnc: str = Field(pattern=r"^[0-9]{1,3}$")
    label: str = Field(default="", max_length=30)
    last_seen: str = Field(default="", max_length=64)


class UserDelete(BaseModel):
    issi: str = Field(pattern=r"^[0-9]{1,12}$")
    gssi: str = Field(pattern=r"^[0-9]{1,12}$")
    mcc: str = Field(pattern=r"^[0-9]{1,3}$")
    mnc: str = Field(pattern=r"^[0-9]{1,3}$")


class TTTImportInput(BaseModel):
    gssi_text: str | None = None
    ssi_text: str | None = None
    rec_gssi_text: str | None = None
    mcc_text: str | None = None
    status_codes_text: str | None = None
    unknown_protocols_text: str | None = None


class WaterfallToggleInput(BaseModel):
    enabled: bool


class WaterfallFrequencyInput(BaseModel):
    frequency_hz: int = Field(ge=24000000, le=1766000000)


class WaterfallGainInput(BaseModel):
    gain_db: float = Field(ge=0, le=49.6)


class WaterfallPpmInput(BaseModel):
    ppm: int = Field(ge=-200, le=200)


def _secret(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise HTTPException(
            status_code=503,
            detail=f"{name} belum ditetapkan dalam /etc/tetra-pi/dashboard.env.",
        )
    return value


def _new_session_token() -> str:
    secret = _secret("TETRA_PI_DASHBOARD_SECRET").encode("utf-8")
    expiry = str(int(time.time()) + SESSION_TTL_SECONDS)
    nonce = secrets.token_urlsafe(18)
    payload = f"{expiry}.{nonce}"
    signature = hmac.new(secret, payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload}.{signature}"


def _valid_session(token: str | None) -> bool:
    if not token:
        return False
    try:
        expiry_text, nonce, supplied_signature = token.split(".", 2)
        expiry = int(expiry_text)
        if expiry <= int(time.time()) or expiry > int(time.time()) + SESSION_TTL_SECONDS + 60:
            return False
        secret = _secret("TETRA_PI_DASHBOARD_SECRET").encode("utf-8")
        payload = f"{expiry_text}.{nonce}"
        expected = hmac.new(secret, payload.encode("ascii"), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, supplied_signature)
    except (ValueError, HTTPException):
        return False


def _client_is_lan(request: Request) -> bool:
    """Treat direct private-LAN clients as administrators.

    Cloudflare Tunnel should connect to the origin through 127.0.0.1. That
    loopback-origin path is deliberately read-only; it still requires the
    dashboard login in addition to Cloudflare Access.
    """
    if request.client is None:
        return False
    try:
        address = ipaddress.ip_address(request.client.host)
    except ValueError:
        return False
    return address.is_private and not address.is_loopback


def _require_login(request: Request) -> None:
    if not _valid_session(request.cookies.get(COOKIE_NAME)):
        raise HTTPException(status_code=401, detail="Sesi tidak sah atau telah tamat.")


def _require_lan_admin(request: Request) -> None:
    _require_login(request)
    if not _client_is_lan(request):
        raise HTTPException(
            status_code=403,
            detail="Akses luar ditetapkan read-only. Gunakan LAN untuk membuat perubahan.",
        )


def _initialize() -> None:
    mcc_text = MCC_FILE.read_text(encoding="utf-8") if MCC_FILE.is_file() else None
    initialize_database(DB_PATH, mcc_text=mcc_text)


_initialize()


@app.get("/", response_class=HTMLResponse)
def index() -> FileResponse:
    page = STATIC_DIR / "index.html"
    if not page.is_file():
        raise HTTPException(status_code=503, detail="Fail dashboard belum dipasang.")
    return FileResponse(page)


@app.get("/assets/{asset_name}")
def static_asset(asset_name: str) -> FileResponse:
    if asset_name not in {"app.css", "app.js"}:
        raise HTTPException(status_code=404, detail="Asset tidak dijumpai.")
    path = STATIC_DIR / asset_name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Asset tidak dijumpai.")
    return FileResponse(path)


@app.get("/api/session")
def session_info(request: Request) -> dict[str, Any]:
    authenticated = _valid_session(request.cookies.get(COOKIE_NAME))
    return {
        "authenticated": authenticated,
        "admin": authenticated and _client_is_lan(request),
        "remote_read_only": authenticated and not _client_is_lan(request),
    }


@app.post("/api/login")
def login(payload: LoginInput, request: Request, response: Response) -> dict[str, bool]:
    expected = _secret("TETRA_PI_DASHBOARD_PASSWORD")
    if not secrets.compare_digest(payload.password, expected):
        raise HTTPException(status_code=401, detail="Kata laluan tidak tepat.")
    response.set_cookie(
        COOKIE_NAME,
        _new_session_token(),
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        secure=(
            os.environ.get("TETRA_PI_DASHBOARD_COOKIE_SECURE", "auto") == "1"
            or (
                os.environ.get("TETRA_PI_DASHBOARD_COOKIE_SECURE", "auto") == "auto"
                and (
                    request.url.scheme == "https"
                    or request.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"
                )
            )
        ),
        samesite="strict",
        path="/",
    )
    return {"authenticated": True}


@app.post("/api/logout")
def logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="strict")
    return {"authenticated": False}


def _waterfall_upstream_request(
    path: str,
    *,
    method: str = "GET",
    form: dict[str, str | int | float] | None = None,
) -> dict[str, Any]:
    """Call the loopback-only tetra-rtlsdr control API."""
    if not path.startswith("/") or ".." in path:
        raise HTTPException(status_code=400, detail="Waterfall path tidak sah.")
    body = None
    headers = {"Accept": "application/json", "Connection": "close"}
    if form is not None:
        body = urllib.parse.urlencode(form).encode("ascii")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    request = urllib.request.Request(
        WATERFALL_URL + path, data=body, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=4) as upstream:
            raw = upstream.read(65536)
    except urllib.error.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail=f"Waterfall backend HTTP {exc.code}."
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Waterfall receiver tidak tersedia. Pastikan tetra-rtlsdr berjalan dengan -w 8765.",
        ) from exc
    try:
        result = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=502, detail="Respons waterfall backend bukan JSON yang sah."
        ) from exc
    if not isinstance(result, dict):
        raise HTTPException(status_code=502, detail="Respons waterfall backend tidak sah.")
    return result


def _waterfall_sse_stream():
    """Proxy only SSE data frames from the loopback-only RTL waterfall."""
    url = WATERFALL_URL + "/spectrum"
    while True:
        try:
            request = urllib.request.Request(
                url,
                headers={"Accept": "text/event-stream", "Cache-Control": "no-cache"},
                method="GET",
            )
            with urllib.request.urlopen(request, timeout=20) as upstream:
                for line in upstream:
                    if line.startswith(b"data:"):
                        yield line.rstrip(b"\r\n") + b"\n"
                    elif not line.strip():
                        yield b"\n"
        except (urllib.error.URLError, TimeoutError, OSError):
            yield b": waterfall source unavailable\n\n"
            time.sleep(2)


@app.get("/api/waterfall/status")
def waterfall_status(request: Request) -> dict[str, Any]:
    _require_login(request)
    result = _waterfall_upstream_request("/api/status")
    result["available"] = True
    result["runtime_controls"] = (
        "ppm" in result and "waterfall_enabled" in result
    )
    return result


@app.get("/api/receiver/status")
def receiver_status(request: Request) -> dict[str, Any]:
    _require_login(request)
    return get_receiver_sync_status(RECEIVER_SYNC_LOG)


@app.post("/api/waterfall/enabled")
def waterfall_set_enabled(payload: WaterfallToggleInput, request: Request) -> dict[str, Any]:
    _require_lan_admin(request)
    result = _waterfall_upstream_request(
        "/api/waterfall", method="POST",
        form={"enabled": int(payload.enabled)},
    )
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail="Receiver menolak perubahan status waterfall.")
    return result


@app.post("/api/waterfall/frequency")
def waterfall_set_frequency(
    payload: WaterfallFrequencyInput, request: Request
) -> dict[str, Any]:
    _require_lan_admin(request)
    status = _waterfall_upstream_request("/api/status")
    if status.get("multi"):
        raise HTTPException(
            status_code=409,
            detail="Retuning tidak dibenarkan dalam multi-channel mode.",
        )
    result = _waterfall_upstream_request(
        "/api/freq", method="POST", form={"freq_hz": payload.frequency_hz}
    )
    if not result.get("ok"):
        raise HTTPException(
            status_code=409,
            detail=result.get("msg") or "Receiver gagal menukar frequency.",
        )
    return result


@app.post("/api/waterfall/gain")
def waterfall_set_gain(payload: WaterfallGainInput, request: Request) -> dict[str, Any]:
    _require_lan_admin(request)
    result = _waterfall_upstream_request(
        "/api/gain", method="POST", form={"gain_db": payload.gain_db}
    )
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail="Receiver gagal menukar gain.")
    return result


@app.post("/api/waterfall/ppm")
def waterfall_set_ppm(payload: WaterfallPpmInput, request: Request) -> dict[str, Any]:
    _require_lan_admin(request)
    result = _waterfall_upstream_request(
        "/api/ppm", method="POST", form={"ppm": payload.ppm}
    )
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail="Receiver gagal menukar PPM.")
    return result


@app.get("/api/waterfall/stream")
def waterfall_stream(request: Request) -> StreamingResponse:
    _require_login(request)
    return StreamingResponse(
        _waterfall_sse_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


def _recording_storage_stats() -> dict[str, int]:
    with sqlite3.connect(DB_PATH) as connection:
        rows = connection.execute(
            "SELECT file_path, size_bytes, starred FROM recordings"
        ).fetchall()
    total_bytes = 0
    missing = 0
    starred_count = 0
    for file_path, stored_size, starred in rows:
        starred_count += int(bool(starred))
        path = Path(str(file_path)).resolve()
        try:
            path.relative_to(RECORDINGS_DIR)
            total_bytes += path.stat().st_size
        except (OSError, ValueError):
            missing += 1
            total_bytes += int(stored_size or 0)
    return {
        "count": len(rows),
        "total_bytes": total_bytes,
        "missing_count": missing,
        "starred_count": starred_count,
    }


@app.get("/api/overview")
def overview(request: Request) -> dict[str, Any]:
    _require_login(request)
    statuses: dict[str, str] = {}
    for service in ("tetra-pi.service", "tetra-pi-events.service", "icecast25.service"):
        try:
            result = subprocess.run(
                ["systemctl", "is-active", service],
                check=False,
                capture_output=True,
                text=True,
                timeout=2,
            )
            statuses[service] = result.stdout.strip() or "unknown"
        except (OSError, subprocess.TimeoutExpired):
            statuses[service] = "unknown"
    process_checks = {
        "tetra-rtlsdr": ["pgrep", "-x", "tetra-rtlsdr"],
        "tetra-rx": ["pgrep", "-x", "tetra-rx"],
        "Telive session": ["pgrep", "-f", "/opt/tetra-pi/upstream/telive-2/rxx"],
        "Audio bridge": ["pgrep", "-f", "tetra_pi.audio_bridge"],
        "cdecoder": ["pgrep", "-x", "cdecoder"],
        "sdecoder": ["pgrep", "-x", "sdecoder"],
        "FFmpeg": ["pgrep", "-x", "ffmpeg"],
    }
    processes: dict[str, str] = {}
    for label, command in process_checks.items():
        try:
            result = subprocess.run(
                command, check=False, capture_output=True, text=True, timeout=2,
            )
            processes[label] = "active" if result.returncode == 0 else (
                "inactive" if result.returncode == 1 else "unknown"
            )
        except (OSError, subprocess.TimeoutExpired):
            processes[label] = "unknown"

    telive_log = DATA_DIR / "telive.log"
    events_active = statuses.get("tetra-pi-events.service") == "active"
    return {
        "services": statuses,
        "processes": processes,
        "receiver": get_receiver_sync_status(RECEIVER_SYNC_LOG),
        "radio_context": get_radio_context(DB_PATH),
        "collectors": {
            "calls": {
                "enabled": True,
                "running": events_active,
                "log_exists": telive_log.is_file(),
                "log_file": str(telive_log),
            }
        },
        "groups": len(list_groups(DB_PATH)),
        "users": len(list_radio_users(DB_PATH)),
        "recording_groups": len(list_recording_gssis(DB_PATH)),
        "recording_archive": _recording_storage_stats(),
        "mcc_entries": len(list_mcc_names(DB_PATH)),
        "database": str(DB_PATH),
    }


@app.get("/api/groups")
def groups(request: Request) -> list[dict[str, Any]]:
    _require_login(request)
    return list_groups(DB_PATH)


@app.post("/api/groups")
def save_group(payload: GroupInput, request: Request) -> dict[str, bool]:
    _require_lan_admin(request)
    if ";" in payload.label or "|" in payload.label:
        raise HTTPException(status_code=422, detail="Label tidak boleh mengandungi ';' atau '|'.")
    upsert_group(
        DB_PATH,
        gssi=payload.gssi,
        mcc=payload.mcc,
        mnc=payload.mnc,
        label=payload.label,
        priority=payload.priority,
        lockout_skip=payload.lockout_skip,
    )
    return {"saved": True}


@app.delete("/api/groups")
def remove_group(payload: GroupDelete, request: Request) -> dict[str, bool]:
    _require_lan_admin(request)
    delete_group(DB_PATH, gssi=payload.gssi, mcc=payload.mcc, mnc=payload.mnc)
    return {"deleted": True}


@app.post("/api/groups/record-batch")
def toggle_recording_batch(
    payload: GroupRecordingBatchInput, request: Request
) -> dict[str, int | bool]:
    _require_lan_admin(request)
    if any(not gssi.isdigit() for gssi in payload.gssis):
        raise HTTPException(status_code=422, detail="Semua GSSI mesti nombor.")
    updated = set_groups_recording(
        DB_PATH, gssis=payload.gssis, enabled=payload.enabled
    )
    return {"updated": updated, "rec": payload.enabled}


@app.post("/api/groups/{gssi}/record")
def toggle_recording(
    gssi: str, payload: RecordingSelection, request: Request
) -> dict[str, str | bool]:
    _require_lan_admin(request)
    if not gssi.isdigit():
        raise HTTPException(status_code=422, detail="GSSI mesti nombor.")
    set_group_recording(DB_PATH, gssi=gssi, enabled=payload.enabled)
    return {"gssi": gssi, "rec": payload.enabled}


@app.get("/api/users")
def users(request: Request) -> list[dict[str, Any]]:
    _require_login(request)
    return list_radio_users(DB_PATH)


@app.post("/api/users")
def save_user(payload: UserInput, request: Request) -> dict[str, bool]:
    _require_lan_admin(request)
    if ";" in payload.label or "|" in payload.label:
        raise HTTPException(status_code=422, detail="Label tidak boleh mengandungi ';' atau '|'.")
    upsert_radio_user(
        DB_PATH,
        issi=payload.issi,
        gssi=payload.gssi,
        mcc=payload.mcc,
        mnc=payload.mnc,
        label=payload.label,
        last_seen=payload.last_seen,
    )
    return {"saved": True}


@app.delete("/api/users")
def remove_user(payload: UserDelete, request: Request) -> dict[str, bool]:
    _require_lan_admin(request)
    delete_radio_user(
        DB_PATH,
        issi=payload.issi,
        gssi=payload.gssi,
        mcc=payload.mcc,
        mnc=payload.mnc,
    )
    return {"deleted": True}


@app.get("/api/mcc")
def mcc_names(request: Request) -> list[dict[str, str]]:
    _require_login(request)
    return list_mcc_names(DB_PATH)


@app.post("/api/ttt/validate")
def validate_ttt(payload: TTTImportInput, request: Request) -> dict[str, int]:
    _require_lan_admin(request)
    try:
        return validate_ttt_import(
            gssi_text=payload.gssi_text,
            ssi_text=payload.ssi_text,
            rec_gssi_text=payload.rec_gssi_text,
            mcc_text=payload.mcc_text,
            status_codes_text=payload.status_codes_text,
            unknown_protocols_text=payload.unknown_protocols_text,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/ttt/import")
def import_ttt(payload: TTTImportInput, request: Request) -> dict[str, int]:
    _require_lan_admin(request)
    try:
        return import_ttt_records(
            DB_PATH,
            gssi_text=payload.gssi_text,
            ssi_text=payload.ssi_text,
            rec_gssi_text=payload.rec_gssi_text,
            mcc_text=payload.mcc_text,
            status_codes_text=payload.status_codes_text,
            unknown_protocols_text=payload.unknown_protocols_text,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/ttt/export")
def export_ttt(request: Request) -> JSONResponse:
    _require_lan_admin(request)
    return JSONResponse(export_ttt_records(DB_PATH))


@app.get("/api/ttt/export.zip")
def export_ttt_zip(request: Request) -> Response:
    _require_lan_admin(request)
    files = export_ttt_records(DB_PATH)
    archive = BytesIO()
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as bundle:
        for filename, content in files.items():
            bundle.writestr(filename, content)
    archive.seek(0)
    return Response(
        content=archive.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="tetra-pi-ttt-export.zip"',
            "Cache-Control": "no-store",
        },
    )


@app.get("/api/calls")
def calls(
    request: Request, limit: int = 200, active_only: bool = False
) -> list[dict[str, Any]]:
    _require_login(request)
    limit = min(max(limit, 1), 1000)
    where = (
        " WHERE state IN ('setup', 'connected', 'active')"
        " AND timeslot BETWEEN 1 AND 4"
        if active_only else ""
    )
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            "SELECT * FROM calls" + where +
            " ORDER BY started_at DESC LIMIT ?", (limit,)
        ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            gssi = item.get("gssi")
            mcc = item.get("mcc")
            mnc = item.get("mnc")
            group_label = None
            if gssi:
                group_query = """
                    SELECT label FROM groups
                    WHERE gssi=? AND (? IS NULL OR mcc=?)
                      AND (? IS NULL OR mnc=?)
                    ORDER BY mcc, mnc LIMIT 1
                """
                match = connection.execute(
                    group_query, (gssi, mcc, mcc, mnc, mnc)
                ).fetchone()
                if match:
                    group_label = match["label"] or None
            item["gssi_label"] = group_label

            for field_name in ("raw_ssi_1", "raw_ssi_2"):
                raw_id = item.get(field_name)
                label = None
                if raw_id and raw_id == gssi:
                    label = group_label
                elif raw_id:
                    user_query = """
                        SELECT DISTINCT label FROM radio_users
                        WHERE issi=? AND (? IS NULL OR mcc=?)
                          AND (? IS NULL OR mnc=?)
                          AND (? IS NULL OR gssi=?)
                    """
                    matches = connection.execute(
                        user_query,
                        (raw_id, mcc, mcc, mnc, mnc, gssi, gssi),
                    ).fetchall()
                    labels = {entry["label"] for entry in matches if entry["label"]}
                    if len(labels) == 1:
                        label = next(iter(labels))
                item[f"{field_name}_label"] = label
            result.append(item)
    return result


@app.get("/api/slots")
def timeslot_status(request: Request) -> list[dict[str, Any]]:
    _require_login(request)
    return build_timeslot_snapshot(calls(request, limit=16, active_only=True))


@app.get("/api/recordings")
def recordings(request: Request, limit: int = 200) -> list[dict[str, Any]]:
    _require_login(request)
    limit = min(max(limit, 1), 5000)
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT r.*, c.source_call_id, c.from_issi
            FROM recordings AS r
            LEFT JOIN calls AS c ON c.id = COALESCE(
                r.call_id,
                (
                    SELECT match_call.id
                    FROM calls AS match_call
                    WHERE match_call.gssi = r.gssi
                      AND substr(match_call.started_at, 1, 19) = substr(r.started_at, 1, 19)
                    ORDER BY match_call.id DESC
                    LIMIT 1
                )
            )
            ORDER BY r.started_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        file_path = Path(str(item.pop("file_path")))
        item["file_name"] = file_path.name
        try:
            resolved = file_path.resolve()
            resolved.relative_to(RECORDINGS_DIR)
            item["size_bytes"] = resolved.stat().st_size
        except (OSError, ValueError):
            item["size_bytes"] = int(item.get("size_bytes") or 0)
        result.append(item)
    return result


@app.get("/api/recordings/stats")
def recording_stats(request: Request) -> dict[str, int]:
    _require_login(request)
    return _recording_storage_stats()


def _selected_recording_rows(ids: list[int]) -> list[sqlite3.Row]:
    selected_ids = sorted(set(ids))
    if not selected_ids:
        raise HTTPException(status_code=422, detail="Pilih sekurang-kurangnya satu rakaman.")
    placeholders = ",".join("?" for _ in selected_ids)
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            f"SELECT id, file_path, format, started_at, state, starred FROM recordings WHERE id IN ({placeholders})",
            selected_ids,
        ).fetchall()
    if len(rows) != len(selected_ids):
        raise HTTPException(status_code=404, detail="Sebahagian rakaman yang dipilih tidak dijumpai.")
    rows = sorted(rows, key=lambda row: (str(row["started_at"] or ""), int(row["id"])))
    for row in rows:
        if str(row["state"]).lower() != "complete":
            raise HTTPException(status_code=409, detail="Tindakan hanya tersedia untuk rakaman yang telah lengkap.")
        path = Path(str(row["file_path"])).resolve()
        try:
            path.relative_to(RECORDINGS_DIR)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Laluan rakaman di luar direktori dibenarkan.") from exc
        if str(row["format"]).lower() != "mp3" or path.suffix.lower() != ".mp3" or not path.is_file():
            raise HTTPException(status_code=404, detail="Fail MP3 rakaman tidak dijumpai.")
    return rows


@app.post("/api/recordings/download")
def download_recordings(payload: RecordingBatchInput, request: Request) -> FileResponse:
    _require_login(request)
    rows = _selected_recording_rows(payload.ids)
    temp_dir = Path(tempfile.mkdtemp(prefix="tetra-pi-download-"))
    archive = temp_dir / "tetra-pi-recordings.zip"
    try:
        with ZipFile(archive, "w", compression=ZIP_DEFLATED) as bundle:
            used_names: set[str] = set()
            for row in rows:
                source = Path(str(row["file_path"])).resolve()
                name = source.name
                if name in used_names:
                    name = f"{source.stem}-{row['id']}{source.suffix}"
                used_names.add(name)
                bundle.write(source, arcname=name)
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    return FileResponse(
        archive,
        media_type="application/zip",
        filename="tetra-pi-recordings.zip",
        background=BackgroundTask(shutil.rmtree, temp_dir, ignore_errors=True),
    )


@app.post("/api/recordings/join")
def join_recordings(payload: RecordingJoinInput, request: Request) -> FileResponse:
    _require_login(request)
    rows = _selected_recording_rows(payload.ids)
    if shutil.which("ffmpeg") is None:
        raise HTTPException(status_code=503, detail="ffmpeg tidak dijumpai pada Pi.")
    temp_dir = Path(tempfile.mkdtemp(prefix="tetra-pi-joined-"))
    concat_list = temp_dir / "inputs.txt"
    output = temp_dir / "tetra-pi-joined.mp3"
    try:
        entries = []
        for index, row in enumerate(rows):
            source = Path(str(row["file_path"])).resolve()
            link = temp_dir / f"{index:04d}.mp3"
            link.symlink_to(source)
            entries.append(f"file '{link.as_posix()}'")
        concat_list.write_text("\n".join(entries) + "\n", encoding="utf-8")
        result = subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error", "-f", "concat", "-safe", "0",
                "-i", str(concat_list), "-vn", "-codec:a", "libmp3lame", "-q:a", "2",
                "-y", str(output),
            ],
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        if result.returncode != 0 or not output.is_file():
            detail = (result.stderr or "ffmpeg gagal mencantum audio.").strip()[-1200:]
            raise HTTPException(status_code=422, detail=detail)
    except subprocess.TimeoutExpired as exc:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise HTTPException(status_code=504, detail="Cantuman audio mengambil masa terlalu lama.") from exc
    except HTTPException:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    return FileResponse(
        output,
        media_type="audio/mpeg",
        filename="tetra-pi-joined.mp3",
        background=BackgroundTask(shutil.rmtree, temp_dir, ignore_errors=True),
    )


@app.delete("/api/recordings")
def delete_recordings(payload: RecordingBatchInput, request: Request) -> dict[str, int]:
    _require_lan_admin(request)
    rows = _selected_recording_rows(payload.ids)
    deletable_rows = [row for row in rows if not bool(row["starred"])]
    paths = [Path(str(row["file_path"])).resolve() for row in deletable_rows]
    with sqlite3.connect(DB_PATH) as connection:
        connection.executemany(
            "DELETE FROM recordings WHERE id=?", [(int(row["id"]),) for row in deletable_rows]
        )
    for path in paths:
        path.unlink(missing_ok=True)
    return {
        "deleted": len(deletable_rows),
        "preserved": len(rows) - len(deletable_rows),
    }


@app.delete("/api/recordings/unstarred")
def delete_unstarred_recordings(request: Request) -> dict[str, int]:
    _require_lan_admin(request)
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            "SELECT id, file_path, size_bytes FROM recordings WHERE starred=0"
        ).fetchall()
        connection.executemany(
            "DELETE FROM recordings WHERE id=?",
            [(int(row["id"]),) for row in rows],
        )
    deleted_bytes = 0
    for row in rows:
        path = Path(str(row["file_path"])).resolve()
        try:
            path.relative_to(RECORDINGS_DIR)
        except ValueError:
            continue
        try:
            deleted_bytes += path.stat().st_size
            path.unlink(missing_ok=True)
        except OSError:
            deleted_bytes += int(row["size_bytes"] or 0)
    return {"deleted": len(rows), "bytes_deleted": deleted_bytes}


@app.put("/api/recordings/{recording_id}/metadata")
def update_recording_metadata(
    recording_id: int, payload: RecordingMetadataInput, request: Request
) -> dict[str, Any]:
    _require_lan_admin(request)
    if payload.starred is None and payload.comment is None:
        raise HTTPException(status_code=422, detail="Sertakan starred atau comment.")
    comment = payload.comment
    if comment is not None:
        comment = comment.replace("\r\n", "\n").replace("\r", "\n").strip()
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        if connection.execute(
            "SELECT 1 FROM recordings WHERE id=?", (recording_id,)
        ).fetchone() is None:
            raise HTTPException(status_code=404, detail="Rakaman tidak dijumpai.")
        if payload.starred is not None:
            connection.execute(
                "UPDATE recordings SET starred=? WHERE id=?",
                (int(payload.starred), recording_id),
            )
        if comment is not None:
            connection.execute(
                "UPDATE recordings SET comment=? WHERE id=?",
                (comment, recording_id),
            )
        row = connection.execute(
            "SELECT starred, comment FROM recordings WHERE id=?", (recording_id,)
        ).fetchone()
    return {
        "id": recording_id,
        "starred": bool(row["starred"]),
        "comment": row["comment"],
    }


@app.get("/api/recordings/{recording_id}/audio")
def play_recording(recording_id: int, request: Request) -> FileResponse:
    _require_login(request)
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT file_path, format FROM recordings WHERE id=?", (recording_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Rakaman tidak dijumpai.")
    if str(row["format"]).lower() != "mp3":
        raise HTTPException(status_code=415, detail="Hanya fail MP3 disokong untuk playback.")
    path = Path(str(row["file_path"])).resolve()
    try:
        path.relative_to(RECORDINGS_DIR)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Laluan rakaman di luar direktori dibenarkan.") from exc
    if path.suffix.lower() != ".mp3" or not path.is_file():
        raise HTTPException(status_code=404, detail="Fail MP3 tidak dijumpai.")
    return FileResponse(
        path,
        media_type="audio/mpeg",
        headers={"Content-Disposition": f'inline; filename="{path.name}"'},
    )
