"""Real installed SDK faults must not replay an unresolved paid request."""
import importlib

import pytest

from cadai.v10.providers import make_adapter


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
@pytest.mark.parametrize("failure", ["overloaded", "rate_limit", "read_timeout"])
def test_unresolved_provider_request_is_sent_once(provider, failure, monkeypatch):
    sdk = pytest.importorskip(provider)
    base = importlib.import_module(provider + "._base_client")
    httpx = getattr(base, "httpx2", None) or base.httpx
    requests = []

    def fail(request):
        requests.append(request)
        assert request.extensions["timeout"]["read"] is None
        if failure == "read_timeout":
            raise httpx.ReadTimeout("own simulated interrupted stream", request=request)
        return httpx.Response(429 if failure == "rate_limit" else 500,
                              json={"error": {"message": "own simulated external failure",
                                              "type": "api_error"}})

    constructor_name = "Anthropic" if provider == "anthropic" else "OpenAI"
    constructor = getattr(sdk, constructor_name)
    http_client = httpx.Client(transport=httpx.MockTransport(fail))
    monkeypatch.setattr(sdk, constructor_name,
        lambda **kwargs: constructor(api_key="offline-test-only", http_client=http_client, **kwargs))
    adapter = make_adapter(provider, "own-model", "max", 65536)
    try:
        with pytest.raises(sdk.APIError):
            adapter.respond("Own authored system", [{"role": "user", "content": [
                {"type": "input_text", "text": "Build the own authored test part"}]}], [])
        assert len(requests) == 1
        if provider == "anthropic":
            assert adapter.messages == [] and adapter.awaiting == []
        else:
            assert adapter.previous_id is None
    finally:
        adapter.client.close()
