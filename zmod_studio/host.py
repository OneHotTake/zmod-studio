"""A one-job inbox. Slicer requests never write to the printer."""

import hashlib
import secrets
from dataclasses import asdict
from threading import Lock

from flask import Flask, abort, render_template, request, session
from werkzeug.utils import secure_filename

from .drivers import open_driver, problems, validate_snapshot
from .preflight import inspect_gcode
from .sync import sync_payload


def create_app(config, key, *, backend=None):
    port = config.get("port", 8180)
    authority = f"127.0.0.1:{port}"
    preset = config["preset"]
    if not preset.strip() or not key.isascii() or len(key) < 32:
        raise ValueError("Missing printer preset or weak local key")
    layout, driver = backend or open_driver(config)
    transfer = config.get("allow_upload") is True and config.get("driver") != "demo"
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=secrets.token_hex(),
        SESSION_COOKIE_SAMESITE="Strict",
        SESSION_COOKIE_NAME=f"zstudio_{port}",
        MAX_CONTENT_LENGTH=128 * 1024**2,
        MAX_FORM_PARTS=8,
    )
    lock = Lock()
    current = None

    @app.before_request
    def authorize():
        if (
            request.host != authority
            or request.headers.get("Origin", f"http://{authority}")
            != f"http://{authority}"
        ):
            abort(403)
        if request.endpoint in ("index", "static"):
            return
        if request.path.startswith(("/api/", "/zmod/")) or request.endpoint == "login":
            supplied = request.headers.get("X-Api-Key", "")
            if not supplied.isascii() or not secrets.compare_digest(supplied, key):
                abort(401)
        elif not session.get("paired") or request.headers.get("X-Studio") != "1":
            abort(401)

    @app.after_request
    def protect(response):
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            }
        )
        return response

    @app.get("/")
    def index():
        return render_template("index.html", model=config["model"], preset=preset)

    @app.post("/login")
    def login():
        session["paired"] = True
        return {"ok": True}

    @app.get("/zmod/v1/filaments")
    def inventory():
        if layout.kind == "single":
            return {"error": "Manual spool"}, 409
        try:
            result = sync_payload(layout, driver.snapshot(), config.get("profiles", {}))
            return {**result, "machine": preset}
        except (ValueError, OSError):
            return {"error": "No usable inventory"}, 409

    @app.get("/api/version")
    def version():
        return {"api": "0.1", "server": "1.10.0", "text": "OctoPrint (Z-Mod Studio)"}

    @app.post("/api/files/local")
    def receive():
        nonlocal current
        if (
            request.form.getlist("print") != ["false"]
            or request.form.getlist("path") not in ([], [""])
            or set(request.form) - {"print", "path"}
        ):
            return {
                "error": "Select Upload only and leave the folder empty. No job started."
            }, 409
        if list(request.files) != ["file"] or len(request.files.getlist("file")) != 1:
            return {"error": "Expected one file"}, 400
        file = request.files["file"]
        if not (file.filename or "").lower().endswith(".gcode"):
            return {"error": "Send plain .gcode only"}, 415
        with lock:
            if current:
                return {
                    "error": "Review or discard the current job in Device first"
                }, 409
            data = file.read()
            try:
                report = inspect_gcode(
                    data,
                    preset=preset,
                    tools=layout.count,
                    heaters=layout.count if layout.kind == "heads" else 1,
                )
            except ValueError as exc:
                return {"error": str(exc)}, 422
            uid = secrets.token_hex(12)
            name = (
                (secure_filename(file.filename[:-6])[:44] or "plate")
                + "-"
                + uid[:12]
                + ".gcode"
            )
            current = {
                "id": uid,
                "name": name,
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "phase": "pending",
                "data": data,
                **report,
            }
            return {
                "done": True,
                "files": {"local": {"name": name, "path": name}},
                "destination": "local review only",
            }, 201

    def get_status():
        return validate_snapshot(layout, driver.snapshot())

    @app.get("/status")
    def status():
        with lock:
            job = {k: v for k, v in current.items() if k != "data"} if current else None
        result = {"layout": asdict(layout), "job": job, "upload": transfer}
        try:
            live = get_status()
            result["printer"] = asdict(live)
            result["issues"] = problems(job, layout, live) if job else []
        except (ValueError, OSError):
            result.update(
                printer=None,
                issues=[
                    "Cannot confirm Z-Mod status. Check the connection and configured inputs."
                ],
            )
        return result

    @app.post("/jobs/<uid>/<action>")
    def review(uid, action):
        nonlocal current
        with lock:
            if current is None or current["id"] != uid:
                return {"error": "Review expired. Refresh the inbox."}, 409
            if action == "discard":
                current = None
                return {"ok": True}
            if action != "upload" or not transfer or current["phase"] != "pending":
                abort(403)
            try:
                fail = problems(current, layout, get_status())
            except (ValueError, OSError):
                return {"error": "Cannot verify printer"}, 409
            if fail:
                return {"error": fail[0]}, 409
            # A timeout can follow successful delivery. Never auto-retry.
            current["phase"] = "unconfirmed"
            try:
                driver.upload(current["name"], current["data"])
            except (ValueError, OSError):
                return {
                    "error": "Upload unconfirmed. Check the printer file list before any retry."
                }, 502
            current["phase"] = "uploaded"
            current["data"] = b""
            return {"ok": True}

    return app
