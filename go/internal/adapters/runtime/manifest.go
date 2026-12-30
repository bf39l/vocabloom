// Package runtime carries the pinned model/runtime manifest (plan §10): immutable
// HuggingFace revisions, expected sizes and SHA-256 hashes. Nothing here may be
// invented — every pin is observed evidence recorded in docs/model-evaluation.md.
package runtime

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"io"
	"os"
)

const bundleProfileID = "qwen3-4b-ud-q3kxl"
const chunkSize = 1 << 20 // 1 MiB, matching the Python implementation

// ModelProfile is one pinned artifact.
type ModelProfile struct {
	ProfileID      string
	Repo           string
	Revision       string // full commit SHA — immutable pin
	Filename       string
	ExpectedSize   int64
	ExpectedSHA256 string
	LicenseID      string
	Notes          string
}

// RuntimePin is a pinned llama.cpp runtime asset.
type RuntimePin struct {
	Asset  string
	SHA256 string
}

// RuntimePins: pinned llama.cpp b13698 CPU runtimes (observed hashes; macOS
// re-verified 2026-12-28 against docs/model-evaluation.md).
var RuntimePins = map[string]RuntimePin{
	"macos-arm64":  {Asset: "llama-b13698-bin-macos-arm64.tar.gz", SHA256: "d144adfb2f1e3d5854db659e43c958ee292e79e365831a5c3493d51d09a3d126"},
	"ubuntu-x64":   {Asset: "llama-b13698-bin-ubuntu-x64.tar.gz", SHA256: "1e44d9ab20296f5b1c0cd0daa7afae60a5bb2532714c21445812914e0ddb4852"},
	"ubuntu-arm64": {Asset: "llama-b13698-bin-ubuntu-arm64.tar.gz", SHA256: "17de89efdf423411baf57ece4661eb9ee63e19fedb120f213608f86a2388bf8a"},
	"win-x64":      {Asset: "llama-b13698-bin-win-cpu-x64.zip", SHA256: "6c470e303e79f2c0038baefba96fba96baaab02c9115d5c61cf5b750b2bdc1ab"},
}

// RuntimePinByOS maps GitHub Actions matrix os labels to pin keys.
var RuntimePinByOS = map[string]string{
	"macos-latest":     "macos-arm64",
	"ubuntu-latest":    "ubuntu-x64",
	"ubuntu-24.04-arm": "ubuntu-arm64",
	"windows-latest":   "win-x64",
}

// RuntimeReleaseBaseURL is the pinned llama.cpp release holding the b13698
// binary assets (stable releases ship no binaries; binaries are b-numbered).
const RuntimeReleaseBaseURL = "https://github.com/ggml-org/llama.cpp/releases/download/b13698"

// RuntimeURL returns the download URL for a pinned runtime key ("" if unknown).
func RuntimeURL(key string) string {
	pin, ok := RuntimePins[key]
	if !ok {
		return ""
	}
	return RuntimeReleaseBaseURL + "/" + pin.Asset
}

// Profiles is the pinned registry (order preserved from the Python manifest).
var Profiles = []ModelProfile{
	{
		ProfileID: "qwen3.5-4b-q4km", Repo: "ggml-org/Qwen3.5-4B-GGUF",
		Revision: "8d43d974efc48399cb58957ad49c8b26bf5a109c", Filename: "Qwen3.5-4B-Q4_K_M.gguf",
		ExpectedSize: 3_032_091_584, ExpectedSHA256: "217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14",
		LicenseID: "apache-2.0",
		Notes:     "Official ggml-org conversion; base repo carries mmproj files — text-only use must not load them. Optional quality upgrade, not bundled in V1 (M3 bundle decision 2026-12-25).",
	},
	{
		ProfileID: "qwen3-4b-q4km", Repo: "Qwen/Qwen3-4B-GGUF",
		Revision: "bc640142c66e1fdd12af0bd68f40445458f3869b", Filename: "Qwen3-4B-Q4_K_M.gguf",
		ExpectedSize: 2_497_280_256, ExpectedSHA256: "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5",
		LicenseID: "apache-2.0",
		Notes:     "Official Qwen GGUF; hybrid thinking model — benchmark must use non-thinking mode for lookup tasks. Superseded as the small option by the bundle profile (larger file, higher RSS, flatter translation).",
	},
	{
		ProfileID: "qwen3-1.7b-q8_0", Repo: "Qwen/Qwen3-1.7B-GGUF",
		Revision: "90862c4b9d2787eaed51d12237eafdfe7c5f6077", Filename: "Qwen3-1.7B-Q8_0.gguf",
		ExpectedSize: 1_834_426_016, ExpectedSHA256: "061b54daade076b5d3362dac252678d17da8c68f07560be70818cace6590cb1a",
		LicenseID: "apache-2.0",
		Notes:     "Official Qwen GGUF; Q8_0 is the ONLY official quantization. FAILED lookup gate 2026-12-25 (empty senses on 10/16 positives) and broke classical-Chinese translation — do not ship.",
	},
	{
		ProfileID: "eval-qwen3-4b-ud-iq1s", Repo: "unsloth/Qwen3-4B-GGUF",
		Revision: "22c9fc8a8c7700b76a1789366280a6a5a1ad1120", Filename: "Qwen3-4B-UD-IQ1_S.gguf",
		ExpectedSize: 1_083_150_112, ExpectedSHA256: "bdc1138cb754d50dd4cc226597d307dd1f011710a8ddf8c68bb25e7fd215e470",
		LicenseID: "apache-2.0",
		Notes:     "DEAD END (measured 2026-12-25): no structured-output capability (0/14 translation compliance, 0/18 lookup senses). Smallest-bundle probe; kept for the record.",
	},
	{
		ProfileID: "eval-qwen3-4b-ud-iq2m", Repo: "unsloth/Qwen3-4B-GGUF",
		Revision: "22c9fc8a8c7700b76a1789366280a6a5a1ad1120", Filename: "Qwen3-4B-UD-IQ2_M.gguf",
		ExpectedSize: 1_532_931_872, ExpectedSHA256: "c9ae27462f4edf0fdce39d41f6c129be7907d1c4ebe26c1298b30bc1bbac6c9f",
		LicenseID: "apache-2.0",
		Notes:     "DISQUALIFIED (measured 2026-12-25): hallucinates senses for invented words + silent typo-correction — violates §7 honesty discipline despite passing raw compliance. Size-curve probe.",
	},
	{
		ProfileID: bundleProfileID, Repo: "unsloth/Qwen3-4B-GGUF",
		Revision: "22c9fc8a8c7700b76a1789366280a6a5a1ad1120", Filename: "Qwen3-4B-UD-Q3_K_XL.gguf",
		ExpectedSize: 2_131_692_832, ExpectedSHA256: "fd11f2a0741a8bad10d6892bac438326460844c09d8eaeb27419fb89360c8f55",
		LicenseID: "apache-2.0",
		Notes:     "CONFIRMED M3 BUNDLE MODEL (user 2026-12-25): passes lookup + translation gates with honest behavior; lowest RSS of any gate-passer. Evidence: docs/model-evaluation.md. Unsloth dynamic 3-bit-class quant of the Qwen3-4B base.",
	},
}

// BundleProfileID is the confirmed release-bundle artifact id.
func BundleProfileID() string { return bundleProfileID }

// GetProfile returns the pinned profile or nil for unknown ids.
func GetProfile(profileID string) *ModelProfile {
	for i := range Profiles {
		if Profiles[i].ProfileID == profileID {
			return &Profiles[i]
		}
	}
	return nil
}

// BundleProfile is the confirmed release-bundle artifact (never nil — pinned constant).
func BundleProfile() ModelProfile {
	p := GetProfile(bundleProfileID)
	if p == nil {
		panic("registry invariant violated: bundle profile missing")
	}
	return *p
}

// Sha256Of streams the file hash in 1 MiB chunks (multi-GB safe).
func Sha256Of(path string) (string, error) {
	f, err := os.Open(path) //nolint:gosec // user-selected model path
	if err != nil {
		return "", err
	}
	defer f.Close()
	digest := sha256.New()
	// NOTE: no LimitReader here — io.LimitReader(f, -1) yields EOF immediately and
	// would hash empty content (caught by the downloader's verify-before-activate).
	if _, err := io.Copy(digest, f); err != nil && err != io.EOF {
		return "", err
	}
	return hex.EncodeToString(digest.Sum(nil)), nil
}

// Verify returns true when the file matches size and SHA-256.
func Verify(profile ModelProfile, path string) bool {
	info, err := os.Stat(path)
	if err != nil || info.IsDir() {
		return false
	}
	if info.Size() != profile.ExpectedSize {
		return false
	}
	sum, err := Sha256Of(path)
	if err != nil {
		return false
	}
	return sum == profile.ExpectedSHA256
}

// VerifiedMarkerPath is the sidecar marker recording a completed verification.
func VerifiedMarkerPath(modelFile string) string { return modelFile + ".verified" }

// IsVerified reports whether a marker records this exact artifact size as verified;
// a stale marker from a different file cannot suppress re-verification.
func IsVerified(profile ModelProfile, modelFile string) bool {
	content, err := os.ReadFile(VerifiedMarkerPath(modelFile)) //nolint:gosec // marker path derived from pinned profile
	if err != nil {
		return false
	}
	return string(content) == fmt.Sprintf("%d\n", profile.ExpectedSize)
}

// MarkVerified records the verification marker.
func MarkVerified(profile ModelProfile, modelFile string) error {
	return os.WriteFile(VerifiedMarkerPath(modelFile), []byte(fmt.Sprintf("%d\n", profile.ExpectedSize)), 0o644)
}

// ArtifactState is a fast integrity state (no hashing required).
type ArtifactState int

const (
	StateMissing ArtifactState = iota
	// StateUnverified: present at expected size, no verification marker yet.
	StateUnverified
	// StateCorrupt: size mismatch — re-download/repair required.
	StateCorrupt
	// StateVerified: a full SHA-256 pass passed and was recorded via marker.
	StateVerified
)

func (s ArtifactState) String() string {
	switch s {
	case StateMissing:
		return "missing"
	case StateUnverified:
		return "unverified"
	case StateCorrupt:
		return "corrupt"
	default:
		return "verified"
	}
}

// ArtifactStatus is a cheap integrity snapshot for UI display (stat + marker only).
type ArtifactStatus struct {
	ProfileID    string
	Path         string
	State        ArtifactState
	ExpectedSize int64
}

// ArtifactStatusOf deliberately does NOT hash: full verification is an explicit
// operation, so status checks stay instant even on multi-GB files.
func ArtifactStatusOf(profile ModelProfile, modelFile string) ArtifactStatus {
	state := StateMissing
	if info, err := os.Stat(modelFile); err == nil && !info.IsDir() {
		switch {
		case info.Size() != profile.ExpectedSize:
			state = StateCorrupt
		case IsVerified(profile, modelFile):
			state = StateVerified
		default:
			state = StateUnverified
		}
	}
	return ArtifactStatus{ProfileID: profile.ProfileID, Path: modelFile, State: state, ExpectedSize: profile.ExpectedSize}
}
