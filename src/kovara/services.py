"""Thread-safe cache of the services shared by the MCP server and the Web UI."""

from __future__ import annotations

import threading
from dataclasses import dataclass

from kovara.config import KovaraConfig
from kovara.graph import KnowledgeGraph
from kovara.index import SearchIndex
from kovara.usage import UsageLog
from kovara.vault import Vault
from kovara.voting import VoteStore


@dataclass(frozen=True, slots=True)
class Services:
    config: KovaraConfig
    vault: Vault
    index: SearchIndex
    graph: KnowledgeGraph
    votes: VoteStore
    usage: UsageLog

    @classmethod
    def build(cls, config: KovaraConfig) -> Services:
        vault = Vault(config)
        index = SearchIndex(vault, config)
        return cls(config, vault, index, KnowledgeGraph(index), VoteStore(vault, index), UsageLog(config))


class ServiceCache:
    """Builds services once and again only when the resolved configuration changes."""

    def __init__(self, config: KovaraConfig | None = None) -> None:
        self._fixed_config = config
        self._lock = threading.Lock()
        self._services: Services | None = None

    def get(self) -> Services:
        config = self._fixed_config or KovaraConfig.load()
        with self._lock:
            if self._services is None or self._services.config != config:
                self._services = Services.build(config)
            return self._services
