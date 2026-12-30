package domain

import (
	"errors"
	"fmt"
)

// ErrResultConsistency marks an assembled result that violates domain rules;
// such a result must never reach the user.
var ErrResultConsistency = errors.New("result consistency violation")

func hasCoreMeaning(r LookupResult) bool {
	for _, s := range r.Senses {
		if (s.DefinitionEn != nil && *s.DefinitionEn != "") || len(s.MeaningZh) > 0 {
			return true
		}
	}
	return false
}

// CheckLookupResultConsistency enforces the domain invariants (plan §6/§8):
// FOUND requires a core meaning; NOT_FOUND never presents senses/examples;
// PARTIAL without senses carries a caveat. Runs on every result before it
// leaves the coordinator.
func CheckLookupResultConsistency(r LookupResult) error {
	if r.Status == StatusFound && !hasCoreMeaning(r) {
		return fmt.Errorf("%w: FOUND result has no sense with a definition or meaning", ErrResultConsistency)
	}
	if r.Status == StatusNotFound && (len(r.Senses) > 0 || len(r.Examples) > 0) {
		return fmt.Errorf("%w: NOT_FOUND result must not present senses or examples", ErrResultConsistency)
	}
	if r.Status == StatusPartial && len(r.Senses) == 0 && r.Caveat == nil {
		return fmt.Errorf("%w: PARTIAL result without senses requires a caveat", ErrResultConsistency)
	}
	return nil
}
