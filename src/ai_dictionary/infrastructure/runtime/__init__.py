"""Managed local-inference runtime (plan §10).

The sidecar serves on a UNIX domain socket — no TCP port is bound anywhere.
Process spawn and health probe are injectable so unit tests cover every state
transition without launching binaries or binding sockets.
"""

from ai_dictionary.infrastructure.runtime.managed_provider import ManagedProvider
from ai_dictionary.infrastructure.runtime.server_manager import (
    ServerManager,
    ServerProfile,
    ServerState,
    default_profile,
    default_socket_path,
)

__all__ = [
    "ManagedProvider",
    "ServerManager",
    "ServerProfile",
    "ServerState",
    "default_profile",
    "default_socket_path",
]
