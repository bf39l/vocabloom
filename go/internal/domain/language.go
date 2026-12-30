// Package domain holds pure types and rules with zero dependencies on the rest
// of the application (plan §3: dependencies point inward).
package domain

// Language is a lexical direction tag. Values match the Python implementation's
// enum values byte-for-byte because they feed cache keys (§12) and must stay
// identical across versions.
type Language string

const (
	EN      Language = "en"
	ZH_HANS Language = "zh-Hans"
	ZH_HANT Language = "zh-Hant"
)
