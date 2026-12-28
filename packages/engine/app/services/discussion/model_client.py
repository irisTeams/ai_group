"""Build a client from the selected deployment without substituting a model."""
from app.models.orm import ModelConfig
from app.services.discussion.context import effective_window
from app.services.discussion.input_context import output_budget
from app.services.models.chat_compat import CompatibleChatClient
from app.services.models.connections import connection_issue, is_local_provider, model_endpoint
from app.services.models.input_policy import accepts_images


def create_model_client(model: ModelConfig):
    if model.modality != "text":
        raise ValueError("仅支持文本对话模型")

    if issue := connection_issue(model):
        raise ValueError(issue)
    model_id = model.model_name.strip()
    provider = model.provider
    endpoint = model_endpoint(provider, model.api_base)
    local = is_local_provider(provider.name)
    key = "ollama" if local else model.api_key.strip()

    family = "ollama" if local else "claude" if "anthropic" in provider.name.casefold() else "custom"
    window = effective_window(model_id, model.context_window, provider.name)
    return CompatibleChatClient(
        model=model_id,
        api_key=key,
        base_url=endpoint,
        model_info={
            "vision": accepts_images(model),
            "function_calling": not local,
            "json_output": not local,
            "family": family,
            "structured_output": False,
            "multiple_system_messages": True,
        },
        max_tokens=output_budget(window),
        timeout=120,
        max_retries=0,
    )
