"""Cliente HTTP asíncrono para la API REST de Alegra (Colombia)."""

from __future__ import annotations

import base64
import logging
from typing import Any

import httpx

from app.config import Settings, get_settings
from app.security import redact_secrets

logger = logging.getLogger(__name__)


class AlegraError(Exception):
    def __init__(self, message: str, status_code: int | None = None, payload: Any = None):
        super().__init__(redact_secrets(message))
        self.status_code = status_code
        # No guardar payloads crudos que puedan filtrarse a logs/respuestas
        self.payload = None


class AlegraClient:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        if not self.settings.alegra_configured:
            raise AlegraError(
                "Alegra no está configurado. Define ALEGRA_EMAIL y ALEGRA_TOKEN."
            )
        raw = f"{self.settings.alegra_email}:{self.settings.alegra_token_value()}"
        token = base64.b64encode(raw.encode()).decode()
        self._headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Basic {token}",
        }
        self._base = self.settings.alegra_api_base_url.rstrip("/")

    def __repr__(self) -> str:
        return "AlegraClient(credentials=[REDACTED])"

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> Any:
        url = f"{self._base}/{path.lstrip('/')}"
        async with httpx.AsyncClient(timeout=45.0) as client:
            response = await client.request(
                method, url, headers=self._headers, params=params, json=json
            )
        if response.status_code == 429:
            raise AlegraError(
                "Límite de requests de Alegra alcanzado (429). Espera un momento e intenta de nuevo.",
                status_code=429,
            )
        if response.status_code >= 400:
            try:
                payload = response.json()
            except Exception:
                payload = None
            if isinstance(payload, dict):
                message = str(payload.get("message") or payload.get("code") or "Error de Alegra")
            else:
                message = "Error de Alegra"
            raise AlegraError(redact_secrets(message), status_code=response.status_code)
        if response.status_code == 204 or not response.content:
            return None
        return response.json()

    async def get(self, path: str, **params: Any) -> Any:
        clean = {k: v for k, v in params.items() if v is not None}
        return await self._request("GET", path, params=clean)

    async def post(self, path: str, body: dict[str, Any]) -> Any:
        return await self._request("POST", path, json=body)

    async def put(self, path: str, body: dict[str, Any]) -> Any:
        return await self._request("PUT", path, json=body)

    async def delete(self, path: str) -> Any:
        return await self._request("DELETE", path)

    async def get_company(self) -> Any:
        return await self.get("company")

    async def list_invoices(
        self,
        *,
        start: int = 0,
        limit: int = 30,
        status: str | None = None,
        client_id: str | int | None = None,
        date_after: str | None = None,
        date_before: str | None = None,
        order_field: str = "date",
        order_direction: str = "DESC",
        metadata: bool = False,
    ) -> Any:
        return await self.get(
            "invoices",
            start=start,
            limit=min(limit, 30),
            status=status,
            client_id=client_id,
            date_after=date_after,
            date_before=date_before,
            order_field=order_field,
            order_direction=order_direction,
            metadata="true" if metadata else None,
        )

    async def get_invoice(self, invoice_id: str | int) -> Any:
        return await self.get(f"invoices/{invoice_id}")

    async def create_invoice(self, body: dict[str, Any]) -> Any:
        return await self.post("invoices", body)

    async def list_payments(
        self,
        *,
        start: int = 0,
        limit: int = 30,
        type_: str | None = None,
        client_id: str | int | None = None,
    ) -> Any:
        return await self.get(
            "payments",
            start=start,
            limit=min(limit, 30),
            type=type_,
            client_id=client_id,
        )

    async def create_payment(self, body: dict[str, Any]) -> Any:
        return await self.post("payments", body)

    async def list_contacts(
        self,
        *,
        start: int = 0,
        limit: int = 30,
        query: str | None = None,
        identification: str | None = None,
        type_: str | None = None,
    ) -> Any:
        return await self.get(
            "contacts",
            start=start,
            limit=min(limit, 30),
            query=query,
            identification=identification,
            type=type_,
        )

    async def get_contact(self, contact_id: str | int) -> Any:
        return await self.get(f"contacts/{contact_id}")

    async def list_items(
        self,
        *,
        start: int = 0,
        limit: int = 30,
        query: str | None = None,
    ) -> Any:
        return await self.get(
            "items",
            start=start,
            limit=min(limit, 30),
            query=query,
        )

    async def get_item(self, item_id: str | int) -> Any:
        return await self.get(f"items/{item_id}", fields="inventory")

    async def list_bills(
        self,
        *,
        start: int = 0,
        limit: int = 30,
        status: str | None = None,
    ) -> Any:
        return await self.get(
            "bills",
            start=start,
            limit=min(limit, 30),
            status=status,
        )

    async def list_bank_accounts(self) -> Any:
        return await self.get("bank-accounts")
