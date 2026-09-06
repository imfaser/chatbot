"""Phoenix 链路追踪后端: 将 OpenInference span 上报到 Phoenix."""

from __future__ import annotations

from typing import cast

from core.schema import Phoenix
from openinference.instrumentation.pydantic_ai import OpenInferenceSpanProcessor
from phoenix.otel import TracerProvider, register

from telemetry.backends.base import TelemetryBackend


class PhoenixBackend(TelemetryBackend):
    """Phoenix 后端: 按 Phoenix 配置启动 OpenTelemetry 追踪并上报 PydanticAI 的 span.

    Args:
        config (Phoenix): Phoenix 上报配置(项目名, 协议, endpoint, 鉴权, 批处理开关).
    """

    def __init__(self, config: Phoenix) -> None:
        self._config = config
        self._provider: TracerProvider | None = None

    def bootstrap(self) -> None:
        """启动追踪: 建立上报链路并注册为全局 tracer."""
        provider = cast(
            TracerProvider,
            register(
                project_name=self._config.project_name,
                protocol=self._config.protocol.value,
                endpoint=self._config.endpoint,
                api_key=self._config.api_key,
                headers=self._config.headers,
                batch=self._config.batch,
                verbose=False,
            ),
        )
        provider.add_span_processor(
            OpenInferenceSpanProcessor(),
            replace_default_processor=False,
        )
        self._provider = provider

    def shutdown(self) -> None:
        """停止追踪, flush 尚未上报的 span."""
        if self._provider is not None:
            self._provider.shutdown()
            self._provider = None
