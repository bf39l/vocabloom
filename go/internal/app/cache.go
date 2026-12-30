// Package app holds the coordinators/services: pure orchestration over ports,
// with no adapter imports (plan §3). This file is the byte-exact port of the
// Python application/cache.py cache-key scheme (§12); cached rows written by
// either version must remain interchangeable.
package app

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

// CacheContext carries the §12 key components beyond query + direction.
type CacheContext struct {
	ModelFingerprint string
	PromptVersion    string
	SchemaVersion    int
	DatasetVersion   string
}

// ComputeCacheKey returns the stable sha256 hex digest over the canonical JSON
// of all §12 key components, matching Python's json.dumps(sort_keys=True,
// ensure_ascii=False, separators=(",",":")) byte-for-byte. Direction languages
// are optional: monolingual tasks omit them rather than fabricating a direction.
func ComputeCacheKey(task, queryNorm string, ctx CacheContext, src, tgt *domain.Language) (string, error) {
	payload := map[string]any{
		"task":              task,
		"query_norm":        queryNorm,
		"model_fingerprint": ctx.ModelFingerprint,
		"prompt_version":    ctx.PromptVersion,
		"schema_version":    ctx.SchemaVersion,
		"dataset_version":   ctx.DatasetVersion,
	}
	if src != nil {
		payload["source_language"] = string(*src)
	}
	if tgt != nil {
		payload["target_language"] = string(*tgt)
	}

	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	// Python's ensure_ascii=False keeps raw UTF-8 and does NOT escape <,>,&;
	// Go's default encoder escapes those three, which would diverge on user text.
	enc.SetEscapeHTML(false)
	if err := enc.Encode(payload); err != nil {
		return "", err
	}
	canonical := bytes.TrimRight(buf.Bytes(), "\n")

	sum := sha256.Sum256(canonical)
	return hex.EncodeToString(sum[:]), nil
}
