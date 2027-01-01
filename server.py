"""Server nhỏ đứng giữa trang web và GenWay: giữ API key, chuyển yêu cầu. Chạy: ./run.sh → http://localhost:8770"""

import os
import re
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode, urlsplit

import httpx
import uvicorn
from fastapi import FastAPI, File, Query, Request, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

import genway
from genway import GenwayError

MAX_IMAGE = 50 * 1024 * 1024
LOCAL = {"localhost", "127.0.0.1", "testserver"}

app = FastAPI(title="GenWay Video", docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def only_this_page(request: Request, call_next):
    """App chạy trên máy bạn và tiêu credit: trang web khác mở trong trình duyệt không được gọi vào."""
    origin = request.headers.get("origin")
    if request.url.hostname not in LOCAL or (origin and urlsplit(origin).netloc != request.headers.get("host")):
        return JSONResponse({"code": "forbidden", "message": "Chỉ dùng được từ trang của app"}, 403)
    response = await call_next(request)
    response.headers.setdefault("Cache-Control", "no-cache")
    return response


@app.exception_handler(GenwayError)
def genway_error(_: Request, e: GenwayError):
    return JSONResponse({"code": e.code, "message": str(e), "uncertain": e.code in genway.UNCERTAIN}, e.status)


def _account(me: dict) -> dict:
    return {"name": me.get("displayName") or me.get("email"), "credits": me.get("creditBalance"),
            "expires_at": me.get("creditExpiresAt")}


class KeyBody(BaseModel):
    key: str


class VideoBody(BaseModel):
    model: str = Field(pattern=r"^[\w.-]+$")
    output: dict[str, str | int | float | bool] = {}


class QuoteBody(VideoBody):
    references: int = Field(0, ge=0, le=50)


class JobBody(VideoBody):
    prompt: str = Field(min_length=1)
    references: list[str] = Field([], max_length=50)
    request_id: str = Field(pattern=r"^[\w-]{8,100}$")   # mã chống gửi trùng do trang web tạo


@app.get("/api/account")
def account():
    return _account(genway.call("GET", "/v1/me"))


@app.put("/api/key")
def set_key(body: KeyBody):
    return _account(genway.save_key(body.key))


@app.get("/api/models")
def models():
    return [genway.model_view(m) for m in genway.call("GET", "/v1/models").get("data") or []
            if genway.makes_video_from_text(m)]


@app.post("/api/quote")
def quote(body: QuoteBody):
    payload = {"output": body.output, **({"roles": ["reference"] * body.references} if body.references else {})}
    return {"credits": genway.call("POST", f"/v1/models/{body.model}/quote", json=payload).get("credits")}


@app.post("/api/uploads")
def upload(file: Annotated[UploadFile, File()]):
    data = file.file.read(MAX_IMAGE + 1)
    if len(data) > MAX_IMAGE:
        raise GenwayError("file_too_large", "Ảnh quá lớn (tối đa 50 MB)", status=413)
    if data.startswith(b"\xff\xd8"):
        kind = "jpeg"
    elif data.startswith(b"\x89PNG"):
        kind = "png"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        kind = "webp"
    else:
        raise GenwayError("unsupported_format", status=400)
    reply = genway.call("POST", "/v1/uploads", files={"file": (f"reference.{kind}", data, f"image/{kind}")}, timeout=120)
    if not reply.get("id"):
        raise GenwayError("bad_reply", "GenWay nhận ảnh nhưng không trả mã tải lên")
    return {"id": reply["id"], "url": reply.get("url")}


@app.get("/api/jobs")
def jobs(cursor: str | None = None, limit: Annotated[int, Query(ge=1, le=50)] = 24):
    query = urlencode({"limit": limit, **({"cursor": cursor} if cursor else {})})
    reply = genway.call("GET", f"/v1/jobs?{query}")
    page = reply.get("page") or {}
    return {"jobs": [genway.job_view(j) for j in reply.get("data") or [] if genway.is_video_job(j)],
            "cursor": page.get("cursor") if page.get("hasMore") else None}


@app.post("/api/jobs", status_code=201)
def create(body: JobBody):
    payload = {"model": body.model, "prompt": {"positive": body.prompt}, "output": body.output}
    if body.references:
        payload["references"] = [{"role": "reference", "uploadId": i} for i in body.references]
    return genway.job_view(genway.call("POST", "/v1/jobs", json=payload, timeout=60,
                                       headers={"Idempotency-Key": body.request_id}))


def _job(job_id: str) -> dict:
    if not re.fullmatch(r"[\w-]+", job_id):
        raise GenwayError("job_not_found", status=404)
    return genway.job_view(genway.call("GET", f"/v1/jobs/{job_id}"))


@app.get("/api/jobs/{job_id}")
def job(job_id: str):
    return _job(job_id)


@app.get("/api/jobs/{job_id}/download")
def download(job_id: str):
    """Chuyển file mp4 về trình duyệt dưới dạng tải xuống. File nằm ở CDN: không gửi kèm API key."""
    video = _job(job_id)["video"]
    if not video:
        raise GenwayError("job_not_found", "Video này không có file để tải", status=404)
    client = httpx.Client(timeout=httpx.Timeout(300, connect=15), follow_redirects=True)
    try:
        r = client.send(client.build_request("GET", video["url"]), stream=True)
    except httpx.HTTPError as e:
        client.close()
        raise GenwayError("network", f"Không tải được file từ GenWay ({type(e).__name__})") from e

    def close():
        r.close()
        client.close()

    if r.status_code != 200:
        close()
        raise GenwayError("download", f"Không tải được file từ GenWay (lỗi {r.status_code})")
    headers = {"Content-Disposition": f'attachment; filename="genway-{job_id[:8]}.mp4"'}
    if size := r.headers.get("content-length"):
        headers["Content-Length"] = size
    return StreamingResponse(r.iter_raw(), media_type="video/mp4", headers=headers, background=BackgroundTask(close))


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True))

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", 8770)))
