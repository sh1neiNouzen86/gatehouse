from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod

import httpx

from gatehouse_shared.models import DNSRecord, Zone


class ProviderError(Exception):
    pass


class DNSProvider(ABC):
    def __init__(self, credential, transport=None):
        self._credential = credential
        self._transport = transport

    async def _request_json(self, method, url, headers=None, json=None):
        for attempt in range(2):
            async with httpx.AsyncClient(transport=self._transport, timeout=30.0) as client:
                try:
                    resp = await client.request(method, url, headers=headers, json=json)
                except httpx.HTTPError as exc:
                    raise ProviderError('request failed: ' + type(exc).__name__) from exc
            if resp.status_code == 429 and attempt == 0:
                try:
                    delay = float(resp.headers.get('Retry-After', '0') or 0)
                except ValueError:
                    delay = 0.0
                await asyncio.sleep(min(max(delay, 0.0), 5.0))
                continue
            if resp.status_code >= 400:
                raise ProviderError('request to ' + url + ' failed with status ' + str(resp.status_code))
            try:
                data = resp.json()
            except ValueError:
                raise ProviderError('invalid JSON response from ' + url) from None
            if not isinstance(data, dict):
                raise ProviderError('invalid JSON response from ' + url)
            return data
        raise ProviderError('request failed after retry')

    @abstractmethod
    async def validate_credentials(self) -> bool:
        raise NotImplementedError

    @abstractmethod
    async def list_zones(self) -> list[Zone]:
        raise NotImplementedError

    @abstractmethod
    async def list_records(self, zone_id) -> list[DNSRecord]:
        raise NotImplementedError

    @abstractmethod
    async def create_record(self, zone_id, record) -> DNSRecord:
        raise NotImplementedError

    @abstractmethod
    async def update_record(self, zone_id, record_id, record) -> DNSRecord:
        raise NotImplementedError

    @abstractmethod
    async def delete_record(self, zone_id, record_id) -> None:
        raise NotImplementedError

    @abstractmethod
    async def verify_record(self, zone_id, record) -> bool:
        raise NotImplementedError
