// Bookmark export/import (user request 2026-12-28): Anki "Notes in Plain Text"
// round trip plus JSON/CSV. A deck path like English::Gaming::xxx becomes the label
// chain under the bookmark root, so export→import preserves favourites and label
// trees. Cards-in-plain-text is deliberately unsupported (rows carry no note
// identity); .apkg deferred (user decision 2026-12-28).
package app

import (
	"bytes"
	"encoding/csv"
	"encoding/json"
	"fmt"
	"html"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/bf39l/vocabloom/go/internal/domain"
)

// BookmarkExportError marks unsupported or malformed bookmark payloads.
type BookmarkExportError struct{ Msg string }

func (e *BookmarkExportError) Error() string        { return e.Msg }
func (e *BookmarkExportError) Is(target error) bool { return target == domain.ErrInvalidQuery }

// AnkiNotesImportError marks files that are not the supported notes export.
type AnkiNotesImportError struct{ Msg string }

func (e *AnkiNotesImportError) Error() string        { return e.Msg }
func (e *AnkiNotesImportError) Is(target error) bool { return target == domain.ErrInvalidQuery }

// LabelChain is the top-level→leaf name chain for a favourite's label.
func LabelChain(labels []domain.FavouriteLabel, labelID *int) []string {
	if labelID == nil {
		return nil
	}
	byID := map[int]domain.FavouriteLabel{}
	for _, l := range labels {
		byID[l.ID] = l
	}
	var chain []string
	current, ok := byID[*labelID]
	guard := 0
	for ok && guard < 64 {
		chain = append([]string{current.Name}, chain...)
		if current.ParentID == nil {
			break
		}
		parent := *current.ParentID
		current, ok = byID[parent]
		guard++
	}
	return chain
}

var (
	brRe  = regexp.MustCompile(`(?i)<br\s*/?>`)
	tagRe = regexp.MustCompile(`<[^>]*>`)
)

// HTMLToPlain converts Anki HTML fields to safe plain text: <br> becomes a newline,
// other markup is stripped and entities are unescaped LAST so escaped literals like
// &lt;b&gt; survive as visible text.
func HTMLToPlain(text string) string {
	spaced := brRe.ReplaceAllString(text, "\n")
	stripped := tagRe.ReplaceAllString(spaced, "")
	return strings.TrimSpace(html.UnescapeString(stripped))
}

// esc escapes field text but keeps our own <br> separators intact (Anki html:true).
func esc(text string) string { return html.EscapeString(text) }

// RenderNoteBack builds the back-field HTML mirroring the user's Anki sample shape.
func RenderNoteBack(result *domain.LookupResult, note *string) string {
	var parts []string
	if result != nil {
		ipa := ""
		if result.IPA != nil && *result.IPA != "" {
			ipa = *result.IPA
		} else if result.Pinyin != nil && *result.Pinyin != "" {
			ipa = *result.Pinyin
		}
		if ipa != "" {
			parts = append(parts, "/"+esc(ipa)+"/")
		}
		for _, sense := range result.Senses {
			pos := ""
			if sense.PartOfSpeech != nil && *sense.PartOfSpeech != "" {
				pos = *sense.PartOfSpeech + ". "
			}
			definition := ""
			if sense.DefinitionEn != nil {
				definition = *sense.DefinitionEn
			}
			zh := strings.Join(sense.MeaningZh, "；")
			line := pos + definition
			if zh != "" && definition != "" {
				line += " — " + zh
			} else if line == "" {
				line = zh
			}
			if line != "" {
				parts = append(parts, esc(line))
			}
		}
	}
	body := strings.Join(parts, "<br>")
	if body == "" && note != nil {
		return esc(*note)
	}
	return body
}

// ExportText renders the Anki "Notes in Plain Text" shape with a deck column.
func ExportText(favourites []domain.FavouriteItem, labels []domain.FavouriteLabel) (string, error) {
	lines := []string{"#separator:tab", "#html:true", "#deck column:3"}
	for _, item := range favourites {
		chain := LabelChain(labels, item.LabelID)
		deck := strings.Join(chain, "::")
		var result *domain.LookupResult
		if item.ResultSnapshot != nil && *item.ResultSnapshot != "" {
			result = &domain.LookupResult{}
			if err := json.Unmarshal([]byte(*item.ResultSnapshot), result); err != nil {
				return "", &BookmarkExportError{Msg: fmt.Sprintf("stored result snapshot invalid: %v", err)}
			}
		}
		back := RenderNoteBack(result, item.Note)
		lines = append(lines, strings.Join([]string{item.Headword, back, deck}, "\t"))
	}
	return strings.Join(lines, "\n") + "\n", nil
}

// ExportJSON is the full-fidelity shape (label paths slash-joined like the UI tree).
func ExportJSON(favourites []domain.FavouriteItem, labels []domain.FavouriteLabel) (string, error) {
	type bookmarkRow struct {
		Headword  string          `json:"headword"`
		Language  string          `json:"language"`
		LabelPath string          `json:"label_path"`
		Note      *string         `json:"note"`
		Result    json.RawMessage `json:"result"`
	}
	rows := make([]bookmarkRow, 0, len(favourites))
	for _, item := range favourites {
		var raw json.RawMessage
		if item.ResultSnapshot != nil && *item.ResultSnapshot != "" {
			raw = json.RawMessage(*item.ResultSnapshot)
		}
		rows = append(rows, bookmarkRow{
			Headword:  item.Headword,
			Language:  item.Language,
			LabelPath: strings.Join(LabelChain(labels, item.LabelID), "/"),
			Note:      item.Note,
			Result:    raw,
		})
	}
	payload := map[string]any{
		"exported_at_utc": time.Now().UTC().Format(time.RFC3339Nano),
		"bookmarks":       rows,
	}
	out, err := json.MarshalIndent(payload, "", "  ")
	if err != nil {
		return "", &BookmarkExportError{Msg: err.Error()}
	}
	return string(out) + "\n", nil
}

// ExportCSV is the flat tabular shape (label paths slash-joined).
func ExportCSV(favourites []domain.FavouriteItem, labels []domain.FavouriteLabel) (string, error) {
	var buf bytes.Buffer
	w := csv.NewWriter(&buf)
	if err := w.Write([]string{"headword", "language", "label_path", "note"}); err != nil {
		return "", &BookmarkExportError{Msg: err.Error()}
	}
	for _, item := range favourites {
		note := ""
		if item.Note != nil {
			note = *item.Note
		}
		row := []string{item.Headword, string(item.Language), strings.Join(LabelChain(labels, item.LabelID), "/"), note}
		if err := w.Write(row); err != nil {
			return "", &BookmarkExportError{Msg: err.Error()}
		}
	}
	w.Flush()
	return buf.String(), w.Error()
}

// LabelStore is the slice of storage EnsureLabelChain needs (ports pattern).
type LabelStore interface {
	ListLabels() ([]domain.FavouriteLabel, error)
	CreateLabel(name string, parentID *int) (int, error)
}

// EnsureLabelChain creates (or reuses) the label chain top→leaf; returns leaf id.
func EnsureLabelChain(store LabelStore, segments []string) (*int, error) {
	var parent *int
	for _, name := range segments {
		labels, err := store.ListLabels()
		if err != nil {
			return nil, err
		}
		found := false
		for _, label := range labels {
			sameParent := (label.ParentID == nil && parent == nil) ||
				(label.ParentID != nil && parent != nil && *label.ParentID == *parent)
			if label.Name == name && sameParent {
				id := label.ID
				parent = &id
				found = true
				break
			}
		}
		if !found {
			id, err := store.CreateLabel(name, parent)
			if err != nil {
				return nil, err
			}
			parent = &id
		}
	}
	return parent, nil
}

// NoteRow is one parsed Anki notes row.
type NoteRow struct {
	Headword     string
	Note         *string
	DeckSegments []string
}

var separatorNames = map[string]string{"tab": "\t", "comma": ",", "semicolon": ";", "space": " "}

// ParseAnkiNotes parses the supported notes export into rows; anything else raises
// AnkiNotesImportError rather than guessing.
func ParseAnkiNotes(text string) ([]NoteRow, error) {
	lines := strings.Split(text, "\n")
	separator := "\t"
	deckColumn := -1
	tagsColumn := -1
	index := 0
	for index < len(lines) && strings.HasPrefix(strings.TrimSpace(lines[index]), "#") {
		directive := lines[index]
		lowered := strings.ToLower(directive)
		switch {
		case strings.HasPrefix(lowered, "#separator:"):
			raw := strings.TrimSpace(strings.SplitN(directive, ":", 2)[1])
			if mapped, ok := separatorNames[raw]; ok {
				separator = mapped
			} else if raw != "" {
				separator = raw
			}
		case strings.HasPrefix(lowered, "#deck column:"):
			n, err := strconv.Atoi(strings.TrimSpace(strings.SplitN(directive, ":", 2)[1]))
			if err != nil {
				return nil, &AnkiNotesImportError{Msg: fmt.Sprintf("bad #deck directive: %s", directive)}
			}
			deckColumn = n - 1
		case strings.HasPrefix(lowered, "#tags column:"):
			n, err := strconv.Atoi(strings.TrimSpace(strings.SplitN(directive, ":", 2)[1]))
			if err == nil {
				tagsColumn = n - 1
			}
		}
		index++
	}

	var rows []NoteRow
	for _, line := range lines[index:] {
		if strings.TrimSpace(line) == "" {
			continue
		}
		fields := strings.Split(line, separator)
		headword := strings.TrimSpace(fields[0])
		if headword == "" {
			continue
		}
		rawNote := ""
		if len(fields) > 1 {
			rawNote = strings.TrimSpace(fields[1])
		}
		var note *string
		if plain := HTMLToPlain(rawNote); plain != "" {
			note = &plain
		}
		deckRaw := ""
		if deckColumn >= 0 && len(fields) > deckColumn {
			deckRaw = strings.TrimSpace(fields[deckColumn])
		}
		if deckRaw == "" && tagsColumn >= 0 && len(fields) > tagsColumn {
			candidate := strings.TrimSpace(fields[tagsColumn])
			if strings.Contains(candidate, "::") {
				deckRaw = candidate
			}
		}
		var segments []string
		for _, seg := range strings.Split(deckRaw, "::") {
			if s := strings.TrimSpace(seg); s != "" {
				segments = append(segments, s)
			}
		}
		rows = append(rows, NoteRow{Headword: headword, Note: note, DeckSegments: segments})
	}
	if len(rows) == 0 {
		return nil, &AnkiNotesImportError{Msg: "no bookmark rows found in file"}
	}
	return rows, nil
}
