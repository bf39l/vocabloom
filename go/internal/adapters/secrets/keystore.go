// Package secrets implements the owner-only credential store for user-supplied
// provider API keys (ADR-0001): a single JSON file with 0600 permissions under
// user-data — same protection as the sidecar runtime credential. OS-keychain
// integration is an M4 revisit candidate; KeyStore is the seam for it.
package secrets

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"regexp"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

var nameRe = regexp.MustCompile(`^[A-Za-z0-9_.\-]{1,64}$`)

// KeyStore is the minimal secret CRUD; implementations must never log secrets.
type KeyStore interface {
	Store(name, secret string) error
	Get(name string) (*string, error)
	Delete(name string) error
}

// FileKeyStore is a single-JSON 0600 credential file (ADR-0001 user decision).
type FileKeyStore struct{ path string }

func NewFileKeyStore(path string) *FileKeyStore { return &FileKeyStore{path: path} }

var _ KeyStore = (*FileKeyStore)(nil)

func validateName(name string) error {
	if !nameRe.MatchString(name) {
		return fmt.Errorf("invalid credential name: %q", name)
	}
	return nil
}

func (s *FileKeyStore) read() (map[string]string, error) {
	raw, err := os.ReadFile(s.path) //nolint:gosec // credential path from composition root
	if err != nil {
		if os.IsNotExist(err) {
			return map[string]string{}, nil
		}
		return nil, &domain.CredentialsStoreError{Msg: fmt.Sprintf("credential store unreadable: %v", err)}
	}
	var data map[string]string
	if uerr := json.Unmarshal(raw, &data); uerr != nil {
		return nil, &domain.CredentialsStoreError{Msg: fmt.Sprintf("credential store is corrupt and cannot be read: %s", s.path)}
	}
	return data, nil
}

func (s *FileKeyStore) write(data map[string]string) error {
	if err := os.MkdirAll(filepath.Dir(s.path), 0o700); err != nil {
		return err
	}
	if err := os.Chmod(filepath.Dir(s.path), 0o700); err != nil {
		return err // umask-independent enforcement (ADR-0001)
	}
	tmp, err := os.CreateTemp(filepath.Dir(s.path), ".secrets-*.tmp")
	if err != nil {
		return err
	}
	tmpName := tmp.Name()
	defer func() { _ = os.Remove(tmpName) }() // no-op after successful rename
	if err := json.NewEncoder(tmp).Encode(data); err != nil {
		tmp.Close()
		return err
	}
	if err := tmp.Chmod(0o600); err != nil {
		tmp.Close()
		return err
	}
	if err := tmp.Close(); err != nil {
		return err
	}
	return os.Rename(tmpName, s.path) // atomic: no torn writes, no readable partial secret
}

func (s *FileKeyStore) Store(name, secret string) error {
	if err := validateName(name); err != nil {
		return err
	}
	data, err := s.read()
	if err != nil {
		return err
	}
	data[name] = secret
	return s.write(data)
}

func (s *FileKeyStore) Get(name string) (*string, error) {
	if err := validateName(name); err != nil {
		return nil, err
	}
	data, err := s.read()
	if err != nil {
		return nil, err
	}
	v, ok := data[name]
	if !ok {
		return nil, nil
	}
	return &v, nil
}

func (s *FileKeyStore) Delete(name string) error {
	if err := validateName(name); err != nil {
		return err
	}
	data, err := s.read()
	if err != nil {
		return err
	}
	if _, ok := data[name]; !ok {
		return nil
	}
	delete(data, name)
	return s.write(data)
}
