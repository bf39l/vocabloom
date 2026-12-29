package domain

import "errors"

// Sentinel errors mirroring the Python domain error hierarchy. Callers use
// errors.Is / errors.As to branch on failure class without string matching.
var (
	// ErrInvalidQuery marks input rejected before any model call (empty after
	// normalization, unsupported direction, oversize text).
	ErrInvalidQuery = errors.New("invalid query")
	// ErrProvider marks inference-runtime failures; §12 forbids caching these.
	ErrProvider = errors.New("provider error")
	// ErrInvalidModelOutput marks model JSON that fails schema validation; the
	// payload is never presented as a result.
	ErrInvalidModelOutput = errors.New("invalid model output")
	// ErrCredentialsStore marks an unreadable/corrupt credential store; the app
	// must surface it instead of silently discarding user credentials (ADR-0001).
	ErrCredentialsStore = errors.New("credentials store error")
	// ErrModelDownload marks network/IO/cancellation failures while fetching a
	// pinned artifact (§10); partial files are always cleaned up.
	ErrModelDownload = errors.New("model download failed")
	// ErrModelVerification marks an artifact that does not match its pin; it is
	// never activated in that case (§10 verify-before-activate).
	ErrModelVerification = errors.New("model verification failed")
	// ErrRetrievalUnavailable marks §8 online-evidence failures; the coordinator
	// degrades to an honest note instead of raising.
	ErrRetrievalUnavailable = errors.New("retrieval unavailable")
)

// ProviderError carries the runtime's message for honest caveat surfacing.
type ProviderError struct{ Msg string }

func (e *ProviderError) Error() string        { return e.Msg }
func (e *ProviderError) Is(target error) bool { return target == ErrProvider }

// InvalidModelOutputError wraps a validation failure reason.
type InvalidModelOutputError struct{ Reason string }

func (e *InvalidModelOutputError) Error() string        { return e.Reason }
func (e *InvalidModelOutputError) Is(target error) bool { return target == ErrInvalidModelOutput }

// ModelDownloadError carries the runtime's message for download failures.
type ModelDownloadError struct{ Msg string }

func (e *ModelDownloadError) Error() string        { return e.Msg }
func (e *ModelDownloadError) Is(target error) bool { return target == ErrModelDownload }

// ModelVerificationError carries the runtime's message for pin mismatches.
type ModelVerificationError struct{ Msg string }

func (e *ModelVerificationError) Error() string        { return e.Msg }
func (e *ModelVerificationError) Is(target error) bool { return target == ErrModelVerification }

// CredentialsStoreError carries the runtime's message for credential-store failures.
type CredentialsStoreError struct{ Msg string }

func (e *CredentialsStoreError) Error() string        { return e.Msg }
func (e *CredentialsStoreError) Is(target error) bool { return target == ErrCredentialsStore }
