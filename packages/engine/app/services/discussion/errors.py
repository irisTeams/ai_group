"""Safe, actionable diagnostics. Never expose upstream bodies, URLs or credentials."""
import asyncio
from dataclasses import dataclass

import httpx
import openai


@dataclass(frozen=True)
class Failure:
    code: str
    message: str

    def metadata(self):
        return {"error_code": self.code, "error": self.message}


def describe_error(error: Exception) -> Failure:
    code = getattr(error, "error_code", None)
    if code:
        return Failure(code, str(error))
    if isinstance(error, (asyncio.TimeoutError, httpx.TimeoutException, openai.APITimeoutError)):
        return Failure("timeout", "模型请求超时，请重试或切换模型。")
    if isinstance(error, (httpx.NetworkError, openai.APIConnectionError)):
        return Failure("connection", "无法连接模型服务，请检查网络、代理和接口地址。")
    status = getattr(error, "status_code", None)
    if status == 401:
        return Failure("authentication", "模型服务拒绝了 API 密钥，请在模型配置中更新密钥。")
    if status == 403:
        return Failure("permission", "当前密钥没有访问该模型的权限，请检查服务商授权。")
    if status == 402:
        return Failure("quota", "模型服务提示额度不足，请在服务商处检查余额或套餐。")
    if status == 429:
        return Failure("rate_limit", "模型服务限制了请求频率或额度，请稍后重试并检查服务商限额。")
    if status == 404:
        return Failure("model_not_found", "模型或接口不存在，请核对模型名称与 API 地址。")
    if status in (400, 413, 422):
        # Only inspect the error locally. Provider messages can echo entire prompts.
        detail = str(getattr(error, "body", None) or error).casefold()[:4096]
        if any(tag in detail for tag in (
            "context_length_exceeded", "context_window_exceeded", "maximum context length",
            "exceeds the context", "exceeds context", "prompt is too long", "input is too long",
            "上下文超限", "上下文长度超过", "超出上下文", "输入长度超过",
        )):
            return Failure("context_limit", "服务商提示输入过长。请在模型配置中核对上下文长度，或换用支持更长对话的模型。")
    if status == 413:
        return Failure("request_rejected", "请求内容太大，请缩小图片或减少附件。")
    if status in (400, 422):
        return Failure("request_rejected", "服务商拒绝了请求参数，请检查模型类型、上下文和接口兼容性。")
    if isinstance(status, int) and status >= 500:
        return Failure("upstream", "模型服务暂时不可用，请稍后重试。")
    return Failure("unexpected", "无法读取模型回复，请检查模型接口。")
