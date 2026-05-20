"""Secure execution of registered tools over HTTP.

The executor is the only component that talks to downstream tools. It owns
auth delegation (injecting stored or caller-supplied credentials), enforces the
per-tool timeout, and maps every transport-level failure onto a structured
:class:`GatewayError` so failures never leak as raw stack traces.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx

from .errors import (
    ExecutionError,
    ExecutionTimeoutError,
    UpstreamError,
    ValidationError,
)
from .models import AuthMode, ToolSpec
from .registry import SecretStore


@dataclass
class ExecutionOutcome:
    """The successful result of a tool invocation."""

    output: Any
    status_code: int
    latency_ms: float


class ToolExecutor:
    """Executes tools and normalizes their results and failures."""

    def __init__(self, client: httpx.AsyncClient, secrets: SecretStore) -> None:
        self._client = client
        self._secrets = secrets

    def _build_headers(
        self, spec: ToolSpec, passthrough_credential: str | None
    ) -> dict[str, str]:
        binding = spec.http
        headers = dict(binding.headers)
        headers.setdefault("Accept", "application/json")

        if spec.auth_mode is AuthMode.DELEGATED:
            credential = self._secrets.get(spec.name)
            if credential is None:
                raise ExecutionError(
                    f"tool '{spec.name}' needs a delegated credential that is not configured",
                    details={"tool": spec.name},
                )
            headers[binding.auth_header] = binding.auth_value_template.format(
                credential=credential
            )
        elif spec.auth_mode is AuthMode.PASSTHROUGH:
            if not passthrough_credential:
                raise ValidationError(
                    f"tool '{spec.name}' requires a 'passthrough_credential'",
                    details={"tool": spec.name},
                )
            headers[binding.auth_header] = binding.auth_value_template.format(
                credential=passthrough_credential
            )

        return headers

    async def execute(
        self,
        spec: ToolSpec,
        arguments: dict[str, Any],
        *,
        passthrough_credential: str | None = None,
    ) -> ExecutionOutcome:
        binding = spec.http
        headers = self._build_headers(spec, passthrough_credential)

        request_kwargs: dict[str, Any] = {
            "headers": headers,
            "timeout": binding.timeout_seconds,
        }
        if binding.method == "GET":
            request_kwargs["params"] = {k: str(v) for k, v in arguments.items()}
        else:
            request_kwargs["json"] = arguments

        started = time.perf_counter()
        try:
            response = await self._client.request(
                binding.method, binding.url, **request_kwargs
            )
        except httpx.TimeoutException as exc:
            raise ExecutionTimeoutError(
                f"tool '{spec.name}' timed out after {binding.timeout_seconds}s",
                details={"tool": spec.name},
            ) from exc
        except httpx.HTTPError as exc:
            raise UpstreamError(
                f"could not reach tool '{spec.name}'",
                details={"tool": spec.name, "reason": str(exc)},
            ) from exc

        latency_ms = round((time.perf_counter() - started) * 1000, 2)

        try:
            payload: Any = response.json()
        except ValueError:
            payload = response.text

        if response.status_code >= 400:
            raise UpstreamError(
                f"tool '{spec.name}' returned HTTP {response.status_code}",
                details={
                    "tool": spec.name,
                    "status_code": response.status_code,
                    "body": payload,
                },
            )

        return ExecutionOutcome(
            output=payload, status_code=response.status_code, latency_ms=latency_ms
        )
