"""Authentication and parameter expansion for the local LPA service."""

import hashlib
import hmac
import os
import re
import secrets
import time

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from i18n import t

COOKIE = "lpa_panel"
SESSION_SECONDS = 8 * 3600
VARIABLE = re.compile(r"{{\s*([a-zA-Z_][a-zA-Z_0-9]{0,63})\s*}}")


class Access:
    def __init__(self):
        self.runner = os.getenv("LPA_API_KEY", "")
        self.approver = os.getenv("LPA_APPROVAL_KEY", "")
        self.enabled = bool(self.runner or self.approver)
        if self.enabled and (
            self.runner == self.approver
            or any(
                len(key) < 32
                or not key.isascii()
                or not key.isprintable()
                or key.strip() != key
                for key in (self.runner, self.approver)
            )
        ):
            raise ValueError(
                t(
                    "Define LPA_API_KEY e LPA_APPROVAL_KEY distintas, com pelo menos 32 caracteres ASCII cada."
                )
            )
        self.secret = secrets.token_bytes(32)

    def role(self, key):
        if not self.enabled or not key or not key.isascii():
            return None
        if secrets.compare_digest(key, self.runner):
            return "runner"
        if secrets.compare_digest(key, self.approver):
            return "approver"
        return None

    def sign(self, value):
        return hmac.new(self.secret, value.encode(), hashlib.sha256).hexdigest()

    def issue(self):
        expiry = str(int(time.time()) + SESSION_SECONDS)
        return expiry + "." + self.sign(expiry)

    def panel(self, request):
        if not self.enabled:
            return True
        expiry, _, signature = request.cookies.get(COOKIE, "").partition(".")
        return (
            len(expiry) <= 12
            and expiry.isascii()
            and expiry.isdigit()
            and signature.isascii()
            and secrets.compare_digest(signature, self.sign(expiry))
            and int(expiry) > time.time()
        )


class Execute(BaseModel):
    model_config = ConfigDict(extra="forbid")
    parameters: dict[str, str | int | float | bool] = Field(
        default_factory=dict, max_length=64
    )
    capture: bool = True


def render(goal, criterion, parameters):
    texts = [goal, criterion or ""]
    names = set()
    for text in texts:
        names.update(VARIABLE.findall(text))
        rest = VARIABLE.sub("", text)
        if "{{" in rest or "}}" in rest:
            raise HTTPException(422, "Variável inválida. Usa {{nome_do_parametro}}.")
    missing = names - parameters.keys()
    if missing:
        raise HTTPException(422, "Faltam parâmetros: " + ", ".join(sorted(missing)))
    if parameters.keys() - names:
        raise HTTPException(422, "Foram enviados parâmetros que a ação não utiliza.")
    values = {}
    for name, value in parameters.items():
        text = str(value).strip()
        if (
            not text
            or len(text) > 1000
            or not text.isprintable()
            or "{{" in text
            or "}}" in text
        ):
            raise HTTPException(422, "Valor de parâmetro inválido: " + name)
        values[name] = text
    filled = [VARIABLE.sub(lambda m: values[m[1]], text) for text in texts]
    if len(filled[0]) > 3000 or len(filled[1]) > 2000:
        raise HTTPException(
            422, "A substituição excede o limite das instruções ou do critério."
        )
    return filled
