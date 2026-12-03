"""朋友圈 STEP-001 协议核验。preview 预览，direct-ark 同步成图，submit/query 提交并回查火山异步任务。"""

import argparse
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
from urllib.parse import quote, urlsplit, urlunsplit
from uuid import uuid4

import httpx
from dotenv import load_dotenv
from PIL import Image

from backend.constants.life_feed_config import FEED_SEEDREAM_MODELS, FEED_SEEDREAM_SIZES, FEED_SEEDREAM_WATERMARK
from backend.services.feed_image_trace import safe_fields


HOST = "https://mediakit.cn-beijing.volces.com"
SUBMIT_PATH = "/api/v1/tools/call-maas-proxy"
ARK_ENDPOINT = "https://ark.cn-beijing.volces.com/api/v3"
REFERENCE = "https://pj4-test.oss-cn-hangzhou.aliyuncs.com/base/frontend/static/images/avatar/character-ref/base.png"

# STEP-001 的公开样例，只用于核对协议，生产提示词来自正式批次的提炼结果。
SCENES = {
    "env": (
        "杭州清晨同一家面馆，木桌上一碗冒着热气的清汤面，暖色窗光，无人物出镜。",
        ("从座位看向桌面和沿街的窗。", "近拍碗沿和升起的蒸汽。", "俯拍碗边的木筷。", "从窗侧拍碗的侧面。"),
    ),
    "person": (
        "杭州清晨的公园，参考图中的同一人穿浅棕色外套捡银杏叶，保持脸部特征和深色长卷发。",
        ("从正面近拍她看着手里的银杏叶。", "从侧面中景拍她弯腰捡叶。", "从肩后拍她举起银杏叶。", "远景拍她沿步道向前走。"),
    ),
}


def sample_request(subject, count):
    if not 0 <= count <= 4:
        raise ValueError("目标张数应为 0～4")
    if count == 0:
        return None
    scene, views = SCENES[subject]
    group = count > 1
    mode = "group" if group else "single"
    instruction = f"生成 {count} 张分别返回的独立画面，共用上述场景和光线。" if group else "生成一张图片。"
    shots = [f"第 {i} 张：{view}" for i, view in enumerate(views[:count], 1)]
    params = {
        "model": FEED_SEEDREAM_MODELS[mode],
        "prompt": "\n".join([scene, "半写实风格，自然生活随拍。", instruction, *shots]),
        "size": FEED_SEEDREAM_SIZES[mode],
        "response_format": "url",
        "watermark": FEED_SEEDREAM_WATERMARK,
    }
    if group:
        params["sequential_image_generation"] = "auto"
        params["sequential_image_generation_options"] = {"max_images": count}
    if subject == "person":
        params["image"] = REFERENCE
    return {"api": "ark.image_generation", "maas_params": params}


def _scrub_text(text, credential):
    def unsigned(match):
        url = urlsplit(match.group())
        return urlunsplit((url.scheme, url.netloc.rsplit("@", 1)[-1], url.path, "", ""))

    if credential:
        text = text.replace(credential, "[redacted]")
    return re.sub(r"https?://[^\s<>\"']+", unsigned, text)


def _scrub_values(value, credential):
    if isinstance(value, dict):
        fields = {k: _scrub_values(v, credential) for k, v in value.items()
                  if k not in ("queue_id", "b64_json", "account_id", "project_id")}
        if isinstance(fields.get("message"), str):
            fields["message"] = re.sub(r"\b\d{10,}\b", "[redacted]", fields["message"])
        return fields
    if isinstance(value, list):
        return [_scrub_values(v, credential) for v in value]
    return _scrub_text(value, credential) if isinstance(value, str) else value


def exchange(client, method, path, *, on_success=None, **kwargs):
    receipt = {"at_utc": datetime.now(timezone.utc).isoformat(), "method": method, "path": path}
    try:
        response = client.request(method, path, **kwargs)
    except httpx.RequestError as exc:
        return {**receipt, "transport_error": type(exc).__name__}
    receipt["http_status"] = response.status_code
    request_id = response.headers.get("x-request-id") or response.headers.get("x-tt-logid")
    if request_id:
        receipt["request_id"] = request_id
    try:
        body = response.json()
    except ValueError:
        return {**receipt, "invalid_response": "non_json"}
    if not isinstance(body, dict):
        return {**receipt, "invalid_response": "non_object"}
    credential = client.headers.get("Authorization", "").removeprefix("Bearer ")
    receipt["body"] = _scrub_values(safe_fields(body), credential)
    if on_success is not None and response.is_success and not body.get("error"):
        on_success(body, receipt)
    return receipt


def save_record(path, value):
    # 原子发布完整回执，同时查询时不会读到半份 JSON。
    staging = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    staging.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    staging.replace(path)


def submit(client, directory, request):
    if request is None:
        raise ValueError("零张无需提交")
    directory.mkdir(exist_ok=False)
    request = {**request, "client_token": f"feed-probe-{uuid4().hex}"}
    save_record(directory / "request.json", {
        "at_utc": datetime.now(timezone.utc).isoformat(), "method": "POST", "path": SUBMIT_PATH, "body": request,
    })
    receipt = exchange(client, "POST", SUBMIT_PATH, json=request)
    save_record(directory / "submit.json", receipt)
    return receipt


def save_image(client, url, directory, position):
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.username is not None or parts.port not in (None, 443)
            or not (parts.hostname or "").endswith((".volces.com", ".volcengine.com", ".volccdn.com", ".byteimg.com", ".ivolces.com"))):
        raise ValueError("unrecognized_image_host")
    # 图片已生成，只对原下载链接的临时错误重读一次。
    for attempt in range(2):
        try:
            with client.stream("GET", url) as response:
                response.raise_for_status()
                raw = bytearray()
                for chunk in response.iter_bytes():
                    if len(raw) + len(chunk) > 32 * 1024 * 1024:
                        raise ValueError("image_too_large")
                    raw.extend(chunk)
            break
        except httpx.TransportError:
            if attempt:
                raise
        except httpx.HTTPStatusError as exc:
            if attempt or exc.response.status_code not in (408, 429, 500, 502, 503, 504):
                raise
    with Image.open(BytesIO(raw)) as img:
        if img.format not in ("JPEG", "PNG", "WEBP"):
            raise ValueError("unexpected_image_format")
        name = f"image-{position:02d}.{img.format.lower()}"
        width, height = img.size
        img.verify()
    staging = directory / f".{name}.{uuid4().hex}.part"
    staging.write_bytes(raw)
    staging.replace(directory / name)
    return {"file": name, "width": width, "height": height, "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest()}


def download_items(media, items, directory):
    files = []
    for position, item in enumerate(items, 1):
        if item.get("error"):
            continue
        try:
            artifact = save_image(media, item["url"], directory, position)
        except httpx.HTTPStatusError as exc:
            artifact = {"download_http_status": exc.response.status_code}
        except (httpx.HTTPError, OSError, ValueError) as exc:
            artifact = {"download_error": type(exc).__name__}
        files.append({"position": position, **artifact})
    return files


def direct_ark(client, media, directory, request):
    """用现有方舟凭据验证成图。保留真实响应和图片，直连请求号仅用于定位。"""
    if request is None:
        raise ValueError("零张无需提交")
    params = request["maas_params"]
    endpoint = ARK_ENDPOINT + "/images/generations"
    directory.mkdir(exist_ok=False)
    save_record(directory / "request.json", {
        "at_utc": datetime.now(timezone.utc).isoformat(), "method": "POST", "path": endpoint, "body": params,
    })

    def capture(body, receipt):
        receipt.update(assess_images(params, {"maas_result": body}))
        save_record(directory / "submit.json", receipt)
        if not receipt.get("invalid_response"):
            receipt["files"] = download_items(media, body["data"], directory)

    receipt = exchange(client, "POST", endpoint, on_success=capture, json=params)
    save_record(directory / "submit.json", receipt)
    return receipt


def assess_images(params, result):
    actual = result.get("maas_result") if isinstance(result, dict) else None
    if not isinstance(actual, dict):
        return {"invalid_response": "missing_maas_result"}
    accepted_ids = {params["model"]}
    if params["model"] == FEED_SEEDREAM_MODELS["group"]:
        accepted_ids.add("doubao-seedream-4-0-260415")  # 方舟列出的同版本短别名
    if not isinstance(actual.get("model"), str) or actual["model"] not in accepted_ids:
        return {"invalid_response": "model_mismatch"}
    items = actual.get("data")
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        return {"invalid_response": "missing_image_items"}
    target = params.get("sequential_image_generation_options", {}).get("max_images", 1)
    good = 0
    for item in items:
        if item.get("error"):
            continue
        if not isinstance(item.get("url"), str) or not item["url"].startswith("https://"):
            return {"invalid_response": "missing_image_url"}
        good += 1
    counts = {"target": target, "returned": len(items), "successful": good}
    if len(items) > target:
        return {"sample_counts": counts, "invalid_response": "too_many_items"}
    return {"sample_counts": counts}


def query(client, directory, *, media=None):
    submission = json.loads((directory / "submit.json").read_text(encoding="utf-8"))
    body = submission.get("body", {})
    task_id = body.get("task_id")
    if not (200 <= submission.get("http_status", 0) < 300 and body.get("success") is True
            and isinstance(task_id, str) and task_id.strip()):
        raise ValueError("原提交未取得可查询的 task_id")
    record_path = directory / f"query-{uuid4().hex}.json"

    def capture(reply, receipt):
        if reply.get("success") is not True:
            return
        if reply.get("task_id") != task_id:
            receipt["invalid_response"] = "task_id_mismatch"
        elif reply.get("status") == "completed":
            request = json.loads((directory / "request.json").read_text(encoding="utf-8"))
            receipt.update(assess_images(request["body"]["maas_params"], reply.get("result")))
            if media is not None and not receipt.get("invalid_response"):
                save_record(record_path, receipt)
                receipt["files"] = download_items(media, reply["result"]["maas_result"]["data"], directory)
        elif reply.get("status") not in ("running", "failed"):
            receipt["invalid_response"] = "unknown_task_status"

    receipt = exchange(client, "GET", "/api/v1/tasks/" + quote(task_id, safe=""), on_success=capture)
    save_record(record_path, receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    for mode, description in (("preview", "本地预览"), ("submit", "通过 MediaKit 付费提交一次"),
                              ("direct-ark", "直连方舟付费提交一次并留存图片")):
        command = modes.add_parser(mode, help=description)
        command.add_argument("subject", choices=SCENES)
        command.add_argument("count", type=int, choices=range(5))
        if mode != "preview":
            command.add_argument("directory", type=Path, help="本次样本的新回执目录")
    modes.add_parser("query", help="只查询已有回执中的任务号").add_argument("directory", type=Path)
    args = parser.parse_args()
    if args.mode != "query":
        request = sample_request(args.subject, args.count)
        if args.mode == "preview" or request is None:
            print(json.dumps(request, indent=2, ensure_ascii=False))
            return

    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    direct = args.mode == "direct-ark"
    if direct and os.getenv("VOLC_ENDPOINT", ARK_ENDPOINT).rstrip("/") != ARK_ENDPOINT:
        parser.exit(2, "本项目的 VOLC_ENDPOINT 与北京方舟端点不符。\n")
    key_name = "VOLC_ACCESS_KEY" if direct else "MEDIAKIT_API_KEY"
    credential = os.getenv(key_name, "").strip()
    if not credential:
        parser.exit(2, f"本地尚未配置 {key_name}。\n")
    with httpx.Client(base_url=ARK_ENDPOINT if direct else HOST, headers={"Authorization": f"Bearer {credential}"},
                      timeout=httpx.Timeout(240 if direct else 30, connect=15), follow_redirects=False) as client:
        try:
            if direct or args.mode == "query":
                with httpx.Client(timeout=45, follow_redirects=False) as media:
                    if direct:
                        receipt = direct_ark(client, media, args.directory, request)
                    else:
                        receipt = query(client, args.directory, media=media)
            else:
                receipt = submit(client, args.directory, request)
        except FileExistsError:
            message = "该直连样本已有提交记录，请查阅目录内回执。" if direct else "该样本目录已存在，已有异步任务请使用 query 回查。"
            parser.exit(2, message + "\n")
        except (OSError, ValueError) as exc:
            parser.exit(2, f"回执读取或保存失败：{exc}\n")
    print(json.dumps(receipt, indent=2, ensure_ascii=False))
    body = receipt.get("body", {})
    counts = receipt.get("sample_counts", {})
    if (not 200 <= receipt.get("http_status", 0) < 300 or body.get("error")
            or (not direct and body.get("success") is not True)
            or receipt.get("invalid_response") or body.get("status") == "failed"
            or counts.get("successful") != counts.get("target")
            or any("file" not in f for f in receipt.get("files", []))
            or (args.mode == "submit" and not body.get("task_id"))):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
