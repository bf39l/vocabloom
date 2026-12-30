package app

// Version is the single source of truth for the product version string (v0.2.0
// per the Go rewrite release decision). Build tooling reads it via `go run` or
// ldflags; wails.json carries the same value for installer metadata.
const Version = "0.2.0"

// DisplayName is the user-facing product name (ADR-0004).
const DisplayName = "Vocabloom"
