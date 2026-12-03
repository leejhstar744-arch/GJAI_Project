"""[AWS 자동 반영 전용, 2026-11-29] Claude(anthropic) 호출을 Gemini 로 바꿔 보내는 대역.

사용자 지시(2026-11-29): "claude 키를 요청하는 부분은 제미나이로 변환하도록 변경".
AWS deploy.sh 가 팀원 crop_monitor 의 `import anthropic` 을
`from crop_monitor import anthropic_gemini as anthropic` 로 바꿔 끼운다. 팀원 저장소 코드는 바꾸지 않는다.

팀원 코드가 쓰는 만큼만 흉내 낸다.
- anthropic.Anthropic(api_key=...)  → .messages.create(...) / .beta.messages.create(betas=..., ...)
- 받는 값: model, max_tokens, system(글 또는 글 조각 목록), messages(user 한 번),
  output_config={"effort": ..., "format": {"type": "json_schema", "schema": ...}}.
  betas·fallbacks·cache_control 같은 Claude 전용 값은 버린다.
- 돌려주는 값: .stop_reason("end_turn" | "max_tokens" | "refusal"), .content[*].type/.text,
  .usage.input_tokens/output_tokens(생각 토큰 포함)/cache_read_input_tokens/cache_creation_input_tokens
- 오류: 키·권한·모델 이름 오류는 AuthenticationError·PermissionDeniedError·NotFoundError 로 모두 잡히는
  FatalError, 그 밖의 실패는 APIError.
실제 요청은 같은 폴더의 gemini.py(Interactions API, store=false, 표준 라이브러리만)가 보낸다.
"""

from __future__ import annotations

from types import SimpleNamespace

from crop_monitor import gemini as _g

# 생각 정도: Claude effort → Gemini thinking_level
_THINKING = {"low": "low", "medium": "medium", "high": "high", "xhigh": "high", "max": "high"}


class APIError(RuntimeError):
    pass


class APIConnectionError(APIError):
    pass


class RateLimitError(APIError):
    pass


class InternalServerError(APIError):
    pass


class BadRequestError(APIError):
    pass


class AuthenticationError(APIError):
    pass


class PermissionDeniedError(APIError):
    pass


class NotFoundError(APIError):
    pass


class FatalError(AuthenticationError, PermissionDeniedError, NotFoundError, BadRequestError):
    """키·권한·모델 이름·요청 형식 오류. 다시 보내도 같다."""


def _key():
    from crop_monitor.keys import WHERE, read_key
    key = read_key()
    if not key:
        raise FatalError(f"Gemini API 키가 없습니다: {WHERE}")
    return key


def _parts(content) -> list:
    if isinstance(content, str):
        return [_g.text_part(content)]
    out = []
    for b in content:
        t = b.get("type")
        if t == "text":
            out.append(_g.text_part(b["text"]))
        elif t == "image" and (b.get("source") or {}).get("type") == "base64":
            src = b["source"]
            out.append({"type": "image", "data": src["data"], "mime_type": src.get("media_type", "image/jpeg")})
        else:
            raise BadRequestError(f"Gemini 로 바꿀 수 없는 조각: {t}")
    return out


def _system(system) -> str:
    if system is None:
        return ""
    if isinstance(system, str):
        return system
    return "\n\n".join(b.get("text", "") for b in system if b.get("type") == "text")


class _Messages:
    def __init__(self, client):
        self._c = client

    def create(self, *, model, max_tokens, messages, system=None, output_config=None, betas=None, **_ignored):
        if str(model).startswith("claude"):
            raise FatalError(f"Claude 모델 이름이 남아 있습니다: {model} (AWS 반영 때 Gemini 모델로 바꿔야 함)")
        if len(messages) != 1 or messages[0].get("role") != "user":
            raise BadRequestError("Gemini 대역은 user 메시지 하나만 받습니다")
        oc = output_config or {}
        fmt = oc.get("format") or {}
        body = {
            "model": model,
            "system_instruction": _system(system),
            "input": _parts(messages[0]["content"]),
            "generation_config": {"max_output_tokens": int(max_tokens)},
            "store": False,
        }
        if fmt.get("type") == "json_schema":
            body["response_format"] = {"type": "text", "mime_type": "application/json", "schema": fmt["schema"]}
        level = _THINKING.get(str(oc.get("effort") or "low"), "low")
        body["generation_config"]["thinking_level"] = level
        try:
            resp = self._c._post("/interactions", body)
        except _g.GeminiFatal as e:
            raise FatalError(str(e)) from None
        except _g.GeminiError as e:
            raise APIError(str(e)) from None
        u = _g.GeminiClient._usage(resp)
        usage = SimpleNamespace(input_tokens=u["input_tokens"], output_tokens=u["output_tokens"] + u["thought_tokens"],
                                cache_read_input_tokens=u["cached_tokens"], cache_creation_input_tokens=0)
        text = "".join(c.get("text", "") for s in resp.get("steps", []) if s.get("type") == "model_output"
                       for c in s.get("content", []) if c.get("type") == "text")
        status = resp.get("status")
        details = None
        if status == "incomplete":
            stop = "max_tokens"
        elif status == "completed" and text.strip():
            stop = "end_turn"
        elif status == "completed":
            stop, details = "refusal", SimpleNamespace(category="gemini_empty_answer")
        else:
            raise APIError(f"Gemini 응답이 끝나지 않았습니다: {status}")
        return SimpleNamespace(model=model, stop_reason=stop, stop_details=details, usage=usage,
                               content=[SimpleNamespace(type="text", text=text)] if text else [])


class Anthropic:
    """이름만 Anthropic. 요청은 Gemini 로 간다."""

    def __init__(self, api_key=None, **_ignored):
        self._c = _g.GeminiClient(api_key or _key())
        self.messages = _Messages(self._c)
        self.beta = SimpleNamespace(messages=self.messages)


# $ / 100만 토큰 (gemini.py 와 같은 값). 잎 이상 재확인의 비용 계산(ClaudeVerifier.PRICE)에 더해 쓴다
PRICE = dict(_g.PRICE)
