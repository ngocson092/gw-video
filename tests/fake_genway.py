"""GenWay (api.genway.io) giả cho bài thử: cùng định dạng API thật (me, models + paramSchema, quote, jobs, Idempotency-Key).

- Khóa đúng: KEY. Sai / thiếu → 401 invalid_api_key.
- Giá: muse-video 1 credit (≤ 5 giây) / 2 credit; grok-video-1.5 7 credit. Thiếu credit → 400 insufficient_credits
  (không tạo, không trừ). Tác vụ failed được hoàn credit như GenWay thật.
- Tác vụ: lần hỏi đầu "running", lần hai "succeeded" (outputs[0].url là mp4 thật đúng số giây đã xin).
- File kết quả nằm ở địa chỉ khác API (localhost thay cho 127.0.0.1) như CDN: STATE["file_auth"] ghi file nào được gửi
  kèm khóa (không được có).
- Prompt có BLOCKVIDEO → failed "blocked"; FLAKYVIDEO → lần tạo đầu failed "generation_failed", lần sau xong;
  SLOWVIDEO → chạy mãi tới khi STATE["slow"] = False; LATEVIDEO → 8 giây mới xong.
- STATE["lose_reply"] = n: n lần tạo kế tiếp vẫn tạo (và trừ credit) nhưng trả 500 như mất câu trả lời: gửi lại cùng
  Idempotency-Key phải nhận lại đúng tác vụ đó, không trừ lần nữa.
- STATE["log"]: (phương thức, đường dẫn) mọi yêu cầu; STATE["creates"]: nội dung các lần tạo thành công.
- Ảnh tham chiếu: POST /v1/uploads (multipart "file") → STATE["uploads"][id]; tạo việc kiểm references như GenWay thật
  (uploadId phải có → 404 reference_not_found, vai trò model nhận, số ảnh ≤ max, Grok 1080p chặn ảnh). Muse Video kèm
  ảnh đắt hơn 1 credit (để thử giá hỏi kèm roles khớp giá thật trừ).
"""

import functools
import json
import re
import subprocess
import tempfile
import threading
import time
import uuid
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit




@functools.cache
def mp4(seconds: float) -> bytes:
    with tempfile.NamedTemporaryFile(suffix=".mp4") as f:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=12:d={seconds}",
                        "-pix_fmt", "yuv420p", "-movflags", "+faststart", f.name], check=True)
        return Path(f.name).read_bytes()


KEY = "gw_test_0123456789"
STATE: dict = {}


def _opt(values, default):
    return {"type": type(default).__name__.replace("str", "string").replace("int", "integer").replace("bool", "boolean"),
            "enum": values, "default": default}


MODELS = [
    {"id": "muse-video", "name": "Muse Video", "family": "muse", "kind": "video", "status": "active",
     "description": "Video từ chữ, có tiếng.", "creditCost": 1,
     "paramSchema": {"v": 1, "params": {"type": "object", "properties": {
         "audio": _opt([True], True), "aspect": _opt(["16:9", "9:16", "1:1", "21:9", "4:3", "3:4"], "16:9"),
         "durationS": _opt(list(range(4, 31)), 10), "resolution": _opt(["720p"], "720p")}},
         # như GenWay thật (22/12): ảnh tham chiếu ở nhóm media_reference, tối đa 20 ảnh
         "inputs": {"modes": ["text_to_video", "image_to_video", "references", "extend"],
                    "roles": ["first_frame", "reference", "reference_video", "audio", "source_video"],
                    "tabs": [{"key": "start_frame", "mode": "image_to_video", "slots": [{"max": 1, "role": "first_frame"}],
                              "max_references": 1},
                             {"key": "media_reference", "mode": "references", "max_references": 30,
                              "slots": [{"max": 20, "role": "reference"}, {"max": 5, "kind": "video", "role": "reference_video"},
                                        {"max": 5, "kind": "audio", "role": "audio"}]}],
                    "image": {"formats": ["jpeg", "png", "webp"], "max_bytes": 52428800}, "max_references": 30},
         "limits": {}}},
    {"id": "grok-video-1.5", "name": "Grok Imagine Video 1.5", "family": "grok", "kind": "video", "status": "active",
     "description": None, "creditCost": 7,
     "paramSchema": {"v": 1, "params": {"type": "object", "properties": {
         "audio": _opt([True, False], True), "aspect": _opt(["16:9", "9:16", "1:1"], "16:9"),
         "durationS": _opt([5, 6, 8, 10, 12, 15], 8), "resolution": _opt(["480p", "720p", "1080p"], "480p")}},
         "inputs": {"modes": ["text_to_video", "image_to_video", "frames", "references"],
                    "roles": ["first_frame", "last_frame", "reference"],
                    "tabs": [{"key": "frames", "mode": "frames", "max_references": 2,
                              "slots": [{"max": 1, "role": "first_frame"}, {"max": 1, "role": "last_frame"}]},
                             {"key": "image_reference", "mode": "references", "max_references": 7,
                              "slots": [{"max": 7, "role": "reference"}]}],
                    "image": {"formats": ["jpeg", "png", "webp"], "max_bytes": 10485760}, "max_references": 7},
         "limits": {}, "constraints": [{"when": {"resolution": ["1080p"]}, "block": ["reference", "last_frame"]}]}},
    {"id": "veo-3.1-lite", "name": "Veo 3.1 Lite", "family": "veo", "kind": "video", "status": "active",
     "description": None, "creditCost": 10,
     "paramSchema": {"v": 1, "params": {"type": "object", "properties": {
         "audio": _opt([True, False], True), "aspect": _opt(["16:9", "9:16"], "16:9"), "durationS": _opt([4, 6, 8], 8),
         "resolution": _opt(["720p", "1080p"], "720p")}},
         "inputs": {"modes": ["text_to_video", "image_to_video", "frames"], "roles": ["first_frame", "last_frame"],
                    "slots": [{"max": 1, "role": "first_frame"}, {"max": 1, "role": "last_frame"}], "max_references": 2},
         "limits": {"prompt_max_tokens": 1024}}},
    {"id": "kling-3.0", "name": "Kling 3.0", "family": "kling", "kind": "video", "status": "maintenance",
     "description": None, "creditCost": 250,
     "paramSchema": {"v": 1, "params": {"type": "object", "properties": {
         "aspect": _opt(["16:9", "9:16"], "16:9"), "durationS": _opt([5, 8, 10], 5)}},
         "inputs": {"modes": ["text_to_video"]}, "limits": {"prompt_max_chars": 2500}}},
    {"id": "muse-image", "name": "Muse Image", "family": "muse", "kind": "image", "status": "active",
     "description": None, "creditCost": 1, "paramSchema": {"v": 1, "params": {"type": "object", "properties": {
         "aspect": _opt(["1:1", "16:9", "9:16"], "1:1")}},   # như GenWay thật (29/12)
         "inputs": {"modes": ["text_to_image", "references"], "roles": ["reference"], "max_references": 10,
                    "slots": [{"max": 10, "role": "reference"}]}}},
]


def reset(credits: int = 1000) -> None:
    base, files = STATE.get("base", ""), STATE.get("files", "")
    STATE.clear()
    STATE.update(credits=credits, jobs={}, idem={}, log=[], creates=[], file_auth=[], polls={}, flaky=set(),
                 slow=True, lose_reply=0, base=base, files=files, uploads={}, quotes=[])


def price(model: str, output: dict, roles: list[str] | None = None) -> int | None:
    m = next((m for m in MODELS if m["id"] == model), None)
    if not m:
        return None
    props = m["paramSchema"]["params"]["properties"]
    for k, v in output.items():
        if k not in props or v not in props[k]["enum"]:
            return None
    if model == "muse-video":
        return (1 if output.get("durationS", 10) <= 5 else 2) + (1 if roles else 0)
    return m["creditCost"]


def _reference_max(model: dict, role: str) -> int:
    inputs = model["paramSchema"].get("inputs") or {}
    most = 0
    for group in inputs.get("tabs") or [inputs]:
        for slot in group.get("slots") or []:
            if slot["role"] == role:
                most = max(most, min(slot["max"], group.get("max_references") or slot["max"]))
    return most


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code: int, body: dict | bytes, content_type: str = "application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _error(self, code: int, error: str, **params):
        self._send(code, {"error": {"code": error, "params": params}})

    def _authorized(self) -> bool:
        if self.headers.get("Authorization") == f"Bearer {KEY}":
            return True
        self._error(401, "invalid_api_key")
        return False

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}")

    def _view(self, job: dict) -> dict:
        return {k: v for k, v in job.items() if not k.startswith("_")}

    def do_GET(self):
        path = self.path.split("?")[0]
        STATE["log"].append(("GET", path))
        if m := re.match(r"^/files/(\w+)\.mp4$", path):
            STATE["file_auth"].append(bool(self.headers.get("Authorization")))
            job = STATE["jobs"].get(m.group(1))
            if not job:
                return self._send(404, b"", "text/plain")
            return self._send(200, mp4(float(job["request"]["output"].get("durationS") or 5)), "video/mp4")
        if not self._authorized():
            return
        if path == "/v1/me":
            return self._send(200, {"id": "u_1", "email": "studio@example.test", "displayName": "Studio thử",
                                    "creditBalance": STATE["credits"], "creditExpiresAt": "2027-01-31T00:00:00Z",
                                    "role": "user", "locale": "vi", "tenantId": "t_1"})
        if path == "/v1/models":
            return self._send(200, {"data": MODELS})
        if path == "/v1/jobs":   # mới nhất trước, từng trang; cursor = vị trí
            query = parse_qs(urlsplit(self.path).query)
            limit, start = int(query.get("limit", ["24"])[0]), int(query.get("cursor", ["0"])[0])
            rows = list(STATE["jobs"].values())[::-1]
            more = start + limit < len(rows)
            return self._send(200, {"data": [self._view(j) for j in rows[start:start + limit]],
                                    "page": {"cursor": str(start + limit) if more else None, "hasMore": more}})
        if m := re.match(r"^/v1/jobs/(\w+)$", path):
            job = STATE["jobs"].get(m.group(1))
            if not job:
                return self._error(404, "job_not_found")
            self._advance(job)
            return self._send(200, self._view(job))
        self._error(404, "not_found")

    def _advance(self, job: dict) -> None:
        polls = STATE["polls"][job["id"]] = STATE["polls"].get(job["id"], 0) + 1
        if job["status"] not in ("queued", "running"):
            return
        prompt = job["request"]["prompt"]["positive"]
        if "SLOWVIDEO" in prompt and STATE["slow"]:
            job.update(status="running", progress=45)
            return
        if "LATEVIDEO" in prompt and time.time() - STATE.setdefault("born", {}).setdefault(job["id"], time.time()) < 8:
            job["status"] = "running"
            return
        if polls < 2:
            job["status"] = "running"
            return
        job["meta"]["finishedAt"] = "2026-12-22T00:00:00Z"
        if "BLOCKVIDEO" in prompt or ("FLAKYVIDEO" in prompt and prompt not in STATE["flaky"]):
            STATE["flaky"].add(prompt)
            job.update(status="failed", error={"code": "blocked" if "BLOCKVIDEO" in prompt else "generation_failed",
                                               "params": {}})
            STATE["credits"] += job["usage"]["credits"]  # GenWay hoàn credit tác vụ lỗi
            return
        out = job["request"]["output"]
        if job["request"]["model"] == "muse-image":
            job.update(status="succeeded", progress=100, outputs=[{
                "id": "as_" + job["id"], "kind": "image", "url": f"{STATE['files']}/files/{job['id']}.png",
                "width": 640, "height": 360}])
            return
        job.update(status="succeeded", progress=100, outputs=[{
            "id": "as_" + job["id"], "kind": "video", "url": f"{STATE['files']}/files/{job['id']}.mp4",
            "posterUrl": None, "width": 1280, "height": 720, "durationS": out.get("durationS"), "fps": 24, "bytes": 1}])

    def do_POST(self):
        path = self.path.split("?")[0]
        STATE["log"].append(("POST", path))
        if not self._authorized():
            return
        if path == "/v1/uploads":
            return self._upload()
        body = self._body()
        if m := re.match(r"^/v1/models/([\w.-]+)/quote$", path):
            if not any(x["id"] == m.group(1) for x in MODELS):
                return self._error(404, "model_not_found")
            STATE["quotes"].append({"model": m.group(1), **body})
            return self._send(200, {"credits": price(m.group(1), body.get("output") or {}, body.get("roles"))})
        if path == "/v1/jobs":
            return self._create(body)
        self._error(404, "not_found")

    def _upload(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        message = BytesParser(policy=policy.default).parsebytes(
            f"Content-Type: {self.headers.get('Content-Type')}\r\n\r\n".encode() + raw)
        part = next((p for p in message.iter_parts() if p.get_param("name", header="content-disposition") == "file"), None)
        if part is None:
            return self._error(400, "file_required")
        data = part.get_payload(decode=True) or b""
        if not data.startswith(b"\xff\xd8"):
            return self._error(400, "unsupported_format")
        upload_id = "up_" + uuid.uuid4().hex[:10]
        STATE["uploads"][upload_id] = {"bytes": len(data), "name": part.get_filename(), "kind": "image"}
        self._send(201, {"id": upload_id, "kind": "image", "url": f"{STATE['files']}/uploads/{upload_id}.jpg"})

    def _create(self, body: dict):
        key = self.headers.get("Idempotency-Key")
        raw = json.dumps(body, sort_keys=True)
        if key and key in STATE["idem"]:
            first_body, job_id = STATE["idem"][key]
            if first_body != raw:
                return self._error(409, "idempotency_mismatch")
            return self._send(201, self._view(STATE["jobs"][job_id]))   # cùng khóa + cùng nội dung: không trừ lần nữa
        model = next((m for m in MODELS if m["id"] == body.get("model")), None)
        if not model:
            return self._error(400, "model_not_found")
        if model["status"] != "active":
            return self._error(503, "model_unavailable")
        props = model["paramSchema"]["params"]["properties"]
        output = body.get("output") or {}
        for k, v in output.items():
            if k not in props:
                return self._error(400, "param_unsupported", param=k)
            if v not in props[k]["enum"]:
                return self._error(400, "param_value_unsupported", param=k)
        refs = body.get("references") or []
        roles = model["paramSchema"].get("inputs", {}).get("roles") or []
        for r in refs:
            if not r.get("uploadId") and not r.get("assetId"):
                return self._error(400, "reference_source_required", role=r.get("role"))
            if r.get("uploadId") not in STATE["uploads"]:
                return self._error(404, "reference_not_found", role=r.get("role"))
            if r.get("role") not in roles:
                return self._error(400, "reference_role_unsupported", role=r.get("role"))
        if refs:
            if len(refs) > _reference_max(model, "reference"):
                return self._error(400, "too_many_references", max=_reference_max(model, "reference"))
            for rule in model["paramSchema"].get("constraints") or []:
                if "reference" in rule.get("block", []) and all(output.get(k) in v for k, v in rule["when"].items()):
                    return self._error(400, "reference_role_unsupported", role="reference")
        cost = price(model["id"], output, [r["role"] for r in refs])
        if cost > STATE["credits"]:
            return self._error(400, "insufficient_credits", required=cost, balance=STATE["credits"])
        STATE["credits"] -= cost
        job_id = uuid.uuid4().hex[:12]
        full = {k: (props[k]["default"] if k not in output else output[k]) for k in props}
        job = {"id": job_id, "status": "queued", "progress": 0, "outputs": [], "usage": {"credits": cost},
               "request": {"model": model["id"], "prompt": body["prompt"], "output": full,
                           "mode": "references" if refs else "text_to_video", "references": refs},
               "meta": {"model": model["id"], "createdAt": "2026-12-22T00:00:00Z"}, "error": None}
        STATE["jobs"][job_id] = job
        STATE["creates"].append(body)
        if key:
            STATE["idem"][key] = (raw, job_id)
        if STATE["lose_reply"] > 0:
            STATE["lose_reply"] -= 1
            return self._error(500, "internal_error")
        self._send(201, self._view(job))


def start(port: int = 0) -> dict:
    """Chạy GenWay giả; trả về STATE (base = địa chỉ API, files = địa chỉ "CDN" của file kết quả)."""
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    reset()
    STATE["base"] = f"http://127.0.0.1:{server.server_address[1]}"
    STATE["files"] = f"http://localhost:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return STATE
