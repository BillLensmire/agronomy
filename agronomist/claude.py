"""Every Claude call goes through call(): the farm's own (decrypted) key, prompt caching, refusal fallback,
error messages a gardener can act on, and one AIUsage row per call."""
import base64
import io
import logging
from decimal import Decimal

import anthropic
import pydantic
from django.conf import settings

from .models import AIUsage

log = logging.getLogger("agronomist.claude")

# $ per million tokens: input, output, cache read, cache write (5-minute cache = 1.25 × input)
PRICES = {
    "claude-opus-5-5": (4, 20, 0.20, 5),
    "claude-opus-5": (5, 25, 0.50, 6.25),
    "claude-opus-4-8": (5, 25, 0.50, 6.25),
    "claude-sonnet-5-5": (2, 10, 0.10, 2.5),
    "claude-sonnet-5": (2, 10, 0.20, 2.5),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-fable-5-2": (8, 40, 0.20, 10),
}
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_IMAGE_PX = 1568  # longer side; larger images cost more tokens without helping


class ClaudeError(RuntimeError):
    """A problem the user can understand (and usually fix)."""


class NoKeyError(ClaudeError):
    pass


def _client(farm):
    key = farm.get_anthropic_key()
    if not key:
        raise NoKeyError("This farm has no Anthropic API key yet. The farm owner adds one in Farm settings.")
    return anthropic.Anthropic(api_key=key, timeout=600, max_retries=2)


def cost(model: str, usage) -> Decimal:
    p_in, p_out, p_read, p_write = PRICES.get(model, PRICES["claude-opus-5-5"])
    total = (usage.get("input", 0) * p_in + usage.get("output", 0) * p_out
             + usage.get("cache_read", 0) * p_read + usage.get("cache_write", 0) * p_write)
    return (Decimal(str(total)) / Decimal(1_000_000)).quantize(Decimal("0.0001"))


def _usage_dict(u) -> dict:
    return {"input": getattr(u, "input_tokens", 0) or 0, "output": getattr(u, "output_tokens", 0) or 0,
            "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
            "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0}


def _log_usage(farm, user, feature, model, usage=None, ok=True, error="", request_id=""):
    usage = usage or {}
    return AIUsage.objects.create(
        farm=farm, user=user, feature=feature, model=model or settings.CLAUDE_MODEL,
        input_tokens=usage.get("input", 0), output_tokens=usage.get("output", 0),
        cache_read_tokens=usage.get("cache_read", 0), cache_write_tokens=usage.get("cache_write", 0),
        cost_usd=cost(model, usage) if usage else Decimal("0"), ok=ok, error=error[:500],
        request_id=request_id or "")


def _send(client, farm, user, feature, model, kwargs, output=None):
    """One API request, with errors turned into messages a gardener can act on (and logged)."""
    try:
        if output is not None:
            return client.beta.messages.parse(output_format=output, **kwargs)
        return client.beta.messages.create(**kwargs)
    except pydantic.ValidationError as exc:
        # Structured output that doesn't parse is almost always an answer cut off at max_tokens.
        _log_usage(farm, user, feature, model, ok=False, error="unparseable output (likely max_tokens)")
        raise ClaudeError("The answer was cut off because it was too long. Try asking for less at once.") from exc
    except anthropic.AuthenticationError as exc:
        _log_usage(farm, user, feature, model, ok=False, error="authentication")
        raise ClaudeError("The farm's Anthropic API key was rejected. The owner can replace it in Farm settings.") from exc
    except anthropic.PermissionDeniedError as exc:
        _log_usage(farm, user, feature, model, ok=False, error="permission")
        raise ClaudeError("The farm's Anthropic key isn't allowed to use this model.") from exc
    except anthropic.RateLimitError as exc:
        _log_usage(farm, user, feature, model, ok=False, error="rate limit")
        raise ClaudeError("The Anthropic API is rate limiting this key. Wait a minute and try again.") from exc
    except anthropic.BadRequestError as exc:
        _log_usage(farm, user, feature, model, ok=False, error=str(exc.message))
        msg = str(exc.message)
        if "credit" in msg.lower() or "billing" in msg.lower():
            raise ClaudeError("The farm's Anthropic account is out of credit. Add credit in the Claude Console.") from exc
        raise ClaudeError(f"The request was rejected: {msg}") from exc
    except anthropic.APIConnectionError as exc:
        _log_usage(farm, user, feature, model, ok=False, error="connection")
        raise ClaudeError("Could not reach the Anthropic API (network problem). Try again shortly.") from exc
    except anthropic.APIStatusError as exc:
        _log_usage(farm, user, feature, model, ok=False, error=f"{exc.status_code} {exc.message}")
        raise ClaudeError(f"Anthropic API error {exc.status_code}. Try again shortly.") from exc


def _check(resp, farm, user, feature, model):
    """Log usage and raise for refusals and cut-off answers."""
    usage = _usage_dict(resp.usage)
    served_by = getattr(resp, "model", None) or model
    rid = getattr(resp, "_request_id", "") or ""
    if resp.stop_reason == "refusal":
        _log_usage(farm, user, feature, served_by, usage, ok=False, error="refusal", request_id=rid)
        raise ClaudeError("Claude declined this request. Try rewording it.")
    if resp.stop_reason == "max_tokens":
        _log_usage(farm, user, feature, served_by, usage, ok=False, error="max_tokens", request_id=rid)
        raise ClaudeError("The answer was cut off because it was too long. Try asking for less at once.")
    _log_usage(farm, user, feature, served_by, usage, request_id=rid)
    log.info("Claude %s farm=%s usage=%s", feature, farm.pk, usage)


def _base_kwargs(model, system, messages, effort, max_tokens):
    return dict(model=model, max_tokens=max_tokens, messages=messages,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                output_config={"effort": effort}, betas=[FALLBACK_BETA], fallbacks="default")


def _text(resp) -> str:
    return "\n\n".join(b.text for b in resp.content if b.type == "text").strip()


def call(farm, user, feature, *, system: str, messages: list, output=None, effort="high",
         max_tokens=16000):
    """One request. `output` is a pydantic model for structured output (returns the parsed object),
    otherwise the reply text is returned. The system prompt is cached; it never changes between calls."""
    client = _client(farm)
    model = settings.CLAUDE_MODEL
    resp = _send(client, farm, user, feature, model, _base_kwargs(model, system, messages, effort, max_tokens), output)
    _check(resp, farm, user, feature, model)
    if output is not None:
        if resp.parsed_output is None:
            raise ClaudeError("Claude returned an unexpected response format. Try again.")
        return resp.parsed_output
    return _text(resp)


MAX_TOOL_TURNS = 6


def call_tools(farm, user, feature, *, system: str, messages: list, tools: list, run_tool, effort="medium",
               max_tokens=16000, max_turns=MAX_TOOL_TURNS) -> str:
    """Let Claude use tools. `run_tool(name, input) -> str` runs one tool call (it must never raise; return an
    error string instead). Returns the final text. Every request is logged to AIUsage."""
    client = _client(farm)
    model = settings.CLAUDE_MODEL
    messages = list(messages)
    for turn in range(max_turns + 1):
        kwargs = _base_kwargs(model, system, messages, effort, max_tokens)
        if turn < max_turns:  # on the last turn tools are withheld so Claude must answer with what it has
            kwargs["tools"] = tools
        resp = _send(client, farm, user, feature, model, kwargs)
        _check(resp, farm, user, feature, model)
        uses = [b for b in resp.content if b.type == "tool_use"]
        if not uses or turn == max_turns:
            return _text(resp)
        messages.append({"role": "assistant", "content": [b.model_dump(exclude_none=True) for b in resp.content]})
        messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": u.id, "content": run_tool(u.name, u.input or {})} for u in uses]})
    return ""


# ----------------------------------------------------------------------------- content blocks
def image_block(stored_file) -> dict:
    """A JPEG of the photo, shrunk to at most MAX_IMAGE_PX on its longer side."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    from core.files import file_path
    try:
        with Image.open(file_path(stored_file)) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((MAX_IMAGE_PX, MAX_IMAGE_PX))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=85)
    except (UnidentifiedImageError, OSError) as exc:
        raise ClaudeError(f"Couldn't open the photo {stored_file.original_name}. Use a JPEG or PNG "
                          "(on an iPhone: Settings → Camera → Formats → Most Compatible).") from exc
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.standard_b64encode(buf.getvalue()).decode()}}


def pdf_block(stored_file) -> dict:
    from core.files import file_path
    data = file_path(stored_file).read_bytes()
    if len(data) > 30 * 1024 * 1024:
        raise ClaudeError("The report PDF is over 30 MB, too large to send. Upload a smaller scan.")
    return {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                           "data": base64.standard_b64encode(data).decode()}}


def file_block(stored_file) -> dict:
    if stored_file.is_pdf:
        return pdf_block(stored_file)
    if stored_file.is_image:
        return image_block(stored_file)
    raise ClaudeError(f"{stored_file.original_name} is not a PDF or an image, so Claude can't read it.")
