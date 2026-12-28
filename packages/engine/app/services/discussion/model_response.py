"""Keep provider-terminated output distinct from a completed answer."""

MODEL_RESPONSE_PROTOCOL_VERSION = 2

INCOMPLETE_REASONS = {
    "length": "本次输出达到长度上限，回答未完成；已保留返回的内容。",
    "content_filter": "服务商因内容审核中止输出，回答未完成；已保留返回的内容。",
}


class IncompleteModelResponse(ValueError):
    def __init__(self, result):
        self.finish_reason = result.finish_reason
        self.error_code = "output_limit" if self.finish_reason == "length" else "content_filter"
        # The canonical body excludes SDK reasoning chunks. Never persist thought.
        self.content = result.content if isinstance(result.content, str) else ""
        super().__init__(INCOMPLETE_REASONS[self.finish_reason])


def require_complete(result):
    if getattr(result, "finish_reason", None) in INCOMPLETE_REASONS:
        raise IncompleteModelResponse(result)
    if getattr(result, "finish_reason", None) == "unknown":
        raise IncompleteStream()
    if not isinstance(result.content, str) or not result.content.strip():
        raise EmptyModelResponse(bool(getattr(result, "thought", None)))


class EmptyModelResponse(ValueError):
    def __init__(self, reasoning_only=False):
        self.error_code = "reasoning_only" if reasoning_only else "empty_response"
        super().__init__("模型只返回了思考内容，没有回答正文；请提高单次输出上限或降低模型思考强度。"
                         if reasoning_only else "模型返回了空正文或不支持的响应格式，请检查接口兼容性后重试。")


class IncompleteStream(ValueError):
    error_code = "stream_interrupted"

    def __init__(self):
        super().__init__("模型响应流提前结束，未收到完成标记；已保留收到的正文。")
