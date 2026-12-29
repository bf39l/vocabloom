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
