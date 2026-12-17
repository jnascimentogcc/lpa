"""Provision local secrets once, without printing or replacing existing keys."""

import os
import secrets
from pathlib import Path

from dotenv import dotenv_values

from i18n import cli_language, language, t


def provision(path):
    existing = dotenv_values(path, interpolate=False)
    names = ("LPA_API_KEY", "LPA_APPROVAL_KEY", "LPA_WEBHOOK_SECRET")
    missing = [k for k in names if k not in existing and k not in os.environ]
    if missing:
        with path.open("a", encoding="utf-8") as file:
            file.write("\n# LPA 1.5\n")
            for name in missing:
                file.write(f"{name}={secrets.token_urlsafe(32)}\n")
    return missing


if __name__ == "__main__":
    language.set(cli_language())
    created = provision(Path(__file__).with_name(".env"))
    print(
        t("Chaves criadas no .env" if created else "Configuração existente preservada.")
    )
    for key in created:
        print(key)
