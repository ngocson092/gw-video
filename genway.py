"""Gọi GenWay API (https://api.genway.io). Khóa gửi bằng "Authorization: Bearer <key>".

  GET  /v1/me                     số dư credit
  GET  /v1/models                 model + paramSchema (giá trị cho phép của từng tùy chọn)
  POST /v1/models/{id}/quote      giá một lần tạo, không trừ credit; null = lần gửi đó sẽ bị từ chối
  POST /v1/uploads                tải ảnh tham chiếu lên, trả về id
  POST /v1/jobs                   tạo video (trừ credit ngay). Cùng Idempotency-Key + cùng nội dung: nhận lại việc cũ
  GET  /v1/jobs?limit&cursor      mọi việc của tài khoản, mới nhất trước
  GET  /v1/jobs/{id}              queued → running → succeeded | failed | cancelled

API key: biến môi trường GENWAY_API_KEY, hoặc dán trên giao diện → data/key.json (chỉ chủ máy đọc được).
"""

import json
import os
from pathlib import Path

import httpx

KEY_FILE = Path(os.environ.get("GENWAY_DATA") or Path(__file__).parent / "data") / "key.json"
BASE_URL = os.environ.get("GENWAY_API_URL", "https://api.genway.io").rstrip("/")
KEY_PAGE = "https://console.genway.io/api"

# Mã lỗi của GenWay → câu báo tiếng Việt ({...} lấy từ params của lỗi)
MESSAGES = {
    "no_key": "Chưa có API key GenWay",
    "invalid_api_key": f"API key GenWay không đúng hoặc đã bị đổi (lấy key ở {KEY_PAGE})",
    "api_key_not_allowed": f"API key này không được phép gọi API (xem {KEY_PAGE})",
    "api_disabled": "GenWay đang tắt API của tài khoản này",
    "insufficient_credits": "Không đủ credit: cần {required}, còn {balance}. Mua thêm ở genway.io/pricing",
    "model_not_found": "GenWay không có model này",
    "model_unavailable": "Model đang tạm ngừng, thử lại sau",
    "maintenance": "GenWay đang bảo trì, thử lại sau",
    "mode_unsupported": "Model không làm được kiểu tạo này",
    "param_unsupported": "Model không nhận tùy chọn {param}",
    "param_value_unsupported": "Model không nhận giá trị gửi cho {param}",
    "prompt_too_long": "Prompt dài quá mức model cho phép",
    "too_many_jobs": "GenWay đang giới hạn số lần gửi, chờ rồi gửi lại",
    "too_many_in_flight": "Đang có quá nhiều video chờ, chờ bớt rồi gửi lại",
    "rate_limited": "GenWay đang giới hạn số yêu cầu, chờ rồi thử lại",
    "too_many_refusals": "GenWay tạm ngừng nhận việc vì nhiều prompt bị từ chối trong 1 giờ qua",
    "blocked": "Prompt bị từ chối theo chính sách nội dung",
    "generation_failed": "GenWay tạo lỗi, có thể gửi lại",
    "prompt_conflict": "Prompt nói tỉ lệ khung hình hoặc độ dài khác với tùy chọn đã chọn",
    "reference_rejected": "Model không dùng được ảnh tham chiếu này",
    "reference_not_found": "GenWay không còn ảnh tham chiếu này: xóa ảnh rồi tải lại",
    "reference_role_unsupported": "Model không nhận ảnh tham chiếu với tùy chọn đang chọn",
    "too_many_references": "Nhiều ảnh tham chiếu quá mức model cho (tối đa {max})",
    "reference_format_unsupported": "Model không nhận định dạng ảnh này",
    "reference_too_large": "Ảnh tham chiếu quá lớn với model này",
    "reference_too_small": "Ảnh tham chiếu nhỏ quá (cạnh ngắn phải từ {minPx} px)",
    "reference_dimensions_unsupported": "Ảnh tham chiếu lớn quá (cạnh dài tối đa {maxPx} px)",
    "reference_aspect_unsupported": "Tỉ lệ khung của ảnh tham chiếu không hợp model này",
    "references_too_large": "Các ảnh tham chiếu cộng lại quá lớn",
    "too_many_uploads": "GenWay đang nhận nhiều file cùng lúc, chờ rồi tải lại",
    "file_too_large": "Ảnh quá lớn",
    "unsupported_format": "GenWay không nhận định dạng ảnh này (dùng JPG, PNG hoặc WebP)",
    "internal_error": "GenWay lỗi máy chủ, thử lại sau",
    "job_not_found": "GenWay không còn video này",
    "idempotency_in_progress": "GenWay còn đang nhận lần gửi trước, chờ vài giây rồi bấm lại",
}
# Không biết chắc việc đã được tạo (và trừ credit) chưa: bấm gửi lại phải dùng đúng mã chống trùng cũ
UNCERTAIN = {"network", "internal_error", "bad_reply", "idempotency_in_progress"}


class GenwayError(Exception):
    def __init__(self, code: str, message: str | None = None, params: dict | None = None, status: int = 502):
        super().__init__(message or explain(code, params))
        self.code, self.status = code, status


class _Missing(dict):
    def __missing__(self, key):
        return "?"


def explain(code: str | None, params: dict | None = None, message: str | None = None) -> str:
    if code in MESSAGES:
        return MESSAGES[code].format_map(_Missing(params or {}))
    return f"GenWay báo lỗi {code or 'không rõ'}" + (f": {message}" if message else "")


# ---- API key ----

def api_key() -> str | None:
    if key := os.environ.get("GENWAY_API_KEY", "").strip():
        return key
    try:
        return json.loads(KEY_FILE.read_text()).get("key") or None
    except (OSError, ValueError):
        return None


def save_key(key: str) -> dict:
    """Thử key với GenWay trước, đúng mới lưu."""
    key = key.strip()
    if not key or len(key) > 512 or not key.isascii() or any(c.isspace() for c in key):
        raise GenwayError("bad_key", "Dán đúng API key (một chuỗi liền, không có khoảng trắng)", status=400)
    account = call("GET", "/v1/me", key=key)
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = KEY_FILE.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        json.dump({"key": key}, f)
    os.replace(tmp, KEY_FILE)
    return account


# ---- gọi API ----

def call(method: str, path: str, *, key: str | None = None, timeout: float = 30, headers: dict | None = None, **kwargs) -> dict:
    key = key or api_key()
    if not key:
        raise GenwayError("no_key", status=401)
    try:
        r = httpx.request(method, BASE_URL + path, timeout=httpx.Timeout(timeout, connect=10),
                          headers={"Authorization": f"Bearer {key}", **(headers or {})}, **kwargs)
    except httpx.HTTPError as e:
        raise GenwayError("network", f"Không gọi được GenWay ({type(e).__name__})") from e
    try:
        body = r.json()
    except ValueError:
        body = None
    if r.status_code >= 400:
        error = body.get("error") if isinstance(body, dict) else None
        error = error if isinstance(error, dict) else {}
        code = error.get("code") or {401: "invalid_api_key", 429: "rate_limited"}.get(
            r.status_code, "internal_error" if r.status_code >= 500 else f"HTTP {r.status_code}")
        raise GenwayError(code, explain(code, error.get("params"), error.get("message")), status=r.status_code)
    if not isinstance(body, dict):
        raise GenwayError("bad_reply", "GenWay trả lời không đúng định dạng")
    return body


# ---- rút gọn dữ liệu cho giao diện ----

def _option(prop: dict | None) -> dict | None:
    """Tùy chọn của model: {values, default}; None = model không có tùy chọn này."""
    if not prop:
        return None
    default = prop.get("default")
    values = prop.get("enum") or ([default] if default is not None else [])
    return {"values": values, "default": default if default in values else values[0]} if values else None


def _max_references(inputs: dict) -> int:
    """Số ảnh tham chiếu tối đa một video; 0 = model không nhận."""
    if "reference" not in (inputs.get("roles") or []):
        return 0
    most = 0
    for group in inputs.get("tabs") or [inputs]:
        for slot in group.get("slots") or []:
            if slot.get("role") == "reference" and slot.get("kind", "image") == "image":
                n = slot.get("max") or 0
                most = max(most, min(n, group.get("max_references") or n))
    return most or inputs.get("max_references") or 0


def model_view(m: dict) -> dict:
    schema = m.get("paramSchema") or {}
    props = (schema.get("params") or {}).get("properties") or {}
    return {"id": m["id"], "name": m.get("name") or m["id"], "active": m.get("status", "active") == "active",
            "options": {k: o for k in ("durationS", "aspect", "resolution", "audio") if (o := _option(props.get(k)))},
            "max_references": _max_references(schema.get("inputs") or {}),
            "prompt_max_chars": (schema.get("limits") or {}).get("prompt_max_chars")}


def makes_video_from_text(m: dict) -> bool:
    modes = ((m.get("paramSchema") or {}).get("inputs") or {}).get("modes") or []
    return m.get("kind") == "video" and (not modes or "text_to_video" in modes)


def is_video_job(job: dict) -> bool:
    """Danh sách việc của GenWay có cả ảnh: chỉ giữ video."""
    kinds = {o.get("kind", "video") for o in job.get("outputs") or []}
    if kinds:
        return "video" in kinds
    request = job.get("request") or {}
    return "to_image" not in (request.get("mode") or "") and "image" not in (request.get("model") or "")


def job_view(job: dict) -> dict:
    request, meta = job.get("request") or {}, job.get("meta") or {}
    prompt = request.get("prompt") or ""
    video = next((o for o in job.get("outputs") or [] if o.get("kind", "video") == "video" and o.get("url")), None)
    error = job.get("error")
    if job["status"] == "failed":
        error = error if isinstance(error, dict) else {}
        error = explain(error.get("code"), error.get("params"), error.get("message"))
    elif job["status"] == "cancelled":
        error = "Video đã bị hủy trên GenWay"
    else:
        error = None
    return {"id": job["id"], "status": job["status"], "progress": job.get("progress") or 0, "error": error,
            "prompt": prompt.get("positive") or "" if isinstance(prompt, dict) else str(prompt),
            "model": request.get("model") or meta.get("model"), "output": request.get("output") or {},
            "created_at": meta.get("createdAt"), "finished_at": meta.get("finishedAt"),
            "credits": (job.get("usage") or {}).get("credits"), "expired": bool(job.get("expired")),
            "references": [{"id": r["uploadId"], "url": r.get("thumb") or r.get("preview")}
                           for r in request.get("references") or [] if r.get("role") == "reference" and r.get("uploadId")],
            "video": video and {"url": video["url"], "poster": video.get("posterSmUrl") or video.get("posterUrl"),
                                "width": video.get("width"), "height": video.get("height"),
                                "duration": video.get("durationS")}}
