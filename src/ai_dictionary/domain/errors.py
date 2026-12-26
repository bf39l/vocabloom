"""Specific operational exceptions for the domain and application layers.

Callers must be able to distinguish cancellation, unavailability, timeouts and
invalid model output without string matching (plan §6).
"""


class AiDictionaryError(Exception):
    """Base class for all AI Dictionary errors."""


class InvalidQueryError(AiDictionaryError):
    """The user query is empty or otherwise unusable before any lookup starts."""


class ResultConsistencyError(AiDictionaryError):
    """An assembled LookupResult violates domain invariants (plan §6 semantic checks)."""


class ProviderError(AiDictionaryError):
    """Base class for inference/retrieval provider failures."""


class InferenceUnavailableError(ProviderError):
    """The local inference runtime is not installed, started or healthy."""


class InferenceTimeoutError(ProviderError):
    """Generation exceeded its wall-clock budget."""


class LookupCancelledError(AiDictionaryError):
    """A lookup was cancelled by the user or superseded by a newer request."""


class RetrievalUnavailableError(AiDictionaryError):
    """Online evidence retrieval failed, timed out, or was rejected (§8).

    Callers show verified local data and explain that online evidence was
    unavailable — never invent a reference to fill the gap.
    """


class ModelDownloadError(AiDictionaryError):
    """Network/IO failure while fetching a pinned model artifact (§10)."""


class ModelVerificationError(AiDictionaryError):
    """A downloaded artifact failed size/SHA-256 verification — never activated."""


class InvalidModelOutputError(ProviderError):
    """Model output failed schema validation or post-validation semantic checks.

    Never silently accept invalid model output (plan §9); this error forces an
    honest partial/not-found outcome instead.
    """


class CredentialsStoreError(AiDictionaryError):
    """The user credential store is unreadable or corrupt (ADR-0001).

    Raised instead of silently discarding stored API keys — the user must be
    told their credentials could not be read.
    """
