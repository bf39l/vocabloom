package runtime

import (
	"os"
	"path/filepath"
	"testing"
)

func TestBundleProfileRegistryInvariant(t *testing.T) {
	p := BundleProfile()
	if p.ProfileID != "qwen3-4b-ud-q3kxl" || p.Revision == "" || len(p.ExpectedSHA256) != 64 {
		t.Errorf("bundle profile incomplete: %+v", p)
	}
	if GetProfile("nope") != nil {
		t.Error("unknown id must return nil, never a guess")
	}
}

func TestRuntimePinsCoverEveryCIOSLabel(t *testing.T) {
	for osLabel, pinKey := range RuntimePinByOS {
		pin, ok := RuntimePins[pinKey]
		if !ok || len(pin.SHA256) != 64 || pin.Asset == "" {
			t.Errorf("os %q maps to incomplete pin %q", osLabel, pinKey)
		}
	}
}

func TestVerifySizeAndHashGates(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "model.gguf")
	profile := ModelProfile{ProfileID: "t", ExpectedSize: 4, ExpectedSHA256: "sha"}

	if Verify(profile, path) {
		t.Error("missing file must not verify")
	}
	if err := os.WriteFile(path, []byte("abcd"), 0o644); err != nil {
		t.Fatal(err)
	}
	if Verify(profile, path) {
		t.Error("wrong hash must not verify even at right size")
	}
	realSum, err := Sha256Of(path)
	if err != nil {
		t.Fatal(err)
	}
	profile.ExpectedSHA256 = realSum
	if !Verify(profile, path) {
		t.Error("matching size+hash must verify")
	}
	if err := os.WriteFile(path, []byte("abc"), 0o644); err != nil {
		t.Fatal(err)
	}
	if Verify(profile, path) {
		t.Error("size mismatch must not verify")
	}
}

func TestMarkerLifecycleAndStaleMarkerRejection(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "model.gguf")
	profileA := ModelProfile{ProfileID: "a", ExpectedSize: 100}
	profileB := ModelProfile{ProfileID: "b", ExpectedSize: 200}

	if IsVerified(profileA, path) {
		t.Error("no marker yet must be unverified")
	}
	if err := MarkVerified(profileA, path); err != nil {
		t.Fatal(err)
	}
	if !IsVerified(profileA, path) {
		t.Error("marker must record verification")
	}
	if IsVerified(profileB, path) {
		t.Error("stale marker from a different size must not suppress re-verification")
	}
	if err := os.Remove(VerifiedMarkerPath(path)); err != nil {
		t.Fatal(err)
	}
	if IsVerified(profileA, path) {
		t.Error("removed marker must clear verification")
	}
}

func TestArtifactStatusStates(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "model.gguf")
	profile := ModelProfile{ProfileID: "t", ExpectedSize: 3}

	if s := ArtifactStatusOf(profile, path); s.State != StateMissing {
		t.Errorf("absent file must be missing, got %v", s.State)
	}
	if err := os.WriteFile(path, []byte("ab"), 0o644); err != nil {
		t.Fatal(err)
	}
	if s := ArtifactStatusOf(profile, path); s.State != StateCorrupt {
		t.Errorf("wrong size must be corrupt, got %v", s.State)
	}
	if err := os.WriteFile(path, []byte("abc"), 0o644); err != nil {
		t.Fatal(err)
	}
	if s := ArtifactStatusOf(profile, path); s.State != StateUnverified {
		t.Errorf("right size without marker must be unverified, got %v", s.State)
	}
	if err := MarkVerified(profile, path); err != nil {
		t.Fatal(err)
	}
	if s := ArtifactStatusOf(profile, path); s.State != StateVerified {
		t.Errorf("marker present must be verified, got %v", s.State)
	}
}
