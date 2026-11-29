"""
Pluggable Movie Provider Adapter Package for MeoPhim.
Automatically registers all built-in provider adapters in `ProviderAdapterRegistry`.
"""

from core.providers.base import (
    BaseProviderAdapter,
    ManualProviderAdapter,
    NormalizedEpisode,
    NormalizedMovie,
    ProviderAdapterRegistry,
    ProviderCapabilities,
    ProviderError,
    ProviderPageItem,
    ProviderPageResult,
    ProviderSSRFError,
    build_node_allowed_hosts,
    normalized_episodes_to_groups,
    sanitize_media_url,
)
from core.providers.generic_json import GenericJsonAdapter, extract_json_path
from core.providers.kkphim import KKPhimV3Adapter
from core.providers.nguonc import NguonCAdapter
from core.providers.ophim import OPhimV1Adapter

# Register all built-in adapters once at package import
ProviderAdapterRegistry.register(KKPhimV3Adapter())
ProviderAdapterRegistry.register(OPhimV1Adapter())
ProviderAdapterRegistry.register(NguonCAdapter())
ProviderAdapterRegistry.register(GenericJsonAdapter())
ProviderAdapterRegistry.register(ManualProviderAdapter())

__all__ = [
    'BaseProviderAdapter',
    'GenericJsonAdapter',
    'KKPhimV3Adapter',
    'ManualProviderAdapter',
    'NguonCAdapter',
    'NormalizedEpisode',
    'NormalizedMovie',
    'OPhimV1Adapter',
    'ProviderAdapterRegistry',
    'ProviderCapabilities',
    'ProviderError',
    'ProviderPageItem',
    'ProviderPageResult',
    'ProviderSSRFError',
    'build_node_allowed_hosts',
    'extract_json_path',
    'normalized_episodes_to_groups',
    'sanitize_media_url',
]
