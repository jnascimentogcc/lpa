"""Locale selection and presentation of LPA-owned text."""

import json
import os
from contextvars import ContextVar
from pathlib import Path

from starlette.requests import HTTPConnection

language = ContextVar("language", default="en")
ENGLISH = json.loads(
    Path(__file__).with_name("english.json").read_text(encoding="utf-8")
)


def cli_language():
    return "pt-PT" if os.getenv("LPA_CLI_LANGUAGE") == "pt-PT" else "en"


def preferred_language(connection: HTTPConnection):
    if "x-api-key" in connection.headers:
        tag = connection.headers.get("accept-language", "").split(",")[0].split(";")[0]
        return "pt-PT" if tag.strip().lower() in {"pt", "pt-pt"} else "en"
    return "pt-PT" if connection.cookies.get("lpa_language") == "pt-PT" else "en"


def t(source: str) -> str:
    if language.get() == "pt-PT":
        return source
    if source in ENGLISH:
        return ENGLISH[source]
    for prefix in (
        "Faltam parâmetros: ",
        "Valor de parâmetro inválido: ",
        "Já existe o bloqueio #",
        "Autorizar pedido ",
        "Aprovação automática por exceção #",
        "Falha na execução (",
        "Falha de rede no Chromium (",
        "Falha na API da OpenAI (",
        "Exceção #",
    ):
        if source.startswith(prefix):
            rest = source[len(prefix) :]
            for suffix in (
                " guardada para as próximas execuções.",
                "). Verifica a ligação, a chave, o modelo e a quota.",
            ):
                if rest.endswith(suffix):
                    rest = rest[: -len(suffix)] + ENGLISH[suffix]
            return ENGLISH[prefix] + rest
    return source


def localized_prompt(prompt):
    target = "Portuguese (Portugal)" if language.get() == "pt-PT" else "English"
    return (
        f"Write all user-facing text in {target}. Preserve literal page text, "
        "parameter names, evidence quotes and user-provided values.\n" + prompt
    )


def run_view(data):
    """Render a snapshot without changing persisted events or approval inputs."""
    if language.get() == "pt-PT":
        return data
    result = dict(data)
    events = []
    for item in data.get("events", []):
        message, separator, label = item["text"].partition(" · ")
        events.append({**item, "text": t(message) + separator + label})
    result["events"] = events
    pending = data.get("pending")
    if pending:
        view = result["pending"] = dict(pending)
        if "exception_reason" in pending:
            view["exception_reason"] = t(pending["exception_reason"])
        if (
            pending.get("mode") in {"manual", "network"}
            or pending.get("action") == "Abrir endereço de gravação"
        ):
            view["action"] = t(pending["action"])
        if pending.get("mode") == "network":
            view["fields"] = [
                {**field, "label": t("Corpo")}
                if field["label"] == "Corpo" and "SHA-256" in str(field.get("value"))
                else field
                for field in pending["fields"]
            ]
    return result
