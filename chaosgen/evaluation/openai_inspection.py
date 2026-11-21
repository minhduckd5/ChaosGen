"""Run saved-capture inspection against an approved Chat Completions endpoint."""
from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import re
from pathlib import Path
from time import monotonic
import warnings

import httpx

from chaosgen.evaluation.telemetry_inspection import (
    MAX_INPUT_TOKENS, MAX_OUTPUT_TOKENS, MAX_RESPONSE_BYTES, inspect_saved_captures,
)


MODEL_SNAPSHOT = "gpt-4o-mini-2024-07-18"
FULL_RESERVATION_MODEL = "openclaw-full"
MESSAGE_FRAMING_TOKENS = 9  # Two message wrappers and the reply primer.
GATEWAY_FRAMING_RESERVE = 64
MAX_ENVELOPE_BYTES = 64 * 1024
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}")


def _encoding():
    import tiktoken

    return tiktoken.encoding_for_model(MODEL_SNAPSHOT)


class OpenAIInspectionTransport:
    """Validate the nominated snapshot's usage on every successful wire response."""

    def __init__(self, client: httpx.AsyncClient, base_url: str, api_key: str, model: str, *,
                 reserve_full_input: bool = False, combo_models: str = ""):
        url = httpx.URL(base_url)
        if (url.scheme != "https" or not url.host or url.userinfo or url.query or url.fragment
                or not url.path.rstrip("/").endswith("/v1")):
            raise ValueError("Inspection requires an HTTPS Chat Completions base URL ending in /v1")
        # MODIFIED: This gateway alias has no stable local tokenizer profile.
        if model.rsplit("/", 1)[-1] != MODEL_SNAPSHOT:
            if model != FULL_RESERVATION_MODEL or not reserve_full_input:
                raise ValueError(f"Inspection requires {MODEL_SNAPSHOT} or {FULL_RESERVATION_MODEL} with full reservation")
        if not api_key or not api_key.isascii() or any(c.isspace() for c in api_key):
            raise ValueError("An inspection credential is required")
        self._client = client
        self._url = url.copy_with(path=url.path.rstrip("/") + "/chat/completions")
        self._key = api_key
        self._model = model
        self._combo_members = frozenset()
        if model == FULL_RESERVATION_MODEL:
            self._combo_members = frozenset(item.strip() for item in combo_models.split(",") if item.strip())
            if any(not MODEL_ID.fullmatch(item) or api_key in item for item in self._combo_members):
                raise ValueError("Inspection combo contains an invalid model ID")
        self._response_models = {model} if model == FULL_RESERVATION_MODEL else {model, MODEL_SNAPSHOT}
        self._encoding = None if reserve_full_input else _encoding()
        self.receipts: list[dict] = []

    def _request_body(self, system: str, data: str, max_output_tokens: int) -> bytes:
        payload = {"model": self._model, "messages": [{"role": "system", "content": system},
                                                      {"role": "user", "content": data}],
                   "max_completion_tokens": max_output_tokens, "temperature": 0, "stream": False,
                   "response_format": {"type": "json_object"}}
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()

    # MODIFIED: Reserve the entire input ceiling for gateways that lack reliable preflight accounting.
    def count_input_tokens(self, system: str, data: str) -> int:
        if self._encoding is None:
            return max(MAX_INPUT_TOKENS, len(self._request_body(system, data, MAX_OUTPUT_TOKENS)))
        # The snapshot formula estimates chat framing. Reserve room for the gateway envelope.
        return MESSAGE_FRAMING_TOKENS + GATEWAY_FRAMING_RESERVE + sum(
            len(self._encoding.encode_ordinary(text)) for text in ("system", system, "user", data)
        )

    async def complete(self, system: str, data: str, *, max_output_tokens: int) -> str:
        reserved_input = self.count_input_tokens(system, data)
        if reserved_input > MAX_INPUT_TOKENS or not 0 < max_output_tokens <= MAX_OUTPUT_TOKENS:
            raise ValueError("Inspection request exceeds the local budget")
        receipt = {"requested_model": self._model,
                   "reserved_input_tokens": reserved_input, "requested_output_tokens": max_output_tokens,
                   "status": "request_failed"}
        self.receipts.append(receipt)
        started = monotonic()
        try:
            async with self._client.stream(
                "POST", self._url, follow_redirects=False,
                headers={"Authorization": f"Bearer {self._key}", "Accept-Encoding": "identity",
                         "Content-Type": "application/json"},
                content=self._request_body(system, data, max_output_tokens),
            ) as response:
                receipt["http_status"] = response.status_code
                if response.status_code != 200:
                    receipt["status"] = "http_error"
                    raise ValueError("Inspection completion failed")
                receipt["status"] = "invalid_response"
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise ValueError("Compressed inspection responses are unsupported")
                body = bytearray()
                async for chunk in response.aiter_raw(chunk_size=4096):
                    if len(body) + len(chunk) > MAX_ENVELOPE_BYTES:
                        receipt["status"] = "oversized_response"
                        raise ValueError("Inspection response exceeds the envelope limit")
                    body.extend(chunk)

            reply = json.loads(body)
            reported_model = reply.get("model")
            if (isinstance(reported_model, str) and MODEL_ID.fullmatch(reported_model)
                    and self._key not in reported_model
                    and not reported_model.lower().startswith(("sk-", "gsk-", "ghp_"))):
                receipt["reported_model"] = reported_model
            usage = reply["usage"]
            prompt, completion, total = (usage[key] for key in ("prompt_tokens", "completion_tokens", "total_tokens"))
            if (type(prompt) is not int or prompt <= 0 or type(completion) is not int or completion < 0
                    or type(total) is not int or total != prompt + completion):
                raise ValueError("Invalid inspection token usage")
            receipt.update(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total)
            if prompt > reserved_input or completion > max_output_tokens:
                receipt["status"] = "token_limit_mismatch"
                raise ValueError("Provider reported usage outside the inspection reservation")
            reported = receipt.get("reported_model")
            matched_member = None
            if reported in self._combo_members:
                matched_member = reported
            elif reported and reported not in self._response_models:
                # 9router can omit its provider alias from the response model.
                matches = [member for member in self._combo_members if member.partition("/")[2] == reported]
                if len(matches) == 1:
                    matched_member = matches[0]
            if matched_member:
                receipt["matched_combo_model"] = matched_member
            if reported not in self._response_models and not matched_member:
                receipt["status"] = "model_mismatch"
                raise ValueError("Provider did not report the nominated model")
            choice, = reply["choices"]
            content = choice["message"]["content"]
            if choice["finish_reason"] != "stop" or not isinstance(content, str):
                receipt["status"] = "incomplete_response"
                raise ValueError("Provider did not return a complete inspection response")
            if len(content.encode()) > MAX_RESPONSE_BYTES:
                receipt["status"] = "oversized_response"
                raise ValueError("Inspection content exceeds its response limit")
            receipt["status"] = "verified"
            return content
        except httpx.TimeoutException:
            receipt["status"] = "timeout"
            raise asyncio.TimeoutError from None
        except asyncio.CancelledError:
            receipt["status"] = "cancelled"
            raise
        finally:
            receipt["elapsed_ms"] = round((monotonic() - started) * 1000)


async def _run(args, key: str) -> dict:
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=20) as client:
        transport = OpenAIInspectionTransport(client, args.base_url, key, args.model,
                                             reserve_full_input=args.reserve_full_input,
                                             combo_models=os.environ.get("CHAOSGEN_INSPECTION_COMBO_MODELS", ""))
        result = await inspect_saved_captures(args.capture, transport, baseline=args.baseline)
        return {**result, "provider": {"model": args.model, "calls": transport.receipts,
                                       "input_reservation": "full" if args.reserve_full_input else "tokenizer"}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--capture", required=True, action="append", type=Path)
    parser.add_argument("--baseline", action="append", type=Path, default=[])
    parser.add_argument("--reserve-full-input", action="store_true",
                        help="Reserve the full input ceiling and cap the serialized request at 4 KiB")
    args = parser.parse_args()
    try:
        key = os.environ.get("CHAOSGEN_INSPECTION_API_KEY")
        if not key:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                key = getpass.getpass("Inspection credential: ")
        result = asyncio.run(_run(args, key))
    except (EOFError, getpass.GetPassWarning):
        parser.error("Set CHAOSGEN_INSPECTION_API_KEY through the runtime environment or use a private terminal")
    except ImportError:
        parser.error("Install ChaosGen with its inspection extra")
    except (OSError, ValueError, KeyError, TypeError, httpx.HTTPError):
        parser.error("Could not initialize inspection. Check the capture inputs, model profile and base URL")
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["status"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
