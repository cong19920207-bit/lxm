"""星语图像以内容摘要定址，草稿存入项目 OSS 的私有对象。"""

import re
from hashlib import sha256
from io import BytesIO
from urllib.parse import urlsplit

import httpx
import oss2
from PIL import Image

from backend import config

DECK_PATTERN = r"[a-z0-9][a-z0-9-]{0,63}"
CARD_PATTERN = r"(?:back|major-(?:[01][0-9]|2[01]))"


def proxy_url(deck, card, digest):
    return f"/api/daily-star/assets/{deck}/{card}/{digest[:24]}"


def owns_asset(asset, deck=None, card=None):
    if not isinstance(asset, dict):
        return False
    key = re.fullmatch(
        r"daily-star/tarot/drafts/(" + DECK_PATTERN + r")/(" + CARD_PATTERN + r")/([0-9a-f]{64})\.webp",
        str(asset.get("object_key", "")),
    )
    route = re.fullmatch(
        r"/api/daily-star/assets/(" + DECK_PATTERN + r")/(" + CARD_PATTERN + r")/([0-9a-f]{24})",
        str(asset.get("url", "")),
    )
    return bool(
        key
        and route
        and key[2] == route[2]
        and (card is None or card == key[2])
        and (deck is None or deck == route[1])
        and key[3] == asset.get("sha256")
        and route[3] == asset.get("version") == key[3][:24]
        and asset.get("verified") is True
    )


def read_verified(bucket, asset):
    if not owns_asset(asset):
        raise ValueError("素材引用无效")
    obj = bucket.get_object(asset["object_key"])
    try:
        data = obj.read(2 * 1024 * 1024 + 1)
    finally:
        obj.resp.response.close()
    if len(data) != asset.get("size_bytes") or sha256(data).hexdigest() != asset["sha256"]:
        raise ValueError("图像回读失败")
    return data


def project_bucket():
    endpoint = config.get_oss_endpoint().strip()
    address = urlsplit(endpoint if "://" in endpoint else "https://" + endpoint)
    if not address.hostname or address.username or address.password or address.path.strip("/"):
        raise ValueError("无效的 OSS 配置")
    return oss2.Bucket(
        oss2.Auth(config.get_oss_access_key_id(), config.get_oss_access_key_secret()),
        "https://" + address.netloc,
        config.get_oss_bucket(),
        connect_timeout=15,
    )


def store_draft(bucket, deck, card, data):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", deck) or not re.fullmatch(
        r"back|major-(?:[01][0-9]|2[01])", card
    ):
        raise ValueError("无效的牌组或牌序")
    if not 0 < len(data) <= 2 * 1024 * 1024:
        raise ValueError("素材大小无效")
    with Image.open(BytesIO(data)) as img:
        if img.format != "WEBP" or img.width * 3 != img.height * 2 or max(img.size) > 3072:
            raise ValueError("需要 2:3 竖版 WebP")
        img.load()
        width, height = img.size
    digest = sha256(data).hexdigest()
    key = f"daily-star/tarot/drafts/{deck}/{card}/{digest}.webp"
    if not bucket.object_exists(key):
        try:
            bucket.put_object(
                key,
                data,
                headers={
                    "Content-Type": "image/webp",
                    "x-oss-forbid-overwrite": "true",
                    "x-oss-object-acl": "private",
                    "x-oss-meta-sha256": digest,
                    "Cache-Control": "private, no-store",
                },
            )
        except oss2.exceptions.ServerError as exc:
            if exc.status != 409:
                raise
    head = bucket.head_object(key)
    result = bucket.get_object(key)
    try:
        actual = sha256(result.read()).hexdigest()
    finally:
        result.resp.response.close()
    if (
        head.content_length != len(data)
        or head.content_type != "image/webp"
        or head.headers.get("x-oss-meta-sha256") != digest
        or actual != digest
    ):
        raise ValueError("OSS 图像回读校验失败")
    try:
        acl = bucket.get_object_acl(key).acl
        if acl != "private":
            raise ValueError("草稿对象权限与预期不符")
        access_check = "object_acl"
    except oss2.exceptions.AccessDenied:
        # 上传身份可回读图像但可能无 GetObjectAcl 权限，直接测试外部匿名读取。
        address = urlsplit(bucket.endpoint)
        direct = f"https://{bucket.bucket_name}.{address.hostname}/{key}"
        with httpx.Client(timeout=12, follow_redirects=False, trust_env=False) as client:
            response = client.get(direct, headers={"Range": "bytes=0-0"})
        if response.status_code != 403 or b"AccessDenied" not in response.content:
            raise ValueError("无法验证草稿拒绝匿名读取")
        access_check = "authenticated_full_get_and_anonymous_403"
    return dict(
        object_key=key,
        sha256=digest,
        size_bytes=len(data),
        width=width,
        height=height,
        mime_type="image/webp",
        acl_requested="private",
        access_check=access_check,
    )
