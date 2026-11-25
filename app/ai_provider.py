import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.config import get_settings


class AIProviderError(RuntimeError):
    pass


def _post(path: str, payload: dict[str, object]) -> dict[str, object]:
    settings = get_settings()
    if not settings.ai_api_key:
        raise AIProviderError("AI_API_KEY is not configured on the backend.")
    request = Request(
        f"{settings.ai_base_url.rstrip('/')}/{path.lstrip('/')}",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {settings.ai_api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=60) as response:
            result = json.loads(response.read())
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:500]
        raise AIProviderError(f"AI provider returned HTTP {error.code}: {detail}") from error
    except (URLError, TimeoutError) as error:
        raise AIProviderError(f"Could not reach the configured AI provider: {error}") from error
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise AIProviderError("AI provider returned an invalid JSON response.") from error
    if not isinstance(result, dict):
        raise AIProviderError("AI provider returned an unexpected response.")
    return result


def complete_chat(messages: list[dict[str, str]], json_mode: bool = False) -> str:
    settings = get_settings()
    payload: dict[str, object] = {
        "model": settings.ai_chat_model,
        "messages": messages,
        "temperature": 0.2,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    result = _post("chat/completions", payload)
    try:
        content = result["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as error:
        raise AIProviderError("AI provider response did not contain a chat completion.") from error
    if not isinstance(content, str) or not content.strip():
        raise AIProviderError("AI provider returned an empty chat completion.")
    return content.strip()


def embed_texts(texts: list[str]) -> tuple[list[list[float]], str]:
    settings = get_settings()
    if not settings.ai_api_key or settings.ai_embedding_model == "local-hash-128":
        from app.rag import LOCAL_EMBEDDING_MODEL, local_embed_text

        return [local_embed_text(text) for text in texts], LOCAL_EMBEDDING_MODEL

    result = _post(
        "embeddings",
        {"model": settings.ai_embedding_model, "input": texts},
    )
    try:
        rows = sorted(result["data"], key=lambda row: row["index"])
        vectors = [row["embedding"] for row in rows]
    except (KeyError, TypeError) as error:
        raise AIProviderError("AI provider response did not contain embeddings.") from error
    if len(vectors) != len(texts) or any(
        not isinstance(vector, list)
        or not vector
        or any(not isinstance(value, (int, float)) for value in vector)
        for vector in vectors
    ):
        raise AIProviderError("AI provider returned malformed embeddings.")
    return [[float(value) for value in vector] for vector in vectors], settings.ai_embedding_model
