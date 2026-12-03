"""朋友圈方舟直连接口。张数与画面来自已经冻结的提炼结果。"""
import asyncio
from urllib.parse import urlsplit

import httpx

from backend.config import get_feed_image_reference_public_url, get_volc_api_key, get_volc_endpoint
from backend.constants.feed_image_prompts import DEFAULT_REQUEST_PROMPT
from backend.constants.life_feed_config import FEED_SEEDREAM_MODELS, FEED_SEEDREAM_SIZES, FEED_SEEDREAM_WATERMARK
from backend.services.feed_image_config import request_template
from backend.services.feed_image_generation import ProviderConfigurationError, ProviderResult
from backend.services.feed_image_plan import FramingLanguageError
from backend.services.feed_image_request_prompt import render_prompt


ARK_ENDPOINT = "https://ark.cn-beijing.volces.com/api/v3"
_MEDIA_DOMAINS = (".volces.com", ".volcengine.com", ".volccdn.com", ".byteimg.com", ".ivolces.com")


def _public_url(value, *, generated=False):
    if not isinstance(value, str):
        return False
    try:
        url = urlsplit(value)
        return (url.scheme == "https" and bool(url.hostname) and url.username is None
                and url.port in (None, 443) and (not generated or url.hostname.endswith(_MEDIA_DOMAINS))
                and (generated or not (url.query or url.fragment)))
    except ValueError:
        return False


class SeedreamImageProvider:
    def __init__(self, *, transport=None):
        self._transport = transport
        self._slots = asyncio.Semaphore(1)

    def slot(self):
        return self._slots

    def configuration(self):
        reference = get_feed_image_reference_public_url()
        return {
            "configured": bool(get_volc_api_key() and get_volc_endpoint().rstrip("/") == ARK_ENDPOINT),
            "reference_url": reference if _public_url(reference) else None,
            "reference_source": "FEED_IMAGE_REFERENCE_PUBLIC_URL",
            "transport": "ark_sync", "sizes": FEED_SEEDREAM_SIZES, "negative_state": "not_submitted",
        }

    async def prepare_for_batch(self, db, inputs, plan):
        try:
            template, version = await request_template(db, "active")
            payload = self.prepare(inputs, plan, template=template)
        except FramingLanguageError:
            raise
        except ValueError as exc:
            raise ProviderConfigurationError(str(exc)) from exc
        return {**payload, "template_version": version}

    def prepare(self, inputs, plan, *, template=DEFAULT_REQUEST_PROMPT):
        if not self.configuration()["configured"]:
            raise ProviderConfigurationError("方舟接入配置不完整")
        return self.prepare_preview(inputs, plan, template=template)

    def prepare_preview(self, inputs, plan, *, template):
        """只拼请求，无需供应商凭据。人物请求仍须有可实际提交的公开参考图。"""
        count = inputs["target"]
        if type(count) is not int or not 1 <= count <= 4 or len(plan["plans"]) != count:
            raise ValueError("提炼计划与本批目标张数不一致")
        person = inputs["branch"] in ("person_single", "person_group")
        reference = get_feed_image_reference_public_url() if person else None
        if person and not _public_url(reference):
            raise ProviderConfigurationError("人物参考图公开地址配置不完整")
        mode = "single" if count == 1 else "group"
        body = {
            "model": FEED_SEEDREAM_MODELS[mode], "prompt": render_prompt(template, count, person, plan), "size": FEED_SEEDREAM_SIZES[mode],
            "response_format": "url", "watermark": FEED_SEEDREAM_WATERMARK,
        }
        if count > 1:
            body.update(sequential_image_generation="auto", sequential_image_generation_options={"max_images": count})
        if person:
            body["image"] = reference
        return {"provider": "volcengine_ark", "endpoint": ARK_ENDPOINT + "/images/generations",
                "negative_state": "not_submitted", "target": count, "parameters": body}

    async def submit(self, payload):
        # 唯一的一次 POST。读取超时或连接中断由同批截止规则处理。
        if payload.get("provider") != "volcengine_ark" or payload.get("endpoint") != ARK_ENDPOINT + "/images/generations":
            return ProviderResult(True, error="已冻结的供应商请求与方舟直连不符")
        async with httpx.AsyncClient(transport=self._transport, timeout=httpx.Timeout(880, connect=15),
                                     follow_redirects=False) as client:
            try:
                response = await client.post(payload["endpoint"], json=payload["parameters"],
                                             headers={"Authorization": f"Bearer {get_volc_api_key()}"})
            except httpx.RequestError as exc:
                return ProviderResult(False, error=f"方舟提交结果未确认（{type(exc).__name__}）")
        receipt = {"http_status": response.status_code,
                   "request_id": response.headers.get("x-request-id") or response.headers.get("x-tt-logid")}
        try:
            body = response.json()
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return ProviderResult(False, error="方舟未返回可解析的回执", receipt=receipt)
        receipt.update({k: body[k] for k in ("model", "created", "usage") if k in body})
        error = body.get("error")
        if response.is_error or error:
            # 网关超时、服务端错误可能发生在受理之后。
            definite = response.status_code < 500 and response.status_code != 408
            message = error.get("message") or error.get("code") if isinstance(error, dict) else error
            result = ProviderResult(definite, error=str(message or f"HTTP {response.status_code}"), receipt=receipt)
        elif body.get("model") not in _response_models(payload["parameters"]["model"]):
            result = ProviderResult(True, error="方舟返回型号与请求不一致", receipt=receipt)
        elif not isinstance(body.get("data"), list):
            result = ProviderResult(False, error="方舟回执缺少图片结果列表", receipt=receipt)
        else:
            items = []
            for position, raw in enumerate(body["data"], 1):
                if not isinstance(raw, dict):
                    items.append({"error": "返回项格式无效"})
                elif position > payload["target"]:
                    items.append({"error": "返回项超过本批目标张数", "id": raw.get("id")})
                elif raw.get("error") or _public_url(raw.get("url"), generated=True):
                    items.append({k: raw[k] for k in ("id", "url", "size", "error") if k in raw})
                else:
                    items.append({"error": "返回项缺少可用的方舟图片地址"})
            result = ProviderResult(True, items, receipt=receipt)
        usage = body.get("usage")
        if usage is not None:
            if isinstance(usage, dict) and "generated_images" not in usage:
                return result
            value = usage.get("generated_images") if isinstance(usage, dict) else None
            if type(value) is int and value >= 0:
                result.usage_status = "known" if value else "zero"
                result.usage_value, result.usage_unit = value, "张"
            else:
                result.usage_status = "read_failed"
        return result


def _response_models(requested):
    if requested == FEED_SEEDREAM_MODELS["group"]:
        return (requested, "doubao-seedream-4-0-260415")
    return (requested,)
