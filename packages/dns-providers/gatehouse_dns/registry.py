from __future__ import annotations

from .base import ProviderError
from .cloudflare import CloudflareProvider
from .digitalocean import DigitalOceanProvider
from .namecheap import NamecheapProvider
from .porkbun import PorkbunProvider
from .route53 import Route53Provider


def get_provider(name, credential, *, transport=None):
    if name == 'cloudflare':
        return CloudflareProvider(credential, transport=transport)
    if name == 'porkbun':
        return PorkbunProvider(credential, transport=transport)
    if name == 'digitalocean':
        return DigitalOceanProvider(credential, transport=transport)
    if name == 'namecheap':
        return NamecheapProvider(credential, transport=transport)
    if name == 'route53':
        return Route53Provider(credential, transport=transport)
    raise ProviderError('provider not implemented yet')
