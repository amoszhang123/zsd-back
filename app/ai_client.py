"""DeepSeek（OpenAI 兼容接口）的最小客户端。

只做一件事：发 /chat/completions 请求，取回 JSON 对象和 token 用量。
用标准库 urllib，不引新依赖；错误信息面向老板/运维，能直接看出是 key 错、
余额不足、限流还是网络问题。
"""

from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request

from app.config import settings


class LlmError(Exception):
    """调用模型失败（带可读原因）。"""

    def __init__(self, message: str, usage: dict | None = None):
        super().__init__(message)
        # 响应拿到了但后续解析失败时，token 仍然被消耗了，带上方便记账
        self.usage = usage or {}


class _Retryable(LlmError):
    """429 / 5xx / 网络超时，可重试。"""


def configured() -> bool:
    return bool((settings.llm_api_key or "").strip())


def _http_hint(code: int, body: str) -> str:
    if code in (401, 403):
        return f"DeepSeek API Key 无效或无权限（HTTP {code}），请检查服务器 .env 的 LLM_API_KEY"
    if code == 402:
        return "DeepSeek 账户余额不足（HTTP 402）"
    if code == 429:
        return "模型接口限流（HTTP 429）"
    if code >= 500:
        return f"模型服务暂时不可用（HTTP {code}）"
    return f"模型接口返回错误（HTTP {code}）：{body[:140]}"


def _post(payload: dict, timeout: float) -> dict:
    url = f"{(settings.llm_base_url or '').rstrip('/')}/chat/completions"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {(settings.llm_api_key or '').strip()}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            pass
        msg = _http_hint(exc.code, body)
        if exc.code == 429 or exc.code >= 500:
            raise _Retryable(msg) from exc
        raise LlmError(msg) from exc
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise _Retryable(f"调用模型失败（网络/超时）：{reason}") from exc

    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise LlmError(f"模型响应不是合法 JSON：{raw[:140]}") from exc
    if not isinstance(data, dict):
        raise LlmError("模型响应结构异常")
    return data


def _strip_fence(text: str) -> str:
    s = (text or "").strip()
    if s.startswith("```"):
        lines = s.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        s = "\n".join(lines).strip()
    return s


def _post_retry(payload: dict, timeout: float) -> dict:
    for attempt in range(3):
        try:
            return _post(payload, timeout)
        except _Retryable as exc:
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
                continue
            err = LlmError(str(exc))
            err.retryable = True     # 网络/429/5xx：上层 Agent 可再重试
            raise err from exc
    raise LlmError("调用模型失败")


def _usage_of(data: dict) -> dict:
    u = data.get("usage") or {}
    return {
        "prompt_tokens": int(u.get("prompt_tokens") or 0),
        "completion_tokens": int(u.get("completion_tokens") or 0),
        "cache_hit_tokens": int(u.get("prompt_cache_hit_tokens") or 0),
    }


def chat_raw(
    messages: list[dict],
    *,
    model: str | None = None,
    tools: list[dict] | None = None,
    tool_choice: str = "auto",
    temperature: float = 0.0,
    max_tokens: int = 8192,
    timeout: float | None = None,
) -> tuple[dict, dict]:
    """带工具支持的对话调用。返回 (assistant message, usage)。

    message 形如 {"role": "assistant", "content": "...", "tool_calls": [...]}，
    tool_calls 存在时由调用方执行工具并继续对话。
    """
    if not configured():
        raise LlmError("未配置 LLM_API_KEY")
    timeout = float(timeout or settings.ai_request_timeout or 90)
    payload: dict = {
        "model": model or settings.llm_model or "deepseek-chat",
        "messages": messages,
        "temperature": temperature,
        "max_tokens": int(max_tokens),
        "stream": False,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = tool_choice
    data = _post_retry(payload, timeout)
    try:
        choice = data["choices"][0]
        message = choice["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LlmError("模型响应结构异常：缺少 choices[0].message") from exc
    if not isinstance(message, dict):
        raise LlmError("模型响应结构异常：message 不是对象")
    # 调用方用它判断「输出被 max_tokens 截断」(finish_reason == "length" / "max_tokens")
    message["finish_reason"] = str(choice.get("finish_reason") or "")
    return message, _usage_of(data)


def chat_image_json(
    image_b64: str,
    media_type: str,
    *,
    prompt: str,
    system: str = "",
    model: str | None = None,
    temperature: float = 0.0,
    max_tokens: int = 4096,
    timeout: float | None = None,
) -> tuple[dict, dict]:
    """多模态图片输入 → JSON 对象（DeepSeek deepseek-flash 等 OpenAI 兼容视觉模型）。

    图片以 data URL 内联发送（不传外部 URL，不依赖对方抓取）。
    返回值与 chat_json 相同：(解析后的对象, usage)。
    """
    messages: list[dict] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append(
        {
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{media_type};base64,{image_b64}"},
                },
            ],
        }
    )
    return chat_json(
        messages,
        model=model or settings.vision_model or "deepseek-flash",
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=timeout,
    )


def chat_json(
    messages: list[dict],
    *,
    model: str | None = None,
    temperature: float = 0.0,
    max_tokens: int = 8192,
    timeout: float | None = None,
) -> tuple[dict, dict]:
    """请求模型并解析 JSON 输出。返回 (对象, usage)。

    429 / 5xx / 网络超时自动重试 2 次（间隔 1.5s、3s）；其余错误直接抛出。
    """
    if not configured():
        raise LlmError("未配置 LLM_API_KEY")
    timeout = float(timeout or settings.ai_request_timeout or 90)
    payload = {
        "model": model or settings.llm_model or "deepseek-chat",
        "messages": messages,
        "temperature": temperature,
        "max_tokens": int(max_tokens),
        "response_format": {"type": "json_object"},
        "stream": False,
    }
    data = _post_retry(payload, timeout)

    try:
        content = data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as exc:
        raise LlmError("模型响应结构异常：缺少 choices[0].message.content") from exc

    usage = _usage_of(data)
    text = _strip_fence(content)
    try:
        obj = json.loads(text)
    except ValueError as exc:
        raise LlmError(f"模型返回不是合法 JSON：{text[:160]}", usage=usage) from exc
    if not isinstance(obj, dict):
        raise LlmError("模型返回 JSON 不是对象", usage=usage)
    return obj, usage
