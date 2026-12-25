"""Managed local-inference runtime (plan §10) + pinned artifact manifest (§13).

The sidecar serves on a UNIX domain socket — no TCP port is bound anywhere.
Process spawn and health probe are injectable so unit tests cover every state
transition without launching binaries or binding sockets. The manifest module
is the single source of truth for pinned model artifacts (revision, size,
SHA-256, license) shared by the app, the download CLI and release packaging;
the downloader/model-management modules implement §13 verify-before-activate
distribution with progress and cancellation.
"""

from ai_dictionary.infrastructure.runtime.downloader import ModelDownloader
from ai_dictionary.infrastructure.runtime.managed_provider import ManagedProvider
from ai_dictionary.infrastructure.runtime.manifest import (
    BUNDLE_PROFILE_ID,
    PROFILES,
    ArtifactState,
    ArtifactStatus,
    ModelProfile,
    artifact_status,
    bundle_profile,
    get_profile,
    is_verified,
    mark_verified,
    sha256_of,
    verified_marker_path,
    verify,
)
from ai_dictionary.infrastructure.runtime.model_management import ModelManagement
from ai_dictionary.infrastructure.runtime.server_manager import (
    ServerManager,
    ServerProfile,
    ServerState,
    default_profile,
    default_socket_path,
)

__all__ = [
    "BUNDLE_PROFILE_ID",
    "PROFILES",
    "ArtifactState",
    "ArtifactStatus",
    "ManagedProvider",
    "ModelDownloader",
    "ModelManagement",
    "ModelProfile",
    "ServerManager",
    "ServerProfile",
    "ServerState",
    "artifact_status",
    "bundle_profile",
    "default_profile",
    "default_socket_path",
    "get_profile",
    "is_verified",
    "mark_verified",
    "sha256_of",
    "verified_marker_path",
    "verify",
]
