"""Client HTTP de l'API MediMaint."""
from __future__ import annotations

import httpx

from medimaint.config import get_settings


class ApiError(RuntimeError):
    pass


def call(method: str, path: str, token: str | None = None, raw: bool = False, **kwargs):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        response = httpx.request(method, get_settings().api_url + path, headers=headers, timeout=180, **kwargs)
    except httpx.TimeoutException as exc:
        raise ApiError("La réponse prend trop de temps. Réessayez dans un instant.") from exc
    except httpx.HTTPError as exc:
        raise ApiError("L'API est injoignable. Vérifiez qu'elle est démarrée.") from exc
    if response.is_error:
        try:
            detail = response.json()["detail"]
        except (ValueError, KeyError):
            detail = f"Erreur {response.status_code}"
        raise ApiError(detail if isinstance(detail, str) else "Demande invalide.")
    return response.content if raw else response.json()
