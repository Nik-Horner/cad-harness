"""Provider wire contracts using fake SDK clients; no CAD or network access."""
import copy
import base64
import io
import json
from types import SimpleNamespace

import pytest
from PIL import Image

from cadai.v11.providers import (
    AnthropicAdapter, OpenAIAdapter, decode_arguments, mcp_result_to_output,
    mcp_tools_to_anthropic, mcp_tools_to_openai, validate_mcp_tools,
)


_image_bytes = io.BytesIO()
Image.new("RGB", (2, 2), (40, 80, 120)).save(_image_bytes, format="PNG")
IMAGE_DATA = base64.b64encode(_image_bytes.getvalue()).decode("ascii")


class Response:
    def __init__(self, raw):
        self.raw = raw

    def model_dump(self, **kwargs):
        return copy.deepcopy(self.raw)


class FakeResponses:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.requests = []

    def create(self, **kwargs):
        self.requests.append(copy.deepcopy(kwargs))
        return Response(next(self.responses))


class FakeMessages(FakeResponses):
    def stream(self, **kwargs):
        self.requests.append(copy.deepcopy(kwargs))
        self.current = Response(next(self.responses))
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get_final_message(self):
        return self.current


def task(text="Build the declared part"):
    return {"role": "user", "content": [{"type": "input_text", "text": text}]}


def workflow(phase, names):
    return {'phase': phase, 'next_action': 'Follow the native queue', 'tools': names,
            'counts': {'missing': 1, 'contradicted': 0, 'unknown': 0}}


def workflow_tools():
    return [{'name': name, 'description': name, 'inputSchema': {'type': 'object', 'properties': {}}}
            for name in ('analyze', 'execute', 'render_view', 'publish_verification')]


def workflow_response(number, provider='anthropic'):
    if provider == 'openai':
        return {'id': f'resp-{number}', 'model': 'own-model', 'status': 'completed', 'usage': {},
                'output': [{'type': 'function_call', 'name': 'analyze', 'call_id': f'call-{number}',
                            'arguments': '{}', 'status': 'completed'}]}
    return {'id': f'resp-{number}', 'model': 'claude-opus-5-5', 'type': 'message', 'role': 'assistant',
            'usage': {'input_tokens': 1, 'output_tokens': 1}, 'stop_reason': 'tool_use',
            'content': [{'type': 'thinking', 'thinking': '', 'signature': f'signed-{number}'},
                        {'type': 'tool_use', 'name': 'analyze', 'id': f'call-{number}', 'input': {}}]}


def test_openai_native_phase_allowlist_retains_tools_effort_and_response_chain():
    client = FakeResponses([workflow_response(i, 'openai') for i in range(3)])
    adapter = OpenAIAdapter(SimpleNamespace(responses=client), 'own-model', 'max', 65536)
    tools = adapter.tools(workflow_tools())
    adapter.workflow = workflow('plan', ['analyze', 'publish_verification'])
    adapter.respond('unchanged policy', [task()], tools)
    adapter.workflow = workflow('repair', ['analyze', 'execute'])
    adapter.respond('unchanged policy', [output('call-0')], tools)
    adapter.respond('unchanged policy', [output('call-1')], tools)
    assert all(wire['tools'] == tools and wire['reasoning'] == {'effort':'max'}
               and wire['max_output_tokens'] == 65536 for wire in client.requests)
    assert [row['name'] for row in client.requests[0]['tool_choice']['tools']] == ['analyze', 'publish_verification']
    assert [row['name'] for row in client.requests[1]['tool_choice']['tools']] == ['analyze', 'execute']
    assert client.requests[1]['previous_response_id'] == 'resp-0'
    assert client.requests[2]['previous_response_id'] == 'resp-1'
    assert len(client.requests[2]['input']) == 1, 'Unchanged directions are not repeated'


@pytest.mark.parametrize('compact', [False, True])
def test_anthropic_phase_menu_changes_preserve_prefix_and_signed_turns(compact):
    raw = [workflow_response(0)]
    if compact:
        raw.append({'id':'summary-0', 'model':'claude-opus-5-5', 'type':'message', 'role':'assistant',
                    'stop_reason':'compaction', 'usage':{}, 'content':[
                        {'type':'compaction', 'content':'Own source plan remains pending', 'signature':'signed-summary'}]})
    raw.extend([workflow_response(1), workflow_response(2)])
    client = FakeMessages(raw)
    adapter = AnthropicAdapter(SimpleNamespace(messages=client, beta=SimpleNamespace(messages=client)),
                               'claude-opus-5-5', 'max', 65536)
    tools = adapter.tools(workflow_tools())
    adapter.workflow = workflow('plan', ['analyze', 'publish_verification'])
    adapter.respond('unchanged policy', [task()], tools)
    first_history = copy.deepcopy(adapter.messages)
    if compact:
        adapter.context_tokens = 450000
    adapter.workflow = workflow('repair', ['analyze', 'execute'])
    adapter.respond('unchanged policy', [output('call-0')], tools)
    adapter.respond('unchanged policy', [output('call-1')], tools)
    assert all(wire['tools'] == client.requests[0]['tools'] and wire['system'] == 'unchanged policy'
               and 'inline-tools-2026-09-15' in wire['extra_headers']['anthropic-beta']
               for wire in client.requests)
    turns = [wire for wire in client.requests if 'compaction' not in wire.get('extra_body',{})]
    assert all(wire['extra_body']['output_config']['effort'] == 'max' and wire['max_tokens'] == 65536 for wire in turns)
    if compact:
        assert client.requests[1]['messages'] == first_history[:-1]
        assert turns[1]['messages'][0]['content'][0]['signature'] == 'signed-summary'
        assert turns[1]['messages'][1] == first_history[-1]
    else:
        assert turns[1]['messages'][:len(first_history)] == first_history
    menu = turns[1]['messages'][-1]['content']
    assert turns[1]['messages'][-1]['role'] == 'system'
    assert any(b.get('type')=='tool_removal' and b['tool']['name']=='render_view' for b in menu) if compact else (
        any(b.get('type')=='tool_addition' and b['tool']['name']=='execute' for b in menu))
    assert turns[2]['messages'][-1]['role'] == 'user', 'Unchanged menu produces no extra system turn'


@pytest.mark.parametrize('provider', ['anthropic', 'openai'])
def test_invalid_phase_tool_menu_is_rejected_before_any_provider_dispatch(provider):
    client = FakeMessages([]) if provider == 'anthropic' else FakeResponses([])
    adapter = (AnthropicAdapter(SimpleNamespace(messages=client), 'claude-opus-5-5', 'max', 65536)
               if provider == 'anthropic' else OpenAIAdapter(SimpleNamespace(responses=client), 'own-model', 'max', 65536))
    adapter.workflow = workflow('plan', ['invented_tool'])
    with pytest.raises(ValueError, match='invalid tool menu'):
        adapter.respond('policy', [task()], adapter.tools(workflow_tools()))
    assert not client.requests


def test_older_anthropic_models_keep_plain_user_workflow_without_unsupported_beta():
    raw = workflow_response(0)
    raw['model'] = 'claude-sonnet-4-5'
    client = FakeMessages([raw])
    adapter = AnthropicAdapter(SimpleNamespace(messages=client), 'claude-sonnet-4-5', 'high', 65536)
    adapter.workflow = workflow('plan', ['analyze', 'publish_verification'])
    adapter.respond('policy', [task()], adapter.tools(workflow_tools()))
    assert 'extra_headers' not in client.requests[0]
    assert all(turn['role'] != 'system' for turn in client.requests[0]['messages'])
    assert 'CURRENT NATIVE WORKFLOW' in client.requests[0]['messages'][-1]['content'][-1]['text']


def test_empty_summary_fallback_receipt_covers_the_new_phase_menu_exactly(tmp_path):
    from cadai.v11.request_journal import RequestJournal, encoded
    from scripts.run_manifest_v11 import api_evidence
    import hashlib
    first, final = workflow_response(0), workflow_response(1)
    empty = {'id':'empty-summary', 'model':'claude-opus-5-5', 'type':'message', 'role':'assistant',
             'stop_reason':'max_tokens', 'content':[],
             'usage':{'iterations':[{'input_tokens':1,'output_tokens':1}]}}
    client = FakeMessages([first, empty, final])
    client.count_tokens = lambda **kwargs: SimpleNamespace(input_tokens=1000)
    adapter = AnthropicAdapter(SimpleNamespace(messages=client, beta=SimpleNamespace(messages=client)),
                               'claude-opus-5-5', 'max', 65536)
    adapter.request_journal = RequestJournal(tmp_path, 'anthropic')
    evidence = []
    adapter.on_compaction_response = lambda raw, request, elapsed: evidence.append({
        'provider':'anthropic', 'kind':'compaction', 'response':raw, 'request':request})
    adapter.on_compaction_fallback = lambda decision: evidence.append({
        'provider':'anthropic', 'kind':'compaction_kept_history', **decision})
    tools = adapter.tools(workflow_tools())
    adapter.workflow = workflow('plan', ['analyze', 'publish_verification'])
    adapter.respond('policy', [task()], tools)
    evidence.append({'provider':'anthropic','turn':1,'response':first,'request':adapter.last_request})
    adapter.context_tokens = 450000
    adapter.workflow = workflow('repair', ['analyze', 'execute'])
    adapter.respond('policy', [output('call-0')], tools)
    evidence.append({'provider':'anthropic','turn':2,'response':final,'request':adapter.last_request})
    evidence.append({'provider':'anthropic','kind':'driver_completed','status':{
        'turns':2,'models_observed':['claude-opus-5-5'],'provider_protocol_failure':None,'provider_refusal':None}})
    path = tmp_path / 'api.jsonl'
    path.write_text('\n'.join(json.dumps(row) for row in evidence)+'\n')
    kept = next(row for row in evidence if row.get('kind')=='compaction_kept_history')
    assert client.requests[-1]['messages'][-1]['role'] == 'system'
    assert kept['preserved_messages_sha256'] == hashlib.sha256(encoded(client.requests[-1]['messages'])).hexdigest()
    terminal, events, models = api_evidence(path, 'anthropic')
    assert not terminal and len(events) == 4 and models == ['claude-opus-5-5']
    kept['preserved_messages_sha256'] = '0'*64
    path.write_text('\n'.join(json.dumps(row) for row in evidence)+'\n')
    with pytest.raises(ValueError, match='changed preserved history'):
        api_evidence(path, 'anthropic')


def output(call_id, error=False):
    parts, _, _ = mcp_result_to_output({"isError": error, "content": [
        {"type": "text", "text": "a" * 30000},
        {"type": "image", "mimeType": "image/png", "data": IMAGE_DATA},
    ]}, "high")
    return {"type": "function_call_output", "call_id": call_id,
            "output": parts, "is_error": error}


def test_both_providers_receive_identical_unmodified_tool_schemas():
    raw = [{"name": "inspect_geometry", "description": "d" * 5000,
            "inputSchema": {"type": "object", "properties": {
                "offset": {"type": "integer"}, "kind": {"enum": ["faces", "edges"]}},
                "required": ["kind"], "additionalProperties": False}}]
    before = copy.deepcopy(raw)
    a, b = mcp_tools_to_openai(raw)[0], mcp_tools_to_anthropic(raw)[0]
    assert a["parameters"] == b["input_schema"] == before[0]["inputSchema"]
    assert a["name"] == b["name"]
    assert a["description"] == b["description"] == before[0]["description"]
    assert raw == before


def test_owned_tools_avoid_provider_rejected_root_schema_combinators():
    from scripts.harness_v11 import OURS
    for name, tool in OURS.items():
        assert not {"oneOf", "anyOf", "allOf"}.intersection(tool["schema"]), name


@pytest.mark.parametrize("combinator", ["oneOf", "anyOf", "allOf"])
def test_anthropic_rejects_root_combinators_in_any_exposed_tool(combinator):
    tools = [{"name": "working_tool", "inputSchema": {"type": "object"}},
             {"name": "upstream_tool", "inputSchema": {
                 "type": "object", combinator: [{"required": ["shape"]}]}}]
    before = copy.deepcopy(tools)
    with pytest.raises(ValueError, match="upstream_tool: Anthropic rejects root"):
        mcp_tools_to_anthropic(tools)
    assert tools == before


@pytest.mark.parametrize("convert", [mcp_tools_to_openai, mcp_tools_to_anthropic])
@pytest.mark.parametrize("schema", [None, [], {}, {"type": "array"}])
def test_provider_rejects_missing_or_non_object_root_without_silent_replacement(convert, schema):
    with pytest.raises(ValueError, match="broken_tool:.*type object"):
        convert([{"name": "broken_tool", "inputSchema": schema}])


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_provider_rejects_duplicate_names_before_schema_dispatch(provider):
    tool = {"name": "execute", "inputSchema": {"type": "object"}}
    with pytest.raises(ValueError, match="duplicate.*execute"):
        validate_mcp_tools([tool, copy.deepcopy(tool)], provider)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("name", [None, "", "bad name", "a" * 65])
def test_provider_rejects_invalid_tool_names(provider, name):
    with pytest.raises(ValueError, match="invalid provider tool name"):
        validate_mcp_tools([{"name": name, "inputSchema": {"type": "object"}}], provider)


def test_provider_validation_preserves_nested_schema_alternatives():
    tool = {"name": "record_requirement", "inputSchema": {
        "type": "object", "properties": {"sheet": {"oneOf": [
            {"type": "integer"}, {"type": "string", "enum": ["edit_instruction"]}]}}}}
    before = copy.deepcopy(tool)
    for provider in ("openai", "anthropic"):
        assert validate_mcp_tools([tool], provider) is None
    assert mcp_tools_to_anthropic([tool])[0]["input_schema"] == before["inputSchema"]
    assert mcp_tools_to_openai([tool])[0]["parameters"] == before["inputSchema"]
    assert tool == before


def test_openai_keeps_chain_instructions_images_and_full_error_results():
    client = FakeResponses([
        {"id": "r1", "model": "observed-openai-model", "status": "completed",
         "output": [{"type": "function_call", "name": "see_drawing",
                     "call_id": "c1", "arguments": "{}", "status": "completed"}]},
        {"id": "r2", "model": "observed-openai-model", "status": "completed", "output": []},
    ])
    adapter = OpenAIAdapter(SimpleNamespace(responses=client), "requested", "high", 65536)
    turn = adapter.respond("our system", [task()], [])
    assert turn.model == "observed-openai-model"
    assert turn.calls[0].call_id == "c1"
    assert decode_arguments(turn.calls[0].arguments) == {}
    pending = [output("c1", True), task("continue verification")]
    before = copy.deepcopy(pending)
    adapter.respond("our system", pending, [])
    wire = client.requests[1]
    assert wire["previous_response_id"] == "r1"
    assert wire["instructions"] == "our system"
    assert wire["reasoning"] == {"effort": "high"}
    assert wire["parallel_tool_calls"] is False
    result = wire["input"][0]
    assert "is_error" not in result
    assert result["output"][0]["text"] == "TOOL ERROR:"
    assert len(result["output"][1]["text"]) == 30000
    assert result["output"][2]["image_url"] == f"data:image/png;base64,{IMAGE_DATA}"
    assert pending == before


def test_anthropic_preserves_thinking_and_results_before_continuation_feedback():
    blocks = [{"type": "thinking", "thinking": "reasoning", "signature": "signed"},
              {"type": "redacted_thinking", "data": "opaque"},
              {"type": "tool_use", "id": "c1", "name": "see_drawing", "input": {}},
              {"type": "tool_use", "id": "c2", "name": "validate", "input": {}}]
    client = FakeMessages([
        {"id": "a1", "model": "observed-claude-model", "content": blocks, "stop_reason": "tool_use"},
        {"id": "a2", "model": "observed-claude-model", "content": [{"type": "text", "text": "done"}],
         "stop_reason": "end_turn"},
    ])
    adapter = AnthropicAdapter(SimpleNamespace(messages=client), "requested", "max", 65536)
    adapter.respond("our system", [task()], [])
    # Feedback can occur at an episode boundary with results still pending.
    turn = adapter.respond("our system", [output("c1", True), output("c2"), task("verify")], [])
    assert turn.model == "observed-claude-model"
    assert turn.texts == ["done"]
    wire = client.requests[1]
    assert wire["messages"][1] == {"role": "assistant", "content": blocks}
    assert wire["system"] == "our system"
    assert wire["extra_body"] == {"output_config": {"effort": "max"},
                                  "cache_control": {"type": "ephemeral", "ttl": "1h"}}
    assert wire["max_tokens"] == 65536
    result_blocks = wire["messages"][2]["content"]
    assert [b["type"] for b in result_blocks] == ["tool_result", "tool_result", "text"]
    assert [b["tool_use_id"] for b in result_blocks[:2]] == ["c1", "c2"]
    assert result_blocks[0]["is_error"] is True
    assert len(result_blocks[0]["content"][1]["text"]) == 30000
    assert result_blocks[0]["content"][2] == {"type": "image", "source": {
        "type": "base64", "media_type": "image/png", "data": IMAGE_DATA}}


@pytest.mark.parametrize("tool_count", [0, 1, 3])
def test_anthropic_caches_static_tools_and_history_without_mutating_inputs(tool_count):
    tools = mcp_tools_to_anthropic([
        {"name": f"tool_{i}", "description": "full description" * 1000,
         "inputSchema": {"type": "object", "properties": {"code": {"type": "string"}}}}
        for i in range(tool_count)])
    before = copy.deepcopy(tools)
    client = FakeMessages([
        {"id": f"a{i}", "model": "observed", "content": [{"type": "text", "text": "verify"}],
         "stop_reason": "end_turn"} for i in range(2)])
    adapter = AnthropicAdapter(SimpleNamespace(messages=client), "requested", "max", 65536)
    adapter.respond("fixture output path", [task()], tools)
    adapter.respond("fixture output path", [task("repair remaining requirements")], tools)
    for request in client.requests:
        assert request["extra_body"]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
        sent = copy.deepcopy(request["tools"])
        if sent:
            assert sent[-1].pop("cache_control") == {"type": "ephemeral", "ttl": "1h"}
        assert sent == before
        assert request["extra_body"]["output_config"] == {"effort": "max"}
    assert client.requests[1]["messages"][:1] == client.requests[0]["messages"]
    assert tools == before


@pytest.mark.parametrize("compact", [False, True, "empty"])
@pytest.mark.parametrize("guarded", [False, True])
@pytest.mark.parametrize("phase_menu", [False, True])
def test_installed_anthropic_sdk_serializes_the_complete_cached_request_offline(compact, guarded, phase_menu, tmp_path):
    import json
    anthropic = pytest.importorskip("anthropic")
    from anthropic import _base_client
    httpx = getattr(_base_client, "httpx2", None) or _base_client.httpx

    requests = []
    counts = []

    def respond(request):
        wire = json.loads(request.content)
        if request.url.path.endswith("/count_tokens"):
            counts.append(wire)
            return httpx.Response(200, headers={"content-type": "application/json"},
                                  json={"input_tokens": 1000})
        requests.append(wire)
        is_summary = "compaction" in wire
        if phase_menu:
            assert 'inline-tools-2026-09-15' in request.headers['anthropic-beta']
        if is_summary or wire["messages"][0]["content"][0].get("type") == "compaction":
            assert 'compact-2026-09-04' in request.headers["anthropic-beta"]
        events = [
            {"type": "message_start", "message": {
                "id": "msg_offline_" + str(len(requests)), "type": "message", "role": "assistant",
                "model": "claude-opus-5-5", "content": [], "stop_reason": None,
                "stop_sequence": None, "usage": {"input_tokens": 50, "output_tokens": 1}}},
            {"type": "content_block_start", "index": 0,
             "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "text_delta", "text": "checked"}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
             "usage": {"output_tokens": 2}},
            {"type": "message_stop"},
        ]
        if is_summary:
            events[1]["content_block"] = {"type": "compaction", "content": "Current CAD state",
                                          "signature": "exact-summary-signature"}
            events.pop(2)
            events[-2]["delta"]["stop_reason"] = "compaction"
            events[-2]["usage"]["iterations"] = [{"type": "compaction", "input_tokens": 100000,
                                                    "output_tokens": 500}]
            assert wire["output_config"] == {"effort": "medium"}
            if compact == "empty":
                events = [events[0], events[-2], events[-1]]
                events[-2]["delta"]["stop_reason"] = "max_tokens"
        body = "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    tools = mcp_tools_to_anthropic([{"name": "inspect_geometry", "description": "full text" * 1000,
        "inputSchema": {"type": "object", "properties": {
            "source": {"oneOf": [{"type": "string"}, {"type": "integer"}]}}}}])
    if phase_menu:
        tools.extend(mcp_tools_to_anthropic([{'name':'execute','inputSchema':{'type':'object','properties':{}}}]))
    before = copy.deepcopy(tools)
    with anthropic.Anthropic(api_key="offline-test-only", max_retries=0,
                              http_client=httpx.Client(transport=httpx.MockTransport(respond))) as client:
        adapter = AnthropicAdapter(client, "claude-opus-5-5", "max", 65536)
        if phase_menu:
            adapter.workflow = workflow('plan', ['inspect_geometry'])
        if compact == "empty":
            from cadai.v11.request_journal import RequestJournal
            adapter.request_journal = RequestJournal(tmp_path, "anthropic")
            adapter.on_compaction_fallback = lambda decision: None
        if guarded:
            from cadai.v11.spend import SpendGuard
            adapter.spend_guard = SpendGuard(18, "claude-opus-5-5", lambda event: None)
        pending = task("read every drawing detail")
        pending["content"].append({"type": "input_image", "image_url": f"data:image/png;base64,{IMAGE_DATA}"})
        turn = adapter.respond("complete system prompt", [pending], tools)
        if compact:
            adapter.context_tokens = adapter.compact_at_tokens
            if phase_menu:
                adapter.workflow = workflow('repair', ['execute'])
            adapter.respond("complete system prompt", [task("verify the same part")], tools)
    assert turn.id == "msg_offline_1" and turn.texts == ["checked"]
    assert len(requests) == (3 if compact else 1)
    expected_counts = (((5 if compact == "empty" else 4) if compact else 1) if guarded
                       else (1 if compact == "empty" else 0))
    assert len(counts) == expected_counts + int(phase_menu and compact == 'empty')
    if compact:
        assert requests[1]["compaction"]["type"] == "summarize"
        if compact == "empty":
            assert requests[2]["messages"][:len(requests[0]["messages"])] == requests[0]["messages"]
        else:
            assert requests[2]["messages"][0]["content"] == [{"type": "compaction", "content": "Current CAD state",
                                                           "signature": "exact-summary-signature"}]
    wire = requests[0]
    if phase_menu:
        assert wire['messages'][-1]['role'] == 'system'
        assert wire['messages'][-1]['content'][0] == {
            'type':'tool_removal','tool':{'type':'tool_reference','name':'execute'}}
        if compact:
            assert any(block.get('type') in ('tool_addition','tool_removal')
                       for block in requests[-1]['messages'][-1]['content'])
    assert wire["stream"] is True
    assert wire["output_config"] == {"effort": "max"}
    assert wire["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    assert wire["tools"][-1].pop("cache_control") == {"type": "ephemeral", "ttl": "1h"}
    assert wire["tools"] == tools == before
    assert wire["max_tokens"] == 65536
    assert wire["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}
    assert wire["system"] == "complete system prompt"
    assert wire["messages"][0]["content"][1] == {
        "type": "image", "source": {"type": "base64", "media_type": "image/png", "data": IMAGE_DATA}}


def test_anthropic_large_images_are_tiled_once_and_preserved_in_history():
    buffer = io.BytesIO()
    Image.new("RGB", (2001, 9), "white").save(buffer, format="PNG")
    data = base64.b64encode(buffer.getvalue()).decode("ascii")
    pending = task("read the labelled original-pixel tiles")
    pending["content"].append({"type": "input_image", "image_url": f"data:image/png;base64,{data}"})
    before = copy.deepcopy(pending)
    client = FakeMessages([
        {"id": f"a{i}", "model": "observed", "content": [{"type": "text", "text": "checked"}],
         "stop_reason": "end_turn"} for i in range(2)])
    adapter = AnthropicAdapter(SimpleNamespace(messages=client), "requested", "max", 65536)
    adapter.respond("system", [pending], [])
    sent = client.requests[0]["messages"][0]["content"]
    assert sum(block["type"] == "image" for block in sent) == 3
    assert "Original-pixel tile 2/2" in sent[-2]["text"]
    adapter.respond("system", [task("verify the same candidate")], [])
    assert client.requests[1]["messages"][:1] == client.requests[0]["messages"]
    assert pending == before


@pytest.mark.parametrize("ids", [[], ["wrong"], ["c1", "c1"]])
def test_anthropic_rejects_missing_mismatched_and_duplicate_tool_results(ids):
    client = FakeMessages([])
    adapter = AnthropicAdapter(SimpleNamespace(messages=client), "model", "high", 65536)
    adapter.awaiting = ["c1"]
    with pytest.raises(ValueError, match="every outstanding"):
        adapter.respond("system", [output(i) for i in ids] + [task()], [])
    assert client.requests == []


@pytest.mark.parametrize("arguments", ['{"code":', "null", "[]", "3", None])
def test_bad_arguments_cannot_become_an_empty_cad_call(arguments):
    with pytest.raises((ValueError, TypeError)):
        decode_arguments(arguments)


def test_truncated_anthropic_tool_turn_is_not_executable():
    client = FakeMessages([{"id": "a1", "content": [
        {"type": "tool_use", "id": "c1", "name": "execute", "input": {}}],
        "stop_reason": "max_tokens"}])
    adapter = AnthropicAdapter(SimpleNamespace(messages=client), "model", "high", 65536)
    with pytest.raises(RuntimeError, match="no CAD execution"):
        adapter.respond("system", [task()], [])
    assert adapter.messages == []


def test_truncated_openai_tool_call_is_not_executable():
    client = FakeResponses([{"id": "r1", "status": "incomplete", "output": [
        {"type": "function_call", "status": "incomplete", "call_id": "c1",
         "name": "execute", "arguments": '{"code":'}]}])
    adapter = OpenAIAdapter(SimpleNamespace(responses=client), "model", "high", 65536)
    with pytest.raises(RuntimeError, match="no CAD execution"):
        adapter.respond("system", [task()], [])
    assert adapter.previous_id is None


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("field,value", [("model", None), ("model", ""),
                                        ("id", None), ("id", " ")])
def test_observed_identity_cannot_be_filled_from_configuration(provider, field, value):
    raw = {"id": "response", "model": "observed", "status": "completed",
           "output": [], "content": [], "stop_reason": "end_turn"}
    raw[field] = value
    if provider == "openai":
        adapter = OpenAIAdapter(SimpleNamespace(responses=FakeResponses([raw])),
                                "requested", "high", 65536)
    else:
        adapter = AnthropicAdapter(SimpleNamespace(messages=FakeMessages([raw])),
                                   "requested", "high", 65536)
    with pytest.raises(RuntimeError, match="observed model"):
        adapter.respond("system", [task()], [])
    if provider == "openai":
        assert adapter.previous_id is None
    else:
        assert adapter.messages == []


@pytest.mark.parametrize("status", [None, "", "in_progress", "queued"])
def test_openai_missing_terminal_status_cannot_default_to_completed(status):
    raw = {"id": "response", "model": "observed", "status": status, "output": []}
    adapter = OpenAIAdapter(SimpleNamespace(responses=FakeResponses([raw])), "model", "high", 65536)
    with pytest.raises(RuntimeError, match="no CAD execution"):
        adapter.respond("system", [task()], [])
    assert adapter.previous_id is None


def test_openai_incomplete_turn_cannot_dispatch_even_a_completed_call():
    raw = {"id": "response", "model": "observed", "status": "incomplete", "output": [
        {"type": "function_call", "status": "completed", "call_id": "c1",
         "name": "execute", "arguments": "{}"}]}
    adapter = OpenAIAdapter(SimpleNamespace(responses=FakeResponses([raw])), "model", "high", 65536)
    with pytest.raises(RuntimeError, match="no CAD execution"):
        adapter.respond("system", [task()], [])
    assert adapter.previous_id is None


@pytest.mark.parametrize("stop_reason", [None, "", "tool_use"])
def test_anthropic_missing_stop_reason_or_empty_tool_turn_cannot_complete(stop_reason):
    raw = {"id": "response", "model": "observed", "stop_reason": stop_reason, "content": []}
    adapter = AnthropicAdapter(SimpleNamespace(messages=FakeMessages([raw])), "model", "high", 65536)
    with pytest.raises(RuntimeError, match="no CAD execution"):
        adapter.respond("system", [task()], [])
    assert adapter.messages == []


def test_installed_openai_sdk_serializes_stable_tools_and_native_menu_offline():
    from openai import OpenAI, _base_client
    httpx = getattr(_base_client, "httpx2", None) or _base_client.httpx
    requests = []

    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        index = len(requests) - 1
        raw = workflow_response(index, "openai")
        raw.update(object="response", created_at=0)
        return httpx.Response(200, headers={"content-type": "application/json"}, json=raw)

    with OpenAI(api_key="offline-only", max_retries=0, timeout=None,
                http_client=httpx.Client(transport=httpx.MockTransport(respond))) as client:
        adapter = OpenAIAdapter(client, "own-model", "max", 65536)
        tools = adapter.tools(workflow_tools())
        adapter.workflow = dict(workflow("plan", ["analyze", "publish_verification"]),
                                items={"missing": ["measurement:own-width"]})
        first = adapter.respond("unchanged source policy", [task()], tools)
        adapter.workflow = workflow("repair", ["analyze", "execute"])
        second = adapter.respond("unchanged source policy", [output("call-0")], tools)
    assert (first.id, second.id) == ("resp-0", "resp-1")
    assert len(requests) == 2
    assert all(request["tools"] == tools and request["reasoning"] == {"effort": "max"}
               and request["max_output_tokens"] == 65536 and request["parallel_tool_calls"] is False
               for request in requests)
    assert requests[1]["previous_response_id"] == "resp-0"
    assert requests[0]["tool_choice"] == {"type": "allowed_tools", "mode": "auto", "tools": [
        {"type": "function", "name": "analyze"}, {"type": "function", "name": "publish_verification"}]}
    assert requests[1]["input"][0]["call_id"] == "call-0"
    assert requests[1]["input"][0]["output"][-1]["type"] == "input_image"
