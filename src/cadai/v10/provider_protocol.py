"""Refuse malformed or replayed provider evidence before any CAD dispatch.

These checks establish protocol identity, not CAD correctness or source coverage.
The caller saves the raw response before validation and stops on a refusal.
"""
import json


MAX_ID_LENGTH = 4096


class ProtocolError(RuntimeError):
    pass


def _identity(value, label):
    if (not isinstance(value, str) or not 0 < len(value) <= MAX_ID_LENGTH
            or any(character.isspace() or ord(character) < 32 or ord(character) == 127
                   for character in value)):
        raise ProtocolError("Provider " + label + " is missing or malformed; no CAD execution.")
    return value


def _wire(value):
    try:
        return json.dumps(value, allow_nan=False, ensure_ascii=False,
                          sort_keys=True, separators=(",", ":"))
    except (ValueError, TypeError, OverflowError, RecursionError) as exc:
        raise ProtocolError("Provider tool arguments are not JSON evidence; no CAD execution.") from exc


def _inventory(raw, provider):
    key, call_type = ("output", "function_call") if provider == "openai" else ("content", "tool_use")
    blocks = raw.get(key)
    if not isinstance(blocks, list) or any(not isinstance(block, dict) for block in blocks):
        raise ProtocolError("Provider response has a malformed call inventory; no CAD execution.")
    calls = []
    for block in blocks:
        if not isinstance(block.get("type"), str) or not block["type"]:
            raise ProtocolError("Provider response has a malformed content block; no CAD execution.")
        if block["type"] != call_type:
            continue
        identity = _identity(block.get("call_id" if provider == "openai" else "id"), "call id")
        name = _identity(block.get("name"), "tool name")
        argument_key = "arguments" if provider == "openai" else "input"
        if argument_key not in block:
            raise ProtocolError("Provider call has no arguments; no CAD execution.")
        arguments = block[argument_key]
        if (provider == "openai" and not isinstance(arguments, str)
                or provider == "anthropic" and not isinstance(arguments, dict)):
            raise ProtocolError("Provider call arguments have a malformed wire type; no CAD execution.")
        calls.append((identity, name, _wire(arguments)))
    return calls


class TurnIdentityGuard:
    """One guard per draw; validate the entire turn before committing identities."""

    def __init__(self):
        self._provider = None
        self._response_ids = set()
        self._call_ids = set()

    def _provider_identity(self, provider):
        if provider not in ("openai", "anthropic") or self._provider not in (None, provider):
            raise ProtocolError("Provider identity changed or is unsupported; no CAD execution.")

    def _commit(self, identity, calls, provider):
        if identity in self._response_ids:
            raise ProtocolError("Provider response id was already seen in this draw; no CAD execution.")
        identities = [call[0] for call in calls]
        if len(identities) != len(set(identities)):
            raise ProtocolError("Provider repeated a call id in one turn; no CAD execution.")
        if self._call_ids.intersection(identities):
            raise ProtocolError("Provider call id was already seen in this draw; no CAD execution.")
        # An invalid later call must not permit an earlier call or consume IDs.
        self._provider = provider
        self._response_ids.add(identity)
        self._call_ids.update(identities)

    def validate_native(self, raw, provider):
        """Check saved native identities without parsing through a provider adapter.

        Use one guard per transcript. The consumer separately checks provider
        response types/statuses and rejects native_refusal before trusting a stop.
        """
        self._provider_identity(provider)
        if not isinstance(raw, dict):
            raise ProtocolError("Provider native response is malformed; no CAD execution.")
        identity = _identity(raw.get("id"), "response id")
        _identity(raw.get("model"), "observed model")
        self._commit(identity, _inventory(raw, provider), provider)

    def validate(self, turn, provider):
        self._provider_identity(provider)
        identity = _identity(getattr(turn, "id", None), "response id")
        model = _identity(getattr(turn, "model", None), "observed model")
        raw = getattr(turn, "raw", None)
        if not isinstance(raw, dict) or raw.get("id") != identity or raw.get("model") != model:
            raise ProtocolError("Provider raw and parsed response identities disagree; no CAD execution.")
        if identity in self._response_ids:
            raise ProtocolError("Provider response id was already seen in this draw; no CAD execution.")
        expected = _inventory(raw, provider)
        parsed = getattr(turn, "calls", None)
        if not isinstance(parsed, list):
            raise ProtocolError("Provider parsed call inventory is malformed; no CAD execution.")
        actual = [(_identity(getattr(call, "call_id", None), "call id"),
                   _identity(getattr(call, "name", None), "tool name"),
                   _wire(getattr(call, "arguments", None))) for call in parsed]
        if expected != actual:
            raise ProtocolError("Provider raw and parsed call inventories disagree; no CAD execution.")
        self._commit(identity, actual, provider)


def structured_refusal(turn, provider):
    """Recognize provider refusal fields only; ordinary assistant prose is data."""
    return native_refusal(getattr(turn, "raw", None), provider)


def native_refusal(raw, provider):
    """The same refusal contract for saved native evidence, without adapter state."""
    if not isinstance(raw, dict):
        return None
    if provider == "anthropic" and raw.get("stop_reason") == "refusal":
        return "Anthropic explicitly refused this request; the draw remains incomplete."
    if provider == "openai":
        blocks = raw.get("output")
        if isinstance(blocks, list):
            for block in blocks:
                if not isinstance(block, dict) or block.get("type") != "message":
                    continue
                content = block.get("content")
                if isinstance(content, list) and any(isinstance(item, dict)
                        and item.get("type") == "refusal" for item in content):
                    return "OpenAI explicitly refused this request; the draw remains incomplete."
    return None
