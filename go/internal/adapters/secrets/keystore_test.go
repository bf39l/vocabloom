package secrets

import (
	"errors"
	"os"
	"path/filepath"
	"testing"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

func TestKeyStoreRoundTripAndPermissions(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "nested", "credentials.json")
	store := NewFileKeyStore(path)

	if v, err := store.Get("openai"); err != nil || v != nil {
		t.Errorf("missing key must be nil: %v %v", v, err)
	}
	if err := store.Store("openai", "sk-test"); err != nil {
		t.Fatalf("store: %v", err)
	}
	v, err := store.Get("openai")
	if err != nil || v == nil || *v != "sk-test" {
		t.Errorf("round trip wrong: %v %v", v, err)
	}

	info, err := os.Stat(path)
	if err != nil || info.Mode().Perm() != 0o600 {
		t.Errorf("credential file must be owner-only 0600: %v %v", info, err)
	}
	dirInfo, err := os.Stat(filepath.Dir(path))
	if err != nil || dirInfo.Mode().Perm() != 0o700 {
		t.Errorf("credential dir must be 0700: %v %v", dirInfo, err)
	}

	if err := store.Delete("openai"); err != nil {
		t.Fatalf("delete: %v", err)
	}
	if v, _ := store.Get("openai"); v != nil {
		t.Error("deleted key must read as absent")
	}
}

func TestKeyStoreRejectsTraversalNames(t *testing.T) {
	store := NewFileKeyStore(filepath.Join(t.TempDir(), "credentials.json"))
	for _, bad := range []string{"", "../escape", "a/b", strings64()} {
		if err := store.Store(bad, "x"); err == nil {
			t.Errorf("name %q must be rejected", bad)
		}
	}
}

func strings64() string { return string(make([]byte, 65)) }

func TestKeyStoreCorruptFileRaises(t *testing.T) {
	path := filepath.Join(t.TempDir(), "credentials.json")
	if err := os.WriteFile(path, []byte("{not json"), 0o600); err != nil {
		t.Fatal(err)
	}
	store := NewFileKeyStore(path)
	if _, err := store.Get("openai"); !errors.Is(err, domain.ErrCredentialsStore) {
		t.Errorf("corrupt store must raise CredentialsStoreError: %v", err)
	}
	if err := store.Store("openai", "x"); !errors.Is(err, domain.ErrCredentialsStore) {
		t.Errorf("store over corrupt file must raise, never discard: %v", err)
	}
}
