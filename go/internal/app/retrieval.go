package app

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

// RetrievalPolicy is the mutable §8 retrieval policy; toggled on the worker
// loop only (bridge rule). Default OFF — explicit opt-in required.
type RetrievalPolicy struct {
	Enabled             bool
	PositiveTTLSeconds  float64
	NegativeTTLSeconds  float64
	WallClockBudgetSecs float64
}

// DefaultRetrievalPolicy mirrors the Python defaults (7d positive / 24h negative
// TTL, 15 s wall-clock budget).
func DefaultRetrievalPolicy() RetrievalPolicy {
	return RetrievalPolicy{Enabled: false, PositiveTTLSeconds: 7 * 24 * 3600, NegativeTTLSeconds: 24 * 3600, WallClockBudgetSecs: 15.0}
}

// ComputeEvidenceCacheKey is the stable key over source + language + normalised
// term; source-agnostic by design so future registered sources slot in without
// key-scheme changes (parity with Python's NUL-separated canonical string).
func ComputeEvidenceCacheKey(sourceID string, language domain.Language, termNorm string) string {
	canonical := fmt.Sprintf("%s\x00%s\x00%s", sourceID, language, termNorm)
	sum := sha256.Sum256([]byte(canonical))
	return hex.EncodeToString(sum[:])
}
