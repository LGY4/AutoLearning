from __future__ import annotations

import base64
import contextlib
import contextvars
import copy
import hashlib
import hmac
import json
import ssl
import threading
import time
from collections import deque
from collections.abc import Iterable
from datetime import datetime, timezone
from email.utils import format_datetime
from typing import Dict, List, Optional, Union
from urllib.parse import urlencode, urlparse

import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import get_settings
from app.core.errors import ErrorCode, ServiceError

# ── Shared HTTP client pool ───────────────────────────────────────────────
_clients_by_timeout: Dict[float, httpx.Client] = {}
_http_client_lock = threading.Lock()


def _get_http_client(timeout: float = 120.0) -> httpx.Client:
    """Get or create a shared httpx.Client with connection pooling, keyed by timeout."""
    with _http_client_lock:
        client = _clients_by_timeout.get(timeout)
        if client is None or client.is_closed:
            client = httpx.Client(timeout=timeout, limits=httpx.Limits(
                max_connections=20,
                max_keepalive_connections=10,
            ))
            _clients_by_timeout[timeout] = client
        return client


PROVIDER_PRESETS: Dict[str, Dict[str, str]] = {
    "deepseek": {
        "label": "默认模型 (DeepSeek V4 Pro)",
        "api_base": "https://api.deepseek.com/v1",
        "model": "deepseek-v4-pro",
    },
    "spark": {
        "label": "Spark X2",
        "api_base": "",
        "model": "spark-x",
    },
    "ollama": {
        "label": "Ollama (本地)",
        "api_base": "http://localhost:11434/v1",
        "model": "qwen2.5:7b",
    },
}


def get_model_status() -> Dict[str, Union[str, bool, int]]:
    settings = get_settings()
    provider = settings.model_provider

    if provider == "spark":
        spark_ready = bool(settings.spark_app_id and settings.spark_api_key and settings.spark_api_secret)
        try:
            import websocket  # noqa: F401
            websocket_ready = True
        except ModuleNotFoundError:
            websocket_ready = False
        return {
            "provider": "spark",
            "spark_ready": spark_ready,
            "spark_model": settings.spark_model,
            "websocket_ready": websocket_ready,
            "mode": "spark" if spark_ready and websocket_ready else "unavailable",
            "json_retries": settings.spark_json_retries,
            "presets": PROVIDER_PRESETS,
        }

    if provider == "openai_compatible":
        return {
            "provider": "openai_compatible",
            "api_base": settings.llm_api_base,
            "model": settings.llm_model,
            "api_key_configured": bool(settings.llm_api_key),
            "mode": "openai_compatible",
            "presets": PROVIDER_PRESETS,
        }

    return {
        "provider": provider,
        "mode": "mock" if provider == "mock" else "unavailable",
        "presets": PROVIDER_PRESETS,
    }


# ── LLM response cache + call metrics ────────────────────────────────────────
_llm_cache: Dict[str, tuple[float, object]] = {}  # key -> (expires_at, value)
_llm_cache_lock = threading.Lock()
_llm_metrics: Dict[str, float] = {
    "requests": 0.0,
    "errors": 0.0,
    "cache_hits": 0.0,
    "cache_misses": 0.0,
    "total_latency_ms": 0.0,
    "last_latency_ms": 0.0,
}
_llm_metrics_lock = threading.Lock()


def _llm_cache_settings() -> tuple[float, int]:
    settings = get_settings()
    ttl = float(getattr(settings, "llm_cache_ttl_seconds", 0) or 0)
    max_entries = int(getattr(settings, "llm_cache_max_entries", 0) or 0)
    return ttl, max_entries


def _llm_cache_key(kind: str, cfg: dict, parts: List[str]) -> str:
    raw = json.dumps(
        [kind, cfg.get("provider"), cfg.get("model"), cfg.get("temperature"), cfg.get("max_tokens"), *parts],
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _llm_cache_get(key: str):
    ttl, max_entries = _llm_cache_settings()
    if ttl <= 0 or max_entries <= 0:
        return None
    now = time.time()
    with _llm_cache_lock:
        item = _llm_cache.get(key)
        if not item:
            return None
        expires_at, value = item
        if expires_at < now:
            _llm_cache.pop(key, None)
            return None
        return value


def _llm_cache_set(key: str, value) -> None:
    ttl, max_entries = _llm_cache_settings()
    if ttl <= 0 or max_entries <= 0:
        return
    with _llm_cache_lock:
        if key not in _llm_cache and len(_llm_cache) >= max_entries:
            oldest = next(iter(_llm_cache))
            _llm_cache.pop(oldest, None)
        _llm_cache[key] = (time.time() + ttl, value)


def clear_llm_cache() -> None:
    with _llm_cache_lock:
        _llm_cache.clear()


_llm_traces: deque = deque(maxlen=50)  # recent LLM calls (lightweight Langfuse-style trace)


def _record_trace(kind: str, cfg: dict, latency_ms: float, cache: str, prompt_preview: str, error: Optional[str] = None) -> None:
    item = {
        "ts": round(time.time(), 3),
        "kind": kind,
        "provider": cfg.get("provider"),
        "model": cfg.get("model"),
        "latency_ms": round(latency_ms, 1),
        "cache": cache,
        "prompt_preview": (prompt_preview or "")[:80],
    }
    if error:
        item["error"] = error[:120]
    with _llm_metrics_lock:
        _llm_traces.append(item)


def _call_cached(kind: str, cfg: dict, parts: List[str], fn, clone: bool = False):
    key = _llm_cache_key(kind, cfg, parts)
    cached = _llm_cache_get(key)
    if cached is not None:
        _record_metric("cache_hits")
        _record_trace(kind, cfg, 0.0, "hit", parts[-1] if parts else "")
        return copy.deepcopy(cached) if clone else cached
    _record_metric("cache_misses")
    t0 = time.perf_counter()
    try:
        result = fn()
    except Exception as exc:
        ms = (time.perf_counter() - t0) * 1000
        _record_metric("errors")
        _record_metric("requests")
        _record_metric("total_latency_ms", ms)
        with _llm_metrics_lock:
            _llm_metrics["last_latency_ms"] = ms
        _record_trace(kind, cfg, ms, "miss", parts[-1] if parts else "", error=str(exc))
        raise
    ms = (time.perf_counter() - t0) * 1000
    _record_metric("requests")
    _record_metric("total_latency_ms", ms)
    with _llm_metrics_lock:
        _llm_metrics["last_latency_ms"] = ms
    _record_trace(kind, cfg, ms, "miss", parts[-1] if parts else "")
    _llm_cache_set(key, copy.deepcopy(result) if clone else result)
    return result


def _record_metric(name: str, delta: float = 1.0) -> None:
    with _llm_metrics_lock:
        _llm_metrics[name] = _llm_metrics.get(name, 0.0) + delta


def get_llm_metrics() -> dict:
    with _llm_metrics_lock:
        metrics = dict(_llm_metrics)
        recent = list(_llm_traces)[-20:][::-1]
    ttl, max_entries = _llm_cache_settings()
    return {
        "metrics": metrics,
        "recent_calls": recent,
        "cache_entries": len(_llm_cache),
        "cache_ttl_seconds": ttl,
        "cache_max_entries": max_entries,
    }


# ── Circuit breaker (per-provider isolation) ────────────────────────────────

_CB_FAILURE_THRESHOLD = 5
_CB_RECOVERY_SECONDS = 30
_CB_HALF_OPEN_MAX = 2  # max requests allowed in half-open state

_cb_state: Dict[str, dict] = {}  # provider -> {"failures": int, "open_until": float, "half_open_count": int}
_cb_lock = threading.Lock()


def _cb_provider_key() -> str:
    """Get current provider key for circuit breaker isolation."""
    try:
        override = _model_override_ctx.get()
        if override and override.provider:
            return override.provider
    except Exception:
        pass
    return get_settings().model_provider


def _cb_record_success() -> None:
    key = _cb_provider_key()
    with _cb_lock:
        _cb_state.pop(key, None)


def _cb_record_failure() -> None:
    key = _cb_provider_key()
    with _cb_lock:
        state = _cb_state.setdefault(key, {"failures": 0, "open_until": 0.0, "half_open_count": 0})
        state["failures"] += 1
        if state["failures"] >= _CB_FAILURE_THRESHOLD:
            state["open_until"] = time.monotonic() + _CB_RECOVERY_SECONDS
            state["half_open_count"] = 0


def _cb_is_open() -> bool:
    key = _cb_provider_key()
    with _cb_lock:
        state = _cb_state.get(key)
        if not state:
            return False
        if state["open_until"] == 0:
            return False
        now = time.monotonic()
        if now >= state["open_until"]:
            # Half-open: allow limited requests through to test recovery
            if state.get("half_open_count", 0) < _CB_HALF_OPEN_MAX:
                state["half_open_count"] = state.get("half_open_count", 0) + 1
                return False  # allow this request
            # Still in half-open but hit limit — block until next window
            return True
        return True


# ── Retry helper for transient HTTP errors ────────────────────────────────

_TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504}
_MAX_HTTP_RETRIES = 3
_BASE_DELAY = 1.0  # seconds


def _retry_request(client: httpx.Client, method: str, url: str, **kwargs) -> httpx.Response:
    """Retry transient HTTP errors with exponential backoff."""
    last_exc: Optional[Exception] = None
    for attempt in range(_MAX_HTTP_RETRIES + 1):
        try:
            response = client.request(method, url, **kwargs)
            if response.status_code not in _TRANSIENT_STATUS_CODES:
                return response
            if attempt < _MAX_HTTP_RETRIES:
                retry_after = response.headers.get("retry-after")
                delay = float(retry_after) if retry_after else _BASE_DELAY * (2 ** attempt)
                time.sleep(delay)
                continue
            raise ServiceError(
                ErrorCode.LLM_GENERATION_FAILED,
                f"LLM 服务暂时不可用 (HTTP {response.status_code})，已重试 {_MAX_HTTP_RETRIES} 次"
            )
        except httpx.ConnectTimeout:
            raise ServiceError(ErrorCode.LLM_AUTH_FAILED, f"LLM 连接失败，请检查 API 地址和网络: {url}")
        except httpx.TimeoutException:
            last_exc = ServiceError(ErrorCode.LLM_TIMEOUT, f"LLM 请求超时（{client.timeout}s）")
            if attempt < _MAX_HTTP_RETRIES:
                time.sleep(_BASE_DELAY * (2 ** attempt))
                continue
            raise last_exc
    raise last_exc or ServiceError(ErrorCode.LLM_GENERATION_FAILED, "LLM 请求失败")


# ── OpenAI-compatible API ──────────────────────────────────────────────────


_ALLOWED_PROVIDERS = set(PROVIDER_PRESETS.keys()) | {"openai_compatible"}


class ModelOverride(BaseModel):
    provider: Optional[str] = None
    api_base: Optional[str] = None
    api_key: Optional[str] = None
    model_name: Optional[str] = None
    temperature: Optional[float] = None

    def model_post_init(self, __context: object) -> None:
        if self.provider and self.provider not in _ALLOWED_PROVIDERS:
            raise ValueError(f"Invalid provider: {self.provider}. Allowed: {list(_ALLOWED_PROVIDERS)}")


# Context variable for per-request model overrides
_model_override_ctx: contextvars.ContextVar[Optional[ModelOverride]] = contextvars.ContextVar(
    "_model_override_ctx", default=None
)


@contextlib.contextmanager
def model_override_context(override: Optional[ModelOverride]):
    """Set a per-request model override for all LLM calls in this context."""
    token = _model_override_ctx.set(override)
    try:
        yield
    finally:
        _model_override_ctx.reset(token)


def _resolve_overrides(override: Optional[ModelOverride]) -> dict:
    settings = get_settings()

    # Check context variable if no explicit override
    if override is None:
        override = _model_override_ctx.get()

    # Start from provider preset if specified
    preset: Dict[str, str] = {}
    if override and override.provider and override.provider in PROVIDER_PRESETS:
        preset = PROVIDER_PRESETS[override.provider]

    api_base = (
        override.api_base if override and override.api_base
        else preset.get("api_base") or settings.llm_api_base
    ).rstrip("/")

    api_key = (
        override.api_key if override and override.api_key
        else preset.get("api_key") or settings.llm_api_key
    )

    model = (
        override.model_name if override and override.model_name
        else preset.get("model") or settings.llm_model
    )

    temperature = (
        override.temperature if override and override.temperature is not None
        else settings.llm_temperature
    )

    # Spark uses WebSocket, not HTTP — override must route to spark
    use_spark = (override and override.provider == "spark") or (
        not override and settings.model_provider == "spark"
    )

    provider = (
        override.provider if override and override.provider
        else settings.model_provider
    )

    return {
        "provider": provider,
        "api_base": api_base,
        "api_key": api_key,
        "model": model,
        "temperature": temperature,
        "timeout": settings.llm_timeout_seconds,
        "max_tokens": settings.llm_max_tokens,
        "use_spark": use_spark,
    }


def _call_openai_compatible(prompt: str, override: Optional[ModelOverride] = None) -> str:
    cfg = _resolve_overrides(override)
    if not cfg["api_key"]:
        raise ServiceError(ErrorCode.LLM_AUTH_FAILED, "LLM API Key 未配置")

    url = f"{cfg['api_base']}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {cfg['api_key']}",
    }
    payload = {
        "model": cfg["model"],
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": cfg["max_tokens"],
        "temperature": cfg["temperature"],
    }

    client = _get_http_client(timeout=cfg["timeout"])
    response = _retry_request(client, "POST", url, json=payload, headers=headers)
    if response.status_code == 401:
        raise ServiceError(ErrorCode.LLM_AUTH_FAILED, "LLM API Key 无效或已过期")
    response.raise_for_status()
    data = response.json()

    choices = data.get("choices", [])
    if not choices:
        raise ServiceError(ErrorCode.LLM_GENERATION_FAILED, "AI 服务返回空结果")
    return choices[0].get("message", {}).get("content", "").strip()


def _call_openai_compatible_with_system(system_prompt: str, user_prompt: str, override: Optional[ModelOverride] = None) -> str:
    cfg = _resolve_overrides(override)
    if not cfg["api_key"]:
        raise ServiceError(ErrorCode.LLM_AUTH_FAILED, "LLM API Key 未配置")

    url = f"{cfg['api_base']}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {cfg['api_key']}",
    }
    payload = {
        "model": cfg["model"],
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "max_tokens": cfg["max_tokens"],
        "temperature": cfg["temperature"],
    }

    client = _get_http_client(timeout=cfg["timeout"])
    response = _retry_request(client, "POST", url, json=payload, headers=headers)
    if response.status_code == 401:
        raise ServiceError(ErrorCode.LLM_AUTH_FAILED, "LLM API Key 无效或已过期")
    response.raise_for_status()
    data = response.json()

    choices = data.get("choices", [])
    if not choices:
        raise ServiceError(ErrorCode.LLM_GENERATION_FAILED, "AI 服务返回空结果")
    return choices[0].get("message", {}).get("content", "").strip()


def _call_openai_compatible_json(prompt: str, override: Optional[ModelOverride] = None) -> dict:
    """Call with JSON mode enabled."""
    cfg = _resolve_overrides(override)
    if not cfg["api_key"]:
        raise ServiceError(ErrorCode.LLM_AUTH_FAILED, "LLM API Key 未配置")

    url = f"{cfg['api_base']}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {cfg['api_key']}",
    }
    payload = {
        "model": cfg["model"],
        "messages": [
            {
                "role": "system",
                "content": "You must respond with valid JSON only. No markdown, no explanation, just the JSON object.",
            },
            {"role": "user", "content": prompt},
        ],
        "max_tokens": cfg["max_tokens"],
        "temperature": cfg["temperature"],
    }

    # Only OpenAI-compatible providers support response_format
    if cfg.get("provider") in ("openai", "openai_compatible", "deepseek"):
        payload["response_format"] = {"type": "json_object"}

    client = _get_http_client(timeout=cfg["timeout"])
    response = _retry_request(client, "POST", url, json=payload, headers=headers)
    if response.status_code == 401:
        raise ServiceError(ErrorCode.LLM_AUTH_FAILED, "LLM API Key 无效或已过期")
    response.raise_for_status()
    data = response.json()

    choices = data.get("choices", [])
    if not choices:
        raise ServiceError(ErrorCode.LLM_GENERATION_FAILED, "AI 服务返回空结果")
    content = choices[0].get("message", {}).get("content", "").strip()
    return _extract_json_object(content)


def analyze_images(prompt: str, images: List[str], override: Optional[ModelOverride] = None) -> str:
    """Analyze images using vision-capable model (GPT-4o, etc.)."""
    cfg = _resolve_overrides(override)
    if not cfg["api_key"]:
        raise ServiceError(ErrorCode.LLM_AUTH_FAILED, "LLM API Key 未配置")

    # Use full model for vision if current model is mini variant
    vision_model = cfg["model"]
    if "mini" in vision_model:
        vision_model = vision_model.replace("-mini", "")
    if "gpt-" not in vision_model and "claude" not in vision_model:
        vision_model = cfg["model"]

    url = f"{cfg['api_base']}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {cfg['api_key']}",
    }

    # Build content array with text and images
    content_parts: List[dict] = [{"type": "text", "text": prompt}]
    for img_data in images:
        if img_data.startswith("data:"):
            content_parts.append({
                "type": "image_url",
                "image_url": {"url": img_data, "detail": "high"},
            })
        else:
            content_parts.append({
                "type": "image_url",
                "image_url": {"url": img_data, "detail": "high"},
            })

    payload = {
        "model": vision_model,
        "messages": [{"role": "user", "content": content_parts}],
        "max_tokens": cfg["max_tokens"],
        "temperature": cfg["temperature"],
    }

    client = _get_http_client(timeout=cfg["timeout"] * 2)
    response = _retry_request(client, "POST", url, json=payload, headers=headers)
    if response.status_code == 401:
        raise ServiceError(ErrorCode.LLM_AUTH_FAILED, "Vision API Key 无效或已过期")
    response.raise_for_status()
    data = response.json()

    choices = data.get("choices", [])
    if not choices:
        raise ServiceError(ErrorCode.LLM_GENERATION_FAILED, "Vision API 返回空结果")
    return choices[0].get("message", {}).get("content", "").strip()


# ── Spark WebSocket (legacy) ───────────────────────────────────────────────


def _spark_authorized_url() -> str:
    settings = get_settings()
    parsed = urlparse(settings.spark_api_url)
    date = format_datetime(datetime.now(timezone.utc), usegmt=True)
    signature_origin = f"host: {parsed.netloc}\ndate: {date}\nGET {parsed.path} HTTP/1.1"
    signature_sha = hmac.new(
        (settings.spark_api_secret or "").encode("utf-8"),
        signature_origin.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()
    signature = base64.b64encode(signature_sha).decode("utf-8")
    authorization_origin = (
        f'api_key="{settings.spark_api_key}", algorithm="hmac-sha256", '
        f'headers="host date request-line", signature="{signature}"'
    )
    authorization = base64.b64encode(authorization_origin.encode("utf-8")).decode("utf-8")
    query = urlencode({"authorization": authorization, "date": date, "host": parsed.netloc})
    return f"{settings.spark_api_url}?{query}"


def _call_spark(prompt: str) -> str:
    import websocket

    settings = get_settings()
    payload = {
        "header": {"app_id": settings.spark_app_id, "uid": "autolearning-live"},
        "parameter": {"chat": {"domain": settings.spark_model, "temperature": 0.4, "max_tokens": 2048}},
        "payload": {"message": {"text": [{"role": "user", "content": prompt}]}} ,
    }
    ws = websocket.create_connection(
        _spark_authorized_url(),
        timeout=settings.llm_timeout_seconds,
        sslopt={"cert_reqs": ssl.CERT_REQUIRED, "check_hostname": True},
    )
    try:
        ws.send(json.dumps(payload, ensure_ascii=False))
        chunks: List[str] = []
        while True:
            message = json.loads(ws.recv())
            header = message.get("header", {})
            if header.get("code") != 0:
                raise ServiceError(ErrorCode.LLM_GENERATION_FAILED, header.get("message", "星火模型调用失败"))
            choices = message.get("payload", {}).get("choices", {})
            for item in choices.get("text", []):
                chunks.append(item.get("content", ""))
            if choices.get("status") == 2:
                break
        return "".join(chunks).strip()
    finally:
        ws.close()


# ── Shared utilities ───────────────────────────────────────────────────────


def _repair_json_string(s: str) -> str:
    """Apply repair strategies for common LLM JSON output issues (ported from OpenMAIC)."""
    import re

    # Fix malformed property fragments: "key: value" -> "key": value
    s = re.sub(
        r'([,{]\s*)"([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(true|false|null|[+-]?\d+(?:\.\d+)?)"(?=\s*[,}])',
        lambda m: f'{m.group(1)}"{m.group(2)}": {m.group(3)}',
        s,
    )

    # Double-escape LaTeX backslash commands inside JSON strings
    # Preserve valid JSON escapes: \", \\, \/, \b, \f, \n, \r, \t, \uXXXX
    def _fix_latex_in_string(match: re.Match) -> str:
        content = match.group(1)
        fixed = re.sub(
            r'\\([a-zA-Z])',
            lambda m: m.group(0) if m.group(1) in 'bfnrtu' else '\\\\' + m.group(1),
            content,
        )
        return f'"{fixed}"'

    s = re.sub(r'"([^"\\]*(?:\\.[^"\\]*)*)"', _fix_latex_in_string, s)

    # Fix remaining invalid escape sequences
    s = re.sub(r'\\([^"\\\/bfnrtu\n\r])', lambda m: '\\\\' + m.group(1) if m.group(1).isalpha() else m.group(0), s)

    # Fix truncated JSON objects
    trimmed = s.strip()
    if trimmed.startswith('{') and not trimmed.endswith('}'):
        open_count = s.count('{')
        close_count = s.count('}')
        if open_count > close_count:
            s += '}' * (open_count - close_count)
    elif trimmed.startswith('[') and not trimmed.endswith(']'):
        last_obj = s.rfind('}')
        if last_obj > 0:
            s = s[:last_obj + 1] + ']'

    # Escape control characters
    s = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', s)

    # Remove trailing commas before } or ]
    s = re.sub(r',\s*([}\]])', r'\1', s)

    return s


def _extract_json_object(text: str) -> dict:
    """Extract and parse a JSON object from LLM output with multi-strategy repair."""
    cleaned = text.strip()

    # Strategy 1: Extract from markdown code blocks
    import re
    code_blocks = re.findall(r'```(?:json)?\s*([\s\S]*?)```', cleaned)
    for block in code_blocks:
        block = block.strip()
        if block.startswith('{') or block.startswith('['):
            try:
                payload = json.loads(block, strict=False)
                if isinstance(payload, dict):
                    return payload
            except json.JSONDecodeError:
                try:
                    payload = json.loads(_repair_json_string(block), strict=False)
                    if isinstance(payload, dict):
                        return payload
                except json.JSONDecodeError:
                    pass

    # Strategy 2: Bracket-matching extraction
    first_brace = cleaned.find('{')
    first_bracket = cleaned.find('[')
    if first_brace >= 0 or first_bracket >= 0:
        start = min(
            x for x in [first_brace, first_bracket] if x >= 0
        )
        depth = 0
        in_string = False
        escape_next = False
        end = -1
        for i in range(start, len(cleaned)):
            ch = cleaned[i]
            if escape_next:
                escape_next = False
                continue
            if ch == '\\' and in_string:
                escape_next = True
                continue
            if ch == '"' and not escape_next:
                in_string = not in_string
                continue
            if not in_string:
                if ch in '[{':
                    depth += 1
                elif ch in ']}':
                    depth -= 1
                    if depth == 0:
                        end = i
                        break
        if end > start:
            extracted = cleaned[start:end + 1]
            try:
                payload = json.loads(extracted, strict=False)
                if isinstance(payload, dict):
                    return payload
            except json.JSONDecodeError:
                try:
                    payload = json.loads(_repair_json_string(extracted), strict=False)
                    if isinstance(payload, dict):
                        return payload
                except json.JSONDecodeError:
                    pass

    # Strategy 3: Direct parse (original behavior)
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()

    for attempt_text in [cleaned, _repair_json_string(cleaned)]:
        try:
            payload = json.loads(attempt_text, strict=False)
            if isinstance(payload, dict):
                return payload
        except json.JSONDecodeError:
            pass
        # Try substring extraction
        start = attempt_text.find("{")
        end = attempt_text.rfind("}")
        if start >= 0 and end > start:
            try:
                payload = json.loads(attempt_text[start:end + 1], strict=False)
                if isinstance(payload, dict):
                    return payload
            except json.JSONDecodeError:
                pass

    # Strategy 4: json_repair — robust repair for malformed LLM JSON (unquoted keys, trailing commas, etc.)
    try:
        from json_repair import loads as repair_loads

        payload = repair_loads(text)
        if isinstance(payload, str):
            try:
                inner = json.loads(payload, strict=False)
                if isinstance(inner, dict):
                    return inner
            except Exception:
                pass
        if isinstance(payload, dict):
            return payload
    except Exception:
        pass

    raise ValueError(f"无法从 LLM 输出中提取有效 JSON（前100字符: {text[:100]!r}）")


def _validate_required_keys(payload: dict, required_keys: Optional[Iterable[str]]) -> None:
    missing = [key for key in required_keys or [] if key not in payload]
    if missing:
        raise ValueError(f"Structured model output missing keys: {', '.join(missing)}")


def _mock_json(required_keys: Optional[Iterable[str]] = None) -> dict:
    keys = set(required_keys or [])
    topic = "栈的基本概念"

    if {"basic_info", "knowledge_profile", "learning_goal", "learning_preference", "learning_behavior", "cognitive_profile"} <= keys:
        return {
            "basic_info": {"major": "计算机专业", "grade": "大二", "school": None},
            "knowledge_profile": {
                "overall_level": "beginner",
                "known_topics": ["栈的基本概念"],
                "weak_topics": ["递归", "复杂度分析", "栈的应用"],
                "mastery_level": {"栈的基本概念": 0.4},
                "topic_dimensions": {
                    "栈的基本概念": {
                        "mastery": "mid",
                        "application": "low",
                        "memory": "mid",
                        "understanding": "mid",
                    }
                },
            },
            "learning_goal": {
                "current_goal": "两周内掌握栈和队列",
                "target_course": "数据结构",
                "target_level": "project_practice",
                "deadline": None,
            },
            "learning_preference": {
                "learning_style": "visual",
                "resource_preference": {
                    "document": 0.7,
                    "mindmap": 0.8,
                    "quiz": 0.7,
                    "video": 0.6,
                    "animation": 0.6,
                    "code_case": 0.7,
                    "reading": 0.6,
                },
                "difficulty_preference": "step_by_step",
            },
            "learning_behavior": {
                "average_study_minutes": 45,
                "active_period": "evening",
                "completion_rate": 0.0,
                "recent_scores": [],
                "last_knowledge_point": topic,
            },
            "cognitive_profile": {
                "cognitive_style": "mixed",
                "abstract_understanding": "medium",
                "hands_on_ability": "medium",
                "reading_patience": "medium",
            },
            "completeness_score": 0.82,
            "confidence_score": 0.78,
            "update_reason": "mock profile extraction",
        }

    if {"title", "strategy", "nodes"} <= keys:
        return {
            "title": "数据结构入门学习路径",
            "strategy": {"summary": "按概念、实践、巩固的顺序学习。"},
            "nodes": [
                {
                    "knowledge_point": "栈的基本概念",
                    "estimated_minutes": 30,
                    "recommended_resource_types": ["document", "mindmap", "quiz"],
                    "reason": "先掌握后进先出的核心概念。",
                },
                {
                    "knowledge_point": "队列的基本概念",
                    "estimated_minutes": 30,
                    "recommended_resource_types": ["document", "quiz"],
                    "reason": "对比先进先出与后进先出。",
                },
                {
                    "knowledge_point": "栈的应用",
                    "estimated_minutes": 45,
                    "recommended_resource_types": ["code_case", "quiz"],
                    "reason": "通过括号匹配练习巩固应用。",
                },
            ],
        }

    if {"title", "summary", "sections"} <= keys:
        return {
            "title": f"{topic}学习大纲",
            "summary": "围绕概念、操作和应用建立学习结构。",
            "sections": [
                {
                    "heading": "核心概念",
                    "key_points": ["后进先出", "入栈", "出栈"],
                    "description": "解释栈的定义和基本操作。",
                },
                {
                    "heading": "典型应用",
                    "key_points": ["括号匹配", "函数调用"],
                    "description": "说明栈在常见问题中的作用。",
                },
            ],
        }

    if "sections" in keys:
        return {
            "sections": [
                {
                    "heading": "核心概念",
                    "content": "栈是一种后进先出的线性结构，常见操作包括入栈、出栈和查看栈顶。概念理解的关键是只允许在栈顶进行操作。",
                },
                {
                    "heading": "应用示例",
                    "content": "括号匹配可以用栈保存尚未匹配的左括号，遇到右括号时弹出并检查是否匹配。",
                },
            ],
            "examples": ["浏览器后退记录", "函数调用栈"],
            "common_mistakes": ["混淆栈和队列的进出顺序"],
            "next_steps": ["练习括号匹配"],
            "key_concepts": ["后进先出", "栈顶"],
            "discussion_questions": ["栈和队列的差异是什么？"],
            "references": ["本地知识库"],
        }

    if {"title", "markdown", "summary"} <= keys:
        return {
            "title": f"{topic}学习文档",
            "markdown": (
                f"# {topic}\n\n"
                "栈是一种后进先出的线性数据结构。理解这个概念时，可以把入栈看作把元素放到栈顶，出栈看作从栈顶取走元素。\n\n"
                "## 概念要点\n\n- 只能在栈顶操作\n- 入栈和出栈会改变栈顶\n- 常用于括号匹配和函数调用\n"
            ),
            "summary": "介绍栈的核心概念和基础应用。",
            "outline": ["概念", "操作", "应用"],
            "examples": ["括号匹配"],
            "common_mistakes": ["把栈当作队列使用"],
            "next_steps": ["完成一道括号匹配练习"],
            "key_concepts": ["后进先出", "栈顶"],
            "discussion_questions": ["为什么函数调用需要栈？"],
            "references": ["本地知识库"],
        }

    if {"title", "questions"} <= keys:
        return {
            "title": f"{topic} - 练习题",
            "overview": "用于检查对栈概念的理解。",
            "questions": [
                {
                    "type": "choice",
                    "stem": "栈的典型访问顺序是什么？",
                    "options": ["先进先出", "后进先出", "随机访问"],
                    "answer": "后进先出",
                    "explanation": "栈只在栈顶插入和删除元素。",
                    "difficulty": "beginner",
                }
            ],
            "scoring_rules": ["答对核心概念即可得分"],
        }

    if {"title", "mindmap_markdown"} <= keys:
        return {
            "title": f"{topic}思维导图",
            "mindmap_markdown": f"# {topic}\n## 概念\n### 后进先出\n## 操作\n### push\n### pop\n## 应用\n### 括号匹配\n",
            "summary": "用导图梳理栈的概念、操作和应用。",
            "key_branches": ["概念", "操作", "应用"],
        }

    if {"title", "drawio_xml"} <= keys:
        return {
            "title": f"{topic}流程图",
            "drawio_xml": "<mxfile><diagram name=\"stack\"><mxGraphModel><root></root></mxGraphModel></diagram></mxfile>",
            "summary": "栈操作流程图。",
            "node_count": 3,
        }

    if {"title", "scenes"} <= keys:
        return {
            "title": f"{topic}教学分镜",
            "total_seconds": 90,
            "scenes": [
                {
                    "frame": 1,
                    "duration_seconds": 30,
                    "visual_description": "展示一个空栈和入栈过程。",
                    "narration": "元素从栈顶进入。",
                    "image_prompt": "educational stack push diagram",
                },
                {
                    "frame": 2,
                    "duration_seconds": 30,
                    "visual_description": "展示出栈过程。",
                    "narration": "最后进入的元素最先离开。",
                    "image_prompt": "educational stack pop diagram",
                },
            ],
            "summary": "通过分镜解释栈的后进先出。",
            "key_points": ["后进先出", "栈顶操作"],
        }

    if {"title", "language", "code", "explanation"} <= keys:
        return {
            "title": f"{topic}代码案例",
            "language": "python",
            "code": "def is_balanced(text):\n    stack = []\n    pairs = {')': '(', ']': '[', '}': '{'}\n    for ch in text:\n        if ch in pairs.values():\n            stack.append(ch)\n        elif ch in pairs:\n            if not stack or stack.pop() != pairs[ch]:\n                return False\n    return not stack\n",
            "run_instructions": ["保存为 stack_demo.py", "运行 python stack_demo.py"],
            "explanation": "使用栈保存未匹配的左括号，遇到右括号时检查栈顶。",
            "checkpoints": ["理解 push/pop", "完成括号匹配"],
        }

    if {"answer", "next_step", "markdown"} <= keys:
        return {
            "answer": "可以先把栈理解为只从一端进出的容器，最后放入的元素会最先取出。",
            "next_step": "尝试手写一次括号匹配过程。",
            "references": [],
            "diagram_prompt": None,
            "markdown": "可以先把栈理解为只从一端进出的容器，最后放入的元素会最先取出。",
        }

    if "quality_score" in keys:
        return {"quality_score": 0.85, "feedback": "mock quality check passed"}

    if "score" in keys:
        return {"score": 85}

    return {key: [] if key.endswith("s") else "" for key in keys}


def _mock_text(prompt: str) -> str:
    if "intent" in prompt.lower() or "意图" in prompt:
        return '{"intent": "resource_generation", "confidence": 0.9, "reason": "mock intent"}'
    return "你好，我是本地 mock 模型。"


# ── Public API ─────────────────────────────────────────────────────────────


def _dispatch_text(prompt: str, override: Optional[ModelOverride] = None) -> str:
    """Route to the configured LLM provider for text generation."""
    cfg = _resolve_overrides(override)

    if cfg["provider"] == "mock":
        return _mock_text(prompt)

    if cfg["use_spark"] and not (override and override.api_base):
        status = get_model_status()
        if status["mode"] != "spark":
            raise ServiceError(ErrorCode.LLM_AUTH_FAILED, "星火模型未配置或 websocket-client 未安装")
        return _call_spark(prompt)

    return _call_cached("text", cfg, [prompt], lambda: _call_openai_compatible(prompt, override))


def _dispatch_json(prompt: str, override: Optional[ModelOverride] = None) -> dict:
    """Route to the configured LLM provider for JSON generation."""
    cfg = _resolve_overrides(override)

    if cfg["provider"] == "mock":
        return _mock_json()

    if cfg["use_spark"] and not (override and override.api_base):
        status = get_model_status()
        if status["mode"] != "spark":
            raise ServiceError(ErrorCode.LLM_AUTH_FAILED, "星火模型未配置或 websocket-client 未安装")
        return _extract_json_object(_call_spark(prompt))

    return _call_cached("json", cfg, [prompt], lambda: _call_openai_compatible_json(prompt, override), clone=True)


def _fallback_override(current: Optional[ModelOverride]) -> Optional[ModelOverride]:
    """Build a model override for the configured fallback provider (None when unset/already used)."""
    settings = get_settings()
    fb_model = getattr(settings, "llm_fallback_model", None)
    if not fb_model:
        return None
    if current and current.model_name == fb_model:
        return None
    provider = current.provider if current and current.provider else "openai_compatible"
    return ModelOverride(
        provider=provider,
        api_base=getattr(settings, "llm_fallback_api_base", None) or None,
        api_key=getattr(settings, "llm_fallback_api_key", None) or None,
        model_name=fb_model,
    )


def _try_text_fallback(prompt: str, system_prompt: Optional[str], model_override: Optional[ModelOverride]) -> Optional[str]:
    fb = _fallback_override(model_override)
    if fb is None:
        return None
    try:
        if system_prompt is None:
            result = _dispatch_text(prompt, fb)
        else:
            result = generate_with_system_prompt(system_prompt, prompt, model_override=fb)
        _cb_record_success()
        return result
    except Exception:
        return None


def generate_text(prompt: str, fallback: Optional[str] = None, model_override: Optional[ModelOverride] = None) -> str:
    """Generate text from the configured LLM. Raises on failure unless fallback is provided."""
    if _cb_is_open():
        fb_text = _try_text_fallback(prompt, None, model_override)
        if fb_text is not None:
            return fb_text
        if fallback is not None:
            return fallback
        raise ServiceError(ErrorCode.LLM_CIRCUIT_OPEN)
    try:
        result = _dispatch_text(prompt, model_override)
        _cb_record_success()
        return result
    except Exception:
        _cb_record_failure()
        fb_text = _try_text_fallback(prompt, None, model_override)
        if fb_text is not None:
            return fb_text
        if fallback is not None:
            return fallback
        raise


def generate_with_system_prompt(system_prompt: str, user_prompt: str, fallback: Optional[str] = None, model_override: Optional[ModelOverride] = None) -> str:
    """Generate text with separate system and user messages for better LLM instruction following."""
    if _cb_is_open():
        fb_text = _try_text_fallback(user_prompt, system_prompt, model_override)
        if fb_text is not None:
            return fb_text
        if fallback is not None:
            return fallback
        raise ServiceError(ErrorCode.LLM_CIRCUIT_OPEN)
    cfg = _resolve_overrides(model_override)
    try:
        if cfg["provider"] == "mock":
            result = _mock_text(user_prompt)
        elif cfg["use_spark"] and not (model_override and model_override.api_base):
            result = _call_spark(f"[SYSTEM]\n{system_prompt}\n[USER]\n{user_prompt}")
        else:
            result = _call_cached(
                "text_sys", cfg, [system_prompt, user_prompt],
                lambda: _call_openai_compatible_with_system(system_prompt, user_prompt, model_override),
            )
        _cb_record_success()
        return result
    except Exception:
        _cb_record_failure()
        fb_text = _try_text_fallback(user_prompt, system_prompt, model_override)
        if fb_text is not None:
            return fb_text
        if fallback is not None:
            return fallback
        raise


def generate_json_with_system(
    system_prompt: str,
    user_prompt: str,
    fallback: Optional[dict] = None,
    required_keys: Optional[Iterable[str]] = None,
    model_override: Optional[ModelOverride] = None,
) -> dict:
    """Generate JSON with separate system/user messages. Falls back to text extraction on parse failure."""
    if _resolve_overrides(model_override)["provider"] == "mock":
        return _mock_json(required_keys)

    text = generate_with_system_prompt(system_prompt, user_prompt, model_override=model_override)
    try:
        parsed = json.loads(text)
        if required_keys and not all(k in parsed for k in required_keys):
            raise ValueError("missing required keys")
        return parsed
    except (json.JSONDecodeError, ValueError):
        # Try to extract JSON from markdown code blocks
        import re
        match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
        if match:
            parsed = json.loads(match.group(1))
            if required_keys and not all(k in parsed for k in required_keys):
                raise
            return parsed
        try:
            from json_repair import loads as repair_loads

            repaired = repair_loads(text)
            if isinstance(repaired, dict) and (not required_keys or all(k in repaired for k in required_keys)):
                return repaired
        except Exception:
            pass
        if fallback is not None:
            return fallback
        raise


def generate_stream(prompt: str, model_override: Optional[ModelOverride] = None):
    """Yield text chunks from a streaming LLM call (OpenAI-compatible SSE)."""
    if _cb_is_open():
        raise ServiceError(ErrorCode.LLM_CIRCUIT_OPEN)
    cfg = _resolve_overrides(model_override)
    if not cfg["api_key"]:
        raise ServiceError(ErrorCode.LLM_AUTH_FAILED, "LLM API Key 未配置")

    url = f"{cfg['api_base']}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {cfg['api_key']}",
    }
    payload = {
        "model": cfg["model"],
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": cfg["max_tokens"],
        "temperature": cfg["temperature"],
        "stream": True,
    }

    last_exc: Optional[Exception] = None
    for attempt in range(_MAX_HTTP_RETRIES + 1):
        yielded_any = False
        try:
            client = _get_http_client(cfg["timeout"])
            with client.stream("POST", url, json=payload, headers=headers) as response:
                    if response.status_code in _TRANSIENT_STATUS_CODES and attempt < _MAX_HTTP_RETRIES:
                        retry_after = response.headers.get("retry-after")
                        time.sleep(float(retry_after) if retry_after else _BASE_DELAY * (2 ** attempt))
                        continue
                    response.raise_for_status()
                    for line in response.iter_lines():
                        if not line or not line.startswith("data: "):
                            continue
                        data_str = line[6:]
                        if data_str.strip() == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                            delta = chunk.get("choices", [{}])[0].get("delta", {})
                            content = delta.get("content")
                            if content:
                                yielded_any = True
                                yield content
                        except (json.JSONDecodeError, IndexError, KeyError):
                            continue
            _cb_record_success()
            return
        except httpx.ConnectTimeout:
            _cb_record_failure()
            raise ServiceError(ErrorCode.LLM_AUTH_FAILED, f"LLM 连接失败，请检查 API 地址和网络: {url}")
        except (httpx.TimeoutException, httpx.ReadError, httpx.RemoteProtocolError) as exc:
            last_exc = exc
            _cb_record_failure()
            if yielded_any:
                raise
            if attempt < _MAX_HTTP_RETRIES:
                time.sleep(_BASE_DELAY * (2 ** attempt))
                continue
            raise ServiceError(ErrorCode.LLM_TIMEOUT, f"LLM 流式请求超时（{cfg['timeout']}s）")
        except Exception:
            _cb_record_failure()
            raise
    raise last_exc or ServiceError(ErrorCode.LLM_GENERATION_FAILED, "LLM 流式请求失败")


def generate_stream_with_system(system_prompt: str, user_prompt: str, model_override: Optional[ModelOverride] = None):
    """Yield text chunks from a streaming LLM call with separate system/user messages."""
    if _cb_is_open():
        raise ServiceError(ErrorCode.LLM_CIRCUIT_OPEN)
    cfg = _resolve_overrides(model_override)
    if not cfg["api_key"]:
        raise ServiceError(ErrorCode.LLM_AUTH_FAILED, "LLM API Key 未配置")

    url = f"{cfg['api_base']}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {cfg['api_key']}",
    }
    payload = {
        "model": cfg["model"],
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "max_tokens": cfg["max_tokens"],
        "temperature": cfg["temperature"],
        "stream": True,
    }

    last_exc: Optional[Exception] = None
    for attempt in range(_MAX_HTTP_RETRIES + 1):
        yielded_any = False
        try:
            client = _get_http_client(cfg["timeout"])
            with client.stream("POST", url, json=payload, headers=headers) as response:
                    if response.status_code in _TRANSIENT_STATUS_CODES and attempt < _MAX_HTTP_RETRIES:
                        retry_after = response.headers.get("retry-after")
                        time.sleep(float(retry_after) if retry_after else _BASE_DELAY * (2 ** attempt))
                        continue
                    response.raise_for_status()
                    for line in response.iter_lines():
                        if not line or not line.startswith("data: "):
                            continue
                        data_str = line[6:]
                        if data_str.strip() == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                            delta = chunk.get("choices", [{}])[0].get("delta", {})
                            content = delta.get("content")
                            if content:
                                yielded_any = True
                                yield content
                        except (json.JSONDecodeError, IndexError, KeyError):
                            continue
            _cb_record_success()
            return  # success — exit retry loop
        except httpx.ConnectTimeout:
            _cb_record_failure()
            raise ServiceError(ErrorCode.LLM_AUTH_FAILED, f"LLM 连接失败，请检查 API 地址和网络: {url}")
        except (httpx.TimeoutException, httpx.ReadError, httpx.RemoteProtocolError) as exc:
            last_exc = exc
            _cb_record_failure()
            if yielded_any:
                raise  # already yielded partial data, can't retry
            if attempt < _MAX_HTTP_RETRIES:
                time.sleep(_BASE_DELAY * (2 ** attempt))
                continue
            raise ServiceError(ErrorCode.LLM_TIMEOUT, f"LLM 流式请求超时（{cfg['timeout']}s）")
        except Exception:
            _cb_record_failure()
            raise
    raise last_exc or ServiceError(ErrorCode.LLM_GENERATION_FAILED, "LLM 流式请求失败")


def generate_json(
    prompt: str,
    fallback: Optional[dict] = None,
    required_keys: Optional[Iterable[str]] = None,
    schema: Optional[type[BaseModel]] = None,
    max_retries: Optional[int] = None,
    model_override: Optional[ModelOverride] = None,
) -> dict:
    """Generate structured JSON from the configured LLM with retry and validation."""
    if _resolve_overrides(model_override)["provider"] == "mock":
        payload = _mock_json(required_keys)
        _validate_required_keys(payload, required_keys)
        if schema is not None:
            payload = schema.model_validate(payload).model_dump(mode="json")
        payload["_model_mode"] = "mock"
        payload["_retry_count"] = 0
        _cb_record_success()
        return payload

    if _cb_is_open():
        if fallback is not None:
            return {**fallback, "_model_mode": "circuit_breaker_open", "_retry_count": 0}
        raise ServiceError(ErrorCode.LLM_CIRCUIT_OPEN)

    settings = get_settings()
    retries = settings.spark_json_retries if max_retries is None else max_retries
    last_error: Optional[Exception] = None

    strict_prompt = (
        f"{prompt}\n\n"
        f"Only return one JSON object. Required keys: {', '.join(required_keys or [])}."
    )

    for attempt in range(retries + 1):
        attempt_prompt = strict_prompt if attempt == 0 else f"{strict_prompt}\nFix the previous invalid JSON. Error: {last_error}"
        try:
            payload = _dispatch_json(attempt_prompt, model_override)
            _validate_required_keys(payload, required_keys)
            if schema is not None:
                payload = schema.model_validate(payload).model_dump(mode="json")
            payload["_model_mode"] = get_model_status()["provider"]
            payload["_retry_count"] = attempt
            _cb_record_success()
            return payload
        except (json.JSONDecodeError, ValidationError, ValueError, RuntimeError, httpx.HTTPError) as exc:
            last_error = exc

    _cb_record_failure()
    # All retries exhausted — try the configured fallback provider once
    fb = _fallback_override(model_override)
    if fb is not None:
        try:
            payload = _dispatch_json(strict_prompt, fb)
            _validate_required_keys(payload, required_keys)
            if schema is not None:
                payload = schema.model_validate(payload).model_dump(mode="json")
            payload["_model_mode"] = "fallback_model"
            payload["_retry_count"] = retries + 1
            _cb_record_success()
            return payload
        except Exception:
            pass
    if fallback is not None:
        return {**fallback, "_model_mode": "fallback_after_retries", "_retry_count": retries + 1}

    raise ServiceError(ErrorCode.LLM_GENERATION_FAILED, f"结构化 JSON 生成失败（{retries + 1} 次尝试）: {last_error}")
