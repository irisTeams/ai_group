"""Image limits measured on the encoded chat request."""
import io
import json
from urllib.parse import urlsplit

from autogen_core import Image
from fastapi import HTTPException
from PIL import Image as PILImage

MIB = 1024 * 1024
MB = 1_000_000


def accepts_images(model) -> bool:
    provider = getattr(model, 'provider', None)
    endpoint = getattr(model, 'api_base', '') or (provider.api_base if provider else '')
    if urlsplit(endpoint).hostname in {'open.bigmodel.cn', 'api.z.ai'} and (getattr(model, 'model_name', '') or '').lower() == 'glm-5.3':
        return False
    return bool(getattr(model, 'accepts_image', False))


class _MiniMaxImage(Image):
    def to_openai_format(self, detail="auto"):
        result = super().to_openai_format()
        result["image_url"]["detail"] = "default" if detail == "auto" else detail
        return result


def image_for_model(source, model=None) -> Image:
    provider = getattr(model, "provider", None)
    endpoint = getattr(model, "api_base", "") or (provider.api_base if provider else "")
    image_class = _MiniMaxImage if urlsplit(endpoint).hostname in {"api.minimax.cn", "api.minimax.io"} else Image
    return image_class.from_pil(source)


def image_transport_limits(model) -> dict:
    provider = getattr(model, "provider", None)
    endpoint = getattr(model, "api_base", "") or (provider.api_base if provider else "")
    host = (urlsplit(endpoint).hostname or "").lower()
    # Unverified gateways retain bounded application defaults, not a fabricated provider quota.
    limits = {"image_bytes": 5 * MB, "encoded_image_bytes": 10 * MB,
              "request_bytes": 16 * MIB, "images": 6, "verified_endpoint": False,
              "image_tokens": 8192}
    if host == "api.anthropic.com":
        limits.update(image_bytes=10 * MB, encoded_image_bytes=10 * MB,
                      request_bytes=32 * MB, images=100, image_tokens=4096, verified_endpoint=True)
    elif host == "api.deepseek.com":
        limits.update(image_bytes=32 * MIB, encoded_image_bytes=48 * MIB,
                      request_bytes=48 * MIB, images=600, image_tokens=1024, verified_endpoint=True)
    elif host in {"dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com", "dashscope-us.aliyuncs.com"}:
        # The default DashScope gateway has a smaller body bound than workspace endpoints.
        limits.update(image_bytes=10 * MB, encoded_image_bytes=20 * MB,
                      request_bytes=16 * MIB, images=250, image_tokens=4096, verified_endpoint=True)
    elif host in {"api.minimax.cn", "api.minimax.io"}:
        limits.update(image_bytes=10 * MB, encoded_image_bytes=64 * MB,
                      request_bytes=64 * MB, images=6, image_tokens=6144, verified_endpoint=True)
    elif host in {"api.moonshot.cn", "api.moonshot.ai"}:
        limits.update(request_bytes=100 * MB, images=6, verified_endpoint=True)
    elif host == "api.x.ai":
        limits.update(image_bytes=20 * MIB, encoded_image_bytes=28 * MIB,
                      images=6, verified_endpoint=True)
    elif host == "ark.cn-beijing.volces.com":
        limits.update(image_bytes=10 * MB, encoded_image_bytes=64 * MB,
                      request_bytes=64 * MB, images=6, verified_endpoint=True)
    # Limits not explicitly documented for this endpoint remain application defaults.
    return limits


def image_token_reserve(model) -> int:
    return image_transport_limits(model)["image_tokens"]


def validate_images(images: list[Image], models, *, text_bytes: int = 0) -> None:
    if not images:
        return
    for model in models:
        if not accepts_images(model):
            raise HTTPException(400, f"模型“{model.name}”未开启图片输入。请选择视觉模型，或在模型设置中开启图片输入。")
    # AutoGen serializes Image as PNG even if the stored preview is JPEG.
    encoded = [image.to_base64() for image in images]
    sizes = [(len(value) // 4 * 3 - (len(value) - len(value.rstrip("="))), len(value)) for value in encoded]
    for model in models:
        limits = image_transport_limits(model)
        if len(images) > limits["images"]:
            raise HTTPException(413, f"模型“{model.name}”当前图片通路最多允许 {limits['images']} 张（含历史图片），请减少图片或新建会话")
        if any(raw > limits["image_bytes"] or base64 > limits["encoded_image_bytes"] for raw, base64 in sizes):
            raise HTTPException(413, f"图片编码后的体积超过模型“{model.name}”当前接口限制，请缩小图片后重试")
        # Account for JSON/data URI framing and leave headroom for SDK request options.
        if sum(size[1] + 256 for size in sizes) + text_bytes + 8192 > limits["request_bytes"] * .9:
            raise HTTPException(413, f"图片与历史消息超过模型“{model.name}”当前请求体容量，请减少图片或新建会话")


def validate_attachment_images(items, models) -> None:
    images = []
    for item in items:
        if item.kind == "image":
            with PILImage.open(io.BytesIO(item.data)) as source:
                images.append(Image.from_pil(source))
    validate_images(images, models)


def validate_model_messages(model, messages, system_prompt: str = "") -> None:
    images = []
    texts = [system_prompt]
    for message in messages:
        parts = message.content if isinstance(message.content, list) else [message.content]
        for part in parts:
            if isinstance(part, Image):
                images.append(part)
            else:
                texts.append(str(part))
    validate_images(images, [model], text_bytes=len(json.dumps(texts, ensure_ascii=True).encode("utf-8")))
