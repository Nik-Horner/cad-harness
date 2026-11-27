"""Native API adapters. CAD tools, prompts and verification live outside here."""

import copy
import json
import re
import time
from dataclasses import dataclass

from cadai.v10.anthropic_images import image_blocks
from cadai.v10.context import (COMPACT_AT_TOKENS, COMPACTION_BETA,
                              COMPACTION_INSTRUCTIONS, COMPACTION_EFFORT,
                              OPUS55_COMPACT_AT_TOKENS, OPUS55_CONTEXT_TOKENS,
                              conversation_tokens, summary_block)

WORKFLOW_BETA = "inline-tools-2026-09-15"


def workflow_instruction(workflow, tools):
    if workflow is None:
        return None
    offered = workflow.get("tools")
    declared = {tool["name"] for tool in tools}
    if (not isinstance(offered, list) or not offered or any(not isinstance(name, str) for name in offered)
            or len(offered) != len(set(offered)) or not set(offered) <= declared):
        raise ValueError("Native workflow offered an invalid tool menu; no paid request")
    return "CURRENT NATIVE WORKFLOW " + json.dumps(workflow, sort_keys=True) + (
        "\nUse the current offered actions. Prepare source data with analyze and publish_verification; "
        "use native tools for algebra rather than extended mental calculations. "
        "A source plan does not verify geometry. Only the current saved completion bar can finish the task.")


def valid_workflow_updates(messages, tools):
    declared = {tool['name'] for tool in tools}
    for message in messages:
        if (not isinstance(message, dict) or set(message) != {'role', 'content'}
                or message['role'] != 'system' or not isinstance(message['content'], list) or not message['content']):
            return False
        for block in message['content']:
            if not isinstance(block, dict):
                return False
            if block.get('type') == 'text':
                if set(block) != {'type', 'text'} or not isinstance(block['text'], str):
                    return False
            elif block.get('type') in ('tool_addition', 'tool_removal'):
                reference = block.get('tool')
                if (set(block) != {'type', 'tool'} or not isinstance(reference, dict)
                        or set(reference) != {'type', 'name'} or reference['type'] != 'tool_reference'
                        or reference['name'] not in declared):
                    return False
            else:
                return False
    return True


def validate_mcp_tools(tools, provider):
    """Reject an unusable complete tool surface before a provider request."""
    if provider not in ("openai", "anthropic"):
        raise ValueError(f"unknown provider: {provider}")
    names = set()
    for tool in tools:
        if not isinstance(tool, dict):
            raise ValueError("MCP tool must be an object")
        name = tool.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
            raise ValueError(f"invalid provider tool name: {name!r}")
        if name in names:
            raise ValueError(f"duplicate provider tool name: {name}")
        names.add(name)
        schema = tool.get("inputSchema")
        if not isinstance(schema, dict) or schema.get("type") != "object":
            raise ValueError(f"{name}: provider tool inputSchema must have type object")
        if provider == "anthropic":
            rejected = {"oneOf", "anyOf", "allOf"}.intersection(schema)
            if rejected:
                raise ValueError(f"{name}: Anthropic rejects root schema combinators: "
                                 + ", ".join(sorted(rejected)))


def mcp_tools_to_openai(tools):
    validate_mcp_tools(tools, "openai")
    return [{"type": "function", "name": t["name"],
             "description": t.get("description") or "",
             "parameters": t.get("inputSchema") or {"type": "object", "properties": {}},
             "strict": False} for t in tools]


def mcp_tools_to_anthropic(tools):
    validate_mcp_tools(tools, "anthropic")
    return [{"name": t["name"], "description": t.get("description") or "",
             "input_schema": t.get("inputSchema") or {"type": "object", "properties": {}}}
            for t in tools]


def mcp_result_to_output(result, detail):
    """Canonical text/image parts; both adapters preserve the complete payload."""
    parts, log_text, n_img = [], [], 0
    for block in result.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "image" and block.get("data"):
            mime = block.get("mimeType") or "image/png"
            parts.append({"type": "input_image",
                          "image_url": f"data:{mime};base64,{block['data']}",
                          "detail": detail})
            n_img += 1
            log_text.append(f"[image {mime} {len(block['data'])//1024}kB]")
        else:
            # Do not silently discard unfamiliar content (including resources).
            txt = (block.get("text") if isinstance(block, dict) else str(block))
            if txt is None:
                txt = json.dumps(block, ensure_ascii=False)
            parts.append({"type": "input_text", "text": str(txt)})
            log_text.append(str(txt))
    if not parts:
        parts = [{"type": "input_text", "text": "(no output)"}]
        log_text = ["(no output)"]
    if result.get("isError"):
        parts.insert(0, {"type": "input_text", "text": "TOOL ERROR:"})
    return parts, "\n".join(log_text), n_img


def anthropic_parts(parts):
    converted = []
    for part in parts:
        if part["type"] == "input_text":
            converted.append({"type": "text", "text": part["text"]})
        elif part["type"] == "input_image":
            header, data = part["image_url"].split(",", 1)
            if not header.startswith("data:") or not header.endswith(";base64"):
                raise ValueError("Anthropic image inputs must be base64 data URLs")
            converted.extend(image_blocks({"type": "image", "source": {
                "type": "base64", "media_type": header[5:-7], "data": data}}))
        else:
            raise ValueError(f"unsupported canonical content: {part['type']}")
    return converted


def decode_arguments(arguments):
    """Malformed arguments are a tool error, never an empty mutating call."""
    parsed = json.loads(arguments) if isinstance(arguments, str) else arguments
    if not isinstance(parsed, dict):
        raise ValueError("tool arguments must be a JSON object")
    return parsed


@dataclass
class ToolCall:
    call_id: str
    name: str
    arguments: object


@dataclass
class Turn:
    id: str
    model: str
    usage: dict
    calls: list
    texts: list
    status: str
    raw: dict


class ProviderResponseError(RuntimeError):
    """Keep a rejected native response available for the draw's audit log."""
    def __init__(self, reason, raw):
        super().__init__(reason)
        self.raw = copy.deepcopy(raw)


def _captured_response(raw, parse):
    try:
        return parse()
    except MemoryError:
        raise
    except Exception as exc:
        raise ProviderResponseError(str(exc), raw) from exc


def response_identity(raw):
    # Configuration is not evidence of which model actually served the request.
    if any(not isinstance(raw.get(key), str) or not raw[key].strip()
           for key in ("id", "model")):
        raise RuntimeError("provider response lacks its id or observed model; no CAD execution")
    return raw["id"], raw["model"]


def response_text(value):
    if not isinstance(value, str):
        raise RuntimeError("provider response has malformed assistant text; no CAD execution")
    return value


class OpenAIAdapter:
    def __init__(self, client, model, effort, max_output_tokens):
        self.client, self.model, self.effort = client, model, effort
        self.max_output_tokens = max_output_tokens
        self.previous_id = None
        self.request_journal = None
        self.last_request = None
        self.workflow = None
        self.workflow_instruction = None

    def tools(self, raw_tools):
        return mcp_tools_to_openai(raw_tools)

    def respond(self, prompt, pending, tools):
        self.last_request = None
        # is_error is canonical metadata, not a Responses API field.
        inputs = [{k: copy.deepcopy(v) for k, v in item.items() if k != "is_error"}
                  for item in pending]
        instruction = workflow_instruction(self.workflow, tools)
        if instruction is not None and instruction != self.workflow_instruction:
            inputs.append({"role": "user", "content": [{"type": "input_text", "text": instruction}]})
        kwargs = dict(model=self.model, instructions=prompt, input=inputs,
                      tools=tools, reasoning={"effort": self.effort},
                      max_output_tokens=self.max_output_tokens, parallel_tool_calls=False)
        if instruction is not None:
            kwargs["tool_choice"] = {"type": "allowed_tools", "mode": "auto",
                "tools": [{"type": "function", "name": name} for name in self.workflow["tools"]]}
        if self.previous_id:
            kwargs["previous_response_id"] = self.previous_id
        if self.request_journal is not None:
            self.last_request = self.request_journal.capture(kwargs)
        response = self.client.responses.create(**kwargs)
        raw = response.model_dump(mode="json", exclude_none=True)
        self.workflow_instruction = instruction
        return _captured_response(raw, lambda: self._parse(raw))

    def _parse(self, raw):
        refusals = [content.get("refusal") for item in raw.get("output", [])
                    if isinstance(item, dict) and item.get("type") == "message"
                    for content in item.get("content", [])
                    if isinstance(content, dict) and content.get("type") == "refusal"]
        if refusals:
            identity, model = response_identity(raw)
            self.previous_id = identity
            return Turn(identity, model, raw.get("usage", {}), [],
                        [text if isinstance(text, str) and text else "Provider refused the request"
                         for text in refusals], "refusal", raw)
        if raw.get("status") in ("failed", "cancelled"):
            raise RuntimeError(f"OpenAI response did not complete: {raw.get('error')}")
        calls, texts = [], []
        for item in raw.get("output", []):
            if item["type"] == "function_call":
                if item.get("status") == "incomplete":
                    raise RuntimeError("incomplete OpenAI tool call; no CAD execution")
                calls.append(ToolCall(item["call_id"], item["name"], item["arguments"]))
            elif item["type"] == "message":
                texts.extend(response_text(c["text"]) for c in item.get("content", [])
                             if c["type"] == "output_text")
        identity, model = response_identity(raw)
        status = raw.get("status")
        if status not in ("completed", "incomplete") or (calls and status != "completed"):
            raise RuntimeError("OpenAI response lacks a completed tool turn; no CAD execution")
        self.previous_id = identity
        return Turn(identity, model, raw.get("usage", {}), calls, texts, status, raw)


class AnthropicAdapter:
    def __init__(self, client, model, effort, max_output_tokens):
        self.client, self.model, self.effort = client, model, effort
        self.max_output_tokens = max_output_tokens
        self.messages = []
        self.awaiting = []
        self.request_journal = None
        self.last_request = None
        self.context_tokens = 0
        self.opus55 = bool(re.fullmatch(r"claude-opus-5-5(?:-\d{8})?", model))
        self.compact_at_tokens = OPUS55_COMPACT_AT_TOKENS if self.opus55 else COMPACT_AT_TOKENS
        self.context_reference = None
        self.on_compaction_response = None
        self.on_compaction_fallback = None
        self.compaction_ids = set()
        self.last_request_kind = "turn"
        self.last_request_completed = False
        self.prefix = None
        self.spend_guard = None
        self.workflow = None
        self.workflow_instruction = None
        self.workflow_offered = None
        self.workflow_inline = bool(re.fullmatch(
            r"claude-(?:opus-(?:5-5|4-8|5)|fable-(?:5-1|5)|mythos-(?:5-1|5)|sonnet-5-5)(?:-\d{8})?", model))
        self.pending_compaction_fallback = None

    def tools(self, raw_tools):
        return mcp_tools_to_anthropic(raw_tools)

    def respond(self, prompt, pending, tools):
        self.last_request = None
        self.last_request_kind = "turn"
        self.last_request_completed = False
        instruction = workflow_instruction(self.workflow, tools)
        # One user message: all tool results first, then verification feedback.
        results, content, ids = [], [], []
        for item in pending:
            if item.get("type") == "function_call_output":
                ids.append(item["call_id"])
                results.append({"type": "tool_result", "tool_use_id": item["call_id"],
                                "is_error": bool(item.get("is_error")),
                                "content": anthropic_parts(item["output"])})
            elif item.get("role") == "user":
                content.extend(anthropic_parts(item["content"]))
            else:
                raise ValueError("unsupported canonical conversation item")
        if len(ids) != len(set(ids)) or set(ids) != set(self.awaiting):
            raise ValueError("tool results must answer every outstanding Anthropic call exactly once")
        if not results and not content:
            raise ValueError("empty Anthropic user turn")
        if instruction is not None and not self.workflow_inline and instruction != self.workflow_instruction:
            content.append({"type": "text", "text": instruction})
        messages = self.messages + [{"role": "user", "content": results + content}]
        # Reuse static tools across fixtures and full history across CAD turns.
        # One-hour reads tolerate slow geometry without changing model content.
        cached_tools = copy.deepcopy(tools)
        if cached_tools:
            cached_tools[-1]["cache_control"] = {"type": "ephemeral", "ttl": "1h"}
        prefix = (prompt, cached_tools)
        if self.prefix is not None and prefix != self.prefix:
            raise ValueError("Anthropic system/tools changed within the same conversation")
        if self.context_reference is None:
            self.context_reference = copy.deepcopy(content)
        # Compact exactly the preceding request, retaining its assistant reply
        # and the new tool results unchanged. This preserves signed thinking
        # bindings and never sends an unanswered tool call to the summarizer.
        if self.context_tokens >= self.compact_at_tokens and len(self.messages) >= 2:
            compacted = self._compact(prompt, cached_tools, messages)
            if compacted is not messages:
                self.workflow_offered = None
                self.workflow_instruction = None
                if instruction is not None and not self.workflow_inline:
                    compacted[-1]["content"].append({"type": "text", "text": instruction})
            messages = compacted
        if instruction is not None and self.workflow_inline:
            declared = {tool["name"] for tool in tools}
            previous = self.workflow_offered if self.workflow_offered is not None else declared
            offered = set(self.workflow["tools"])
            changes = [{"type": kind, "tool": {"type": "tool_reference", "name": name}}
                       for kind, names in (("tool_removal", previous - offered),
                                           ("tool_addition", offered - previous)) for name in sorted(names)]
            if changes or instruction != self.workflow_instruction:
                messages.append({"role": "system", "content": [*changes, {"type": "text", "text": instruction}]})
        # Stream long reasoning turns, then retain the complete final message.
        # extra_body also works with SDKs predating the typed output_config field.
        kwargs = dict(
                model=self.model, system=prompt, messages=messages, tools=cached_tools,
                max_tokens=self.max_output_tokens,
                tool_choice={"type": "auto", "disable_parallel_tool_use": True},
                extra_body={"output_config": {"effort": self.effort},
                            "cache_control": {"type": "ephemeral", "ttl": "1h"}})
        headers = self._beta_headers(compaction=messages[0]["content"][0].get("type") == "compaction")
        if headers:
            kwargs["extra_headers"] = headers
        if self.pending_compaction_fallback is not None:
            from cadai.v10.request_journal import encoded
            import hashlib
            digest = hashlib.sha256(encoded(messages)).hexdigest()
            count = self.pending_compaction_fallback['input_tokens']
            if digest != self.pending_compaction_fallback['preserved_messages_sha256']:
                count = self.client.beta.messages.count_tokens(model=self.model, system=prompt,
                    tools=cached_tools, messages=messages, extra_headers=self._beta_headers(compaction=True)).input_tokens
            if (type(count) is not int or count < 0
                    or count + self.max_output_tokens + 32768 >= OPUS55_CONTEXT_TOKENS):
                raise RuntimeError("Missing summary and insufficient confirmed context headroom; history preserved")
            self.on_compaction_fallback(dict(self.pending_compaction_fallback, input_tokens=count,
                preserved_messages_sha256=digest))
            self.pending_compaction_fallback = None
        self.last_request_kind = "turn"
        self.last_request_completed = False
        if self.spend_guard is not None:
            self.last_request = None
            self.spend_guard.authorize(self.client, kwargs, "turn")
        if self.request_journal is not None:
            self.last_request = self.request_journal.capture(kwargs)
        with self.client.messages.stream(**kwargs) as stream:
            response = stream.get_final_message()
        raw = response.model_dump(mode="json", exclude_none=True)
        self.last_request_completed = True
        if self.spend_guard is not None:
            _captured_response(raw, lambda: self.spend_guard.settle(raw))
        self.prefix = copy.deepcopy(prefix)
        self.workflow_instruction = instruction
        self.workflow_offered = set(self.workflow["tools"]) if instruction is not None else None
        return _captured_response(raw, lambda: self._parse(raw, messages))

    def _beta_headers(self, *, compaction=False):
        betas = ([COMPACTION_BETA] if compaction else []) + ([WORKFLOW_BETA] if self.workflow is not None and self.workflow_inline else [])
        return {"anthropic-beta": ",".join(betas)} if betas else {}

    def _compact(self, prompt, tools, messages):
        prefix, kept = messages[:-2], copy.deepcopy(messages[-2:])
        if not prefix or prefix[-1]["role"] not in ("user", "system") or kept[0]["role"] != "assistant":
            raise RuntimeError("Unsafe compaction boundary; history preserved")
        kwargs = dict(model=self.model, system=prompt, messages=prefix, tools=tools,
                      max_tokens=self.max_output_tokens,
                      extra_headers=self._beta_headers(compaction=True),
                      extra_body={"compaction": {"type": "summarize",
                                                 "instructions": COMPACTION_INSTRUCTIONS},
                                  "output_config": {"effort": COMPACTION_EFFORT},
                                  "cache_control": {"type": "ephemeral", "ttl": "1h"}})
        self.last_request_kind = "compaction"
        if self.spend_guard is not None:
            self.last_request = None
            self.spend_guard.authorize(self.client, kwargs, "compaction")
        if self.request_journal is not None:
            self.last_request = self.request_journal.capture(kwargs)
        started = time.monotonic()
        with self.client.beta.messages.stream(**kwargs) as stream:
            response = stream.get_final_message()
        raw = response.model_dump(mode="json", exclude_none=True)
        self.last_request_completed = True
        # Archive billed failures too, before any response validation or swap.
        if self.on_compaction_response is not None:
            self.on_compaction_response(raw, self.last_request, time.monotonic() - started)
        if self.spend_guard is not None:
            self.spend_guard.settle(raw)
        identity, model = response_identity(raw)
        if not re.fullmatch(re.escape(self.model) + r"(?:-\d{8})?", model):
            raise RuntimeError("Compaction model differs from the conversation; history preserved")
        if identity in self.compaction_ids:
            raise RuntimeError("Replayed compaction response; history preserved")
        self.compaction_ids.add(identity)
        try:
            block = summary_block(raw)
        except RuntimeError:
            # Only a known, billed empty truncation can continue. No retry,
            # history replacement or native tool replay is involved.
            if not (self.opus55 and raw.get("type") == "message"
                    and raw.get("role") == "assistant"
                    and raw.get("stop_reason") == "max_tokens" and raw.get("content") == []
                    and self.request_journal is not None and self.on_compaction_fallback is not None):
                raise
            count = self.client.beta.messages.count_tokens(model=self.model, system=prompt,
                tools=tools, messages=messages,
                extra_headers=self._beta_headers(compaction=True)).input_tokens
            if (type(count) is not int or count < 0
                    or count + self.max_output_tokens + 32768 >= OPUS55_CONTEXT_TOKENS):
                raise RuntimeError("Missing summary and insufficient confirmed context headroom; history preserved")
            from cadai.v10.request_journal import encoded
            import hashlib
            self.pending_compaction_fallback = {"response_id": identity, "input_tokens": count,
                "context_limit": OPUS55_CONTEXT_TOKENS,
                "max_output_tokens": self.max_output_tokens,
                "preserved_messages_sha256": hashlib.sha256(encoded(messages)).hexdigest()}
            self.compact_at_tokens = min(OPUS55_CONTEXT_TOKENS - self.max_output_tokens - 32768,
                                         max(self.context_tokens, count) + 100000)
            return messages
        kept[-1]["content"].extend([
            {"type": "text", "text": "Context refreshed on the same live CAD worker. "
             "The following is the original request for reference; do not repeat completed "
             "initialization or replay CAD operations. Original drawings remain available "
             "through see_drawing. Re-read source ledgers and completion_status before "
             "using the summary's verification claims."},
            *copy.deepcopy(self.context_reference or [])])
        return [{"role": "assistant", "content": [block]}, *kept]

    def _parse(self, raw, messages):
        blocks = raw.get("content", [])
        if raw.get("stop_reason") == "refusal":
            identity, model = response_identity(raw)
            texts = [block["text"] for block in blocks if isinstance(block, dict)
                     and block.get("type") == "text" and isinstance(block.get("text"), str)]
            self.messages = messages + [{"role": "assistant", "content": copy.deepcopy(blocks)}]
            self.awaiting = []
            return Turn(identity, model, raw.get("usage", {}), [],
                        texts or ["Provider refused the request"], "refusal", raw)
        calls = [ToolCall(b["id"], b["name"], b["input"])
                 for b in blocks if b["type"] == "tool_use"]
        if calls and raw.get("stop_reason") != "tool_use":
            raise RuntimeError("incomplete Anthropic tool turn; no CAD execution")
        identity, model = response_identity(raw)
        stop_reason = raw.get("stop_reason")
        if not isinstance(stop_reason, str) or not stop_reason:
            raise RuntimeError("Anthropic response lacks a stop reason; no CAD execution")
        if stop_reason not in ("end_turn", "max_tokens", "stop_sequence", "tool_use"):
            raise RuntimeError(f"Unsupported Anthropic stop reason {stop_reason!r}; "
                               "the draw remains incomplete; no CAD execution")
        if stop_reason == "tool_use" and not calls:
            raise RuntimeError("Anthropic tool turn has no tool calls; no CAD execution")
        texts = [response_text(b["text"]) for b in blocks if b["type"] == "text"]
        # Preserve thinking signatures and redacted thinking blocks verbatim.
        self.messages = messages + [{"role": "assistant", "content": copy.deepcopy(blocks)}]
        self.awaiting = [c.call_id for c in calls]
        self.context_tokens = conversation_tokens(raw.get("usage", {}))
        return Turn(identity, model, raw.get("usage", {}),
                    calls, texts,
                    "incomplete" if stop_reason == "max_tokens" else stop_reason,
                    raw)


def make_adapter(provider, model, effort, max_output_tokens):
    # Import only the selected SDK; neither provider is needed to import tests.
    if provider == "openai":
        from openai import OpenAI
        return OpenAIAdapter(OpenAI(timeout=None, max_retries=0), model, effort,
                             max_output_tokens)
    if provider == "anthropic":
        from anthropic import Anthropic
        return AnthropicAdapter(Anthropic(timeout=None, max_retries=0), model, effort,
                                max_output_tokens)
    raise ValueError(f"unknown provider: {provider}")
