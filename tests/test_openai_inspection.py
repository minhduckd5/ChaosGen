import asyncio
import json

import httpx
import pytest

from chaosgen.evaluation import openai_inspection as adapter
from chaosgen.evaluation.telemetry_inspection import inspect_saved_captures
from tests.test_telemetry_evidence import write_capture


ROUTE = "synthetic/" + adapter.MODEL_SNAPSHOT
BASE = "https://example.invalid/v1"


def reply(*, model=adapter.MODEL_SNAPSHOT, prompt=42, completion=15, content=None, finish="stop"):
    if content is None:
        content = json.dumps({"action": "assess", "assessment": "expected",
                              "citations": ["memory_working_set@4140"]})
    return {"model": model, "usage": {"prompt_tokens": prompt, "completion_tokens": completion,
                                       "total_tokens": prompt + completion},
            "choices": [{"finish_reason": finish, "message": {"content": content}}]}


@pytest.fixture(autouse=True)
def isolated_tokenizer(monkeypatch):
    class FakeEncoding:
        @staticmethod
        def encode_ordinary(text):
            return text.split()

    monkeypatch.setattr(adapter, "_encoding", FakeEncoding)


def run_inspection(path, handler, *, baseline=(), reserve_full_input=False, model=ROUTE, combo_models=""):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False) as client:
            transport = adapter.OpenAIInspectionTransport(client, BASE, "synthetic-key", model,
                                                          reserve_full_input=reserve_full_input,
                                                          combo_models=combo_models)
            report = await inspect_saved_captures([path], transport, baseline=baseline)
            return report, transport.receipts

    return asyncio.run(run())


@pytest.mark.parametrize(("reported_model", "status", "matched"), [
    ("openclaw-full", "verified", None), ("example/approved", "verified", "example/approved"),
    ("approved", "verified", "example/approved"), ("backup", "model_mismatch", None),
    (adapter.MODEL_SNAPSHOT, "model_mismatch", None), ("synthetic-key", "model_mismatch", None),
])
def test_openclaw_accepts_only_verified_identities_with_full_reservation(tmp_path, reported_model, status, matched):
    path = write_capture(tmp_path / "source.json", 3960, 5, services=("adservice",))

    def handler(request):
        assert json.loads(request.content)["model"] == "openclaw-full"
        payload = reply(model=reported_model, prompt=3513,
                        content='{"action":"assess","assessment":"insufficient_evidence","citations":[]}')
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(payload).encode()))

    report, receipts = run_inspection(path, handler, reserve_full_input=True, model="openclaw-full",
                                      combo_models="example/approved, example/backup, other/backup")
    assert report["usage"]["reserved_tokens"] == 4608
    receipt, = receipts
    assert receipt["status"] == status and receipt["requested_model"] == "openclaw-full"
    assert receipt.get("reported_model") == (None if reported_model == "synthetic-key" else reported_model)
    assert receipt.get("matched_combo_model") == matched


def test_openclaw_requires_full_reservation_and_https():
    with pytest.raises(ValueError, match="full reservation"):
        adapter.OpenAIInspectionTransport(None, BASE, "synthetic-key", "openclaw-full")
    with pytest.raises(ValueError, match="HTTPS"):
        adapter.OpenAIInspectionTransport(None, BASE.replace("https:", "http:"), "synthetic-key", "openclaw-full",
                                          reserve_full_input=True)


def test_provider_cap_and_usage_receipt(tmp_path):
    path = write_capture(tmp_path / "source.json", 3960, 4, peak_ticks=[4140], services=("adservice",))
    baseline = write_capture(tmp_path / "baseline.json", 360, 60, peak_ticks=range(420, 3961, 60),
                             services=("adservice",))

    def handler(request):
        assert str(request.url) == BASE + "/chat/completions"
        assert request.headers["Authorization"] == "Bearer synthetic-key"
        data = json.loads(request.content)
        assert data["model"] == ROUTE and data["max_completion_tokens"] == 512
        assert data["response_format"] == {"type": "json_object"}
        assert "synthetic-key" not in request.content.decode()
        answer = reply(content='{"action":"assess","assessment":"unusual","citations":["memory_working_set@4020"]}')
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(answer).encode()))

    report, receipts = run_inspection(path, handler, baseline=[baseline])
    assert report["status"] == "complete"
    assert report["services"][0]["evidence"][0]["value"] == 110
    receipt, = receipts
    assert receipt["status"] == "verified" and receipt["total_tokens"] == 57
    assert report["usage"]["reserved_tokens"] == receipt["reserved_input_tokens"] + 512


@pytest.mark.parametrize(("answer", "expected_receipt", "service_status"), [
    (reply(prompt=3513), "token_limit_mismatch", "provider_error"),
    (reply(completion=513), "token_limit_mismatch", "provider_error"),
    (reply(model="other"), "model_mismatch", "provider_error"),
    ({"choices": []}, "invalid_response", "provider_error"),
    (reply(finish="length"), "incomplete_response", "provider_error"),
    (reply(content="x" * 9000), "oversized_response", "provider_error"),
    (reply(content="x" * adapter.MAX_ENVELOPE_BYTES), "oversized_response", "provider_error"),
    (reply(content='{"action":"assess","assessment":"unusual","citations":["unknown"]}'),
     "verified", "invalid_output"),
])
def test_inspection_rejects_wrong_or_oversized_provider_results(tmp_path, answer, expected_receipt, service_status):
    path = write_capture(tmp_path / "source.json", 3960, 4, services=("adservice",))

    def handler(request):
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(answer).encode()))

    report, receipts = run_inspection(path, handler)
    assert report["status"] == "partial" and report["services"][0]["status"] == service_status
    assert [receipt["status"] for receipt in receipts] == [expected_receipt]


@pytest.mark.parametrize(("mode", "expected", "service_status"), [
    ("redirect", "http_error", "provider_error"),
    ("unavailable", "http_error", "provider_error"),
    ("timeout", "timeout", "inspection_timeout"),
])
def test_provider_error_does_not_retry_or_follow_redirects(tmp_path, mode, expected, service_status):
    path = write_capture(tmp_path / "source.json", 3960, 4)
    calls = []

    def handler(request):
        calls.append(request.url)
        if mode == "redirect":
            return httpx.Response(302, headers={"location": "https://other.invalid/"})
        if mode == "unavailable":
            return httpx.Response(503, text="upstream unavailable")
        raise httpx.ReadTimeout("test timeout")

    report, receipts = run_inspection(path, handler)
    assert [str(url) for url in calls] == [BASE + "/chat/completions"]
    assert [receipt["status"] for receipt in receipts] == [expected]
    assert [service["status"] for service in report["services"]] == [service_status] * 2


@pytest.mark.parametrize(("full_reservation", "assessed"), [(True, 7), (False, 12)])
def test_twelve_service_coverage_reports_budget_limited_services(tmp_path, full_reservation, assessed):
    services = tuple(f"service-{i:02d}" for i in range(12))
    path = write_capture(tmp_path / "source.json", 3960, 5, services=services)

    def handler(request):
        assert len(request.content) <= 4096
        answer = reply(prompt=3513 if full_reservation else 42, completion=23,
                       content='{"action":"assess","assessment":"insufficient_evidence","citations":[]}')
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(answer).encode()))

    report, receipts = run_inspection(path, handler, reserve_full_input=full_reservation)
    assert len(receipts) == assessed
    if full_reservation:
        assert report["usage"]["reserved_tokens"] == 7 * (4096 + 512)
    assert all(call["status"] == "verified" for call in receipts)
    assert tuple(service["service"] for service in report["services"]) == services
    assert [service["status"] for service in report["services"]] == (
        ["assessed"] * assessed + ["inspection_budget"] * (len(services) - assessed)
    )


def test_full_reservation_rejects_excess_reported_input(tmp_path):
    path = write_capture(tmp_path / "source.json", 3960, 5, services=("adservice",))

    def handler(request):
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(reply(prompt=4097)).encode()))

    report, receipts = run_inspection(path, handler, reserve_full_input=True)
    assert report["services"][0]["status"] == "provider_error"
    assert receipts[0]["status"] == "token_limit_mismatch"


def test_full_reservation_rejects_large_wire_body_before_transport():
    def handler(request):
        pytest.fail("oversized request reached the transport")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            transport = adapter.OpenAIInspectionTransport(client, BASE, "synthetic-key", ROUTE,
                                                          reserve_full_input=True)
            with pytest.raises(ValueError, match="local budget"):
                await transport.complete("instructions", "x" * 4096, max_output_tokens=512)
            assert transport.receipts == []

    asyncio.run(run())
