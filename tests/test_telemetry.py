"""Testes do telemetry.py (instrumentação OpenTelemetry por worker do gunicorn)."""
import importlib
import logging
import sys

import pytest


@pytest.fixture
def telemetry(monkeypatch):
    """Importa uma cópia nova do módulo, sem estado global de outros testes."""
    monkeypatch.delenv("OTEL_SDK_DISABLED", raising=False)
    sys.modules.pop("telemetry", None)
    module = importlib.import_module("telemetry")
    yield module
    module.shutdown_telemetry()
    sys.modules.pop("telemetry", None)


def test_does_nothing_without_otlp_endpoint(telemetry, monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)

    telemetry.setup_telemetry()
    telemetry.attach_log_handler()

    assert telemetry._tracer_provider is None
    assert telemetry._logger_provider is None


def test_does_nothing_when_sdk_disabled(telemetry, monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:1")
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")

    telemetry.setup_telemetry()

    assert telemetry._tracer_provider is None


def test_initializes_providers_and_instruments_flask(telemetry, monkeypatch):
    # Porta 1 recusa conexão na hora: nenhum dado sai da máquina.
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:1")
    monkeypatch.setenv("OTEL_SERVICE_NAME", "test-service")
    from opentelemetry.instrumentation.flask import FlaskInstrumentor

    telemetry.setup_telemetry()
    try:
        assert telemetry._tracer_provider is not None
        assert telemetry._meter_provider is not None
        attrs = telemetry._tracer_provider.resource.attributes
        assert attrs["service.name"] == "test-service"
        assert "service.instance.id" in attrs
        assert FlaskInstrumentor().is_instrumented_by_opentelemetry

        # Idempotente: um segundo setup no mesmo worker não recria nada.
        provider = telemetry._tracer_provider
        telemetry.setup_telemetry()
        assert telemetry._tracer_provider is provider

        telemetry.attach_log_handler()
        root_handlers = [type(h).__name__ for h in logging.getLogger().handlers]
        assert "LoggingHandler" in root_handlers
    finally:
        for h in list(logging.getLogger().handlers):
            if type(h).__name__ == "LoggingHandler":
                logging.getLogger().removeHandler(h)
        for h in list(logging.getLogger("gunicorn.error").handlers):
            logging.getLogger("gunicorn.error").removeHandler(h)
        FlaskInstrumentor().uninstrument()
