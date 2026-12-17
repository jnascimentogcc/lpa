import pytest

import validation


@pytest.fixture(autouse=True)
def isolate_integration_settings(monkeypatch):
    # Never send test events to an operator's configured endpoint.
    for key in (
        "LPA_API_KEY",
        "LPA_APPROVAL_KEY",
        "LPA_WEBHOOK_URL",
        "LPA_WEBHOOK_SECRET",
    ):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def offline_validator(request, monkeypatch):
    """Simulated validation for existing offline browser tests only."""
    if request.node.name.startswith("test_real"):
        return

    async def infer(goal):
        return "O registo foi confirmado pela página."

    async def assess(payload):
        text = payload["page"]["text"]
        proof = next(
            (
                x
                for x in (
                    "Registo simulado com sucesso",
                    "Simulated registration successful",
                    "Cliente guardado",
                    "Guardado",
                )
                if x in text
            ),
            None,
        )
        return validation.Assessment(
            status="met" if proof else "unmet",
            evidence=[proof] if proof else [],
            explanation=proof or "Falta confirmação.",
        )

    monkeypatch.setattr(validation, "infer", infer)
    monkeypatch.setattr(validation, "assess", assess)
