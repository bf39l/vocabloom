package domain

// Read models carried across the storage boundary so UI/worker layers never
// import infrastructure types (plan §3 layering). Field sets mirror the app.sqlite
// schema columns and the Python read models.

// HistoryItem is one row of the expendable activity log (ADR-0003).
type HistoryItem struct {
	ID             int    `json:"id"`
	Query          string `json:"query"`
	Title          string `json:"title"`
	SourceLanguage string `json:"source_language"`
	TargetLanguage string `json:"target_language"`
	Kind           string `json:"kind"`
	Status         string `json:"status"`
	ResultJSON     string `json:"result_json"`
	CreatedAtUTC   string `json:"created_at_utc"`
}

// FavouriteItem is one saved headword with its optional label and result snapshot.
type FavouriteItem struct {
	ID             int      `json:"id"`
	Headword       string   `json:"headword"`
	Language       string   `json:"language"`
	SourceEntryID  *string  `json:"source_entry_id"`
	Note           *string  `json:"note"`
	LabelID        *int     `json:"label_id"`
	ResultSnapshot *string  `json:"result_json"`
	CreatedAtUTC   string   `json:"created_at_utc"`
	LabelPath      []string `json:"label_path"` // computed from the label chain at read time
}

// FavouriteLabel is one node of the user-created favourites tree (ADR-0003).
type FavouriteLabel struct {
	ID           int    `json:"id"`
	Name         string `json:"name"`
	ParentID     *int   `json:"parent_id"`
	CreatedAtUTC string `json:"created_at_utc"`
}

// AudioClip is one cached human pronunciation recording (ADR-0007).
type AudioClip struct {
	Headword     string  `json:"headword"`
	Language     string  `json:"language"`
	Variant      string  `json:"variant"`
	Filename     string  `json:"filename"`
	SourceURL    string  `json:"source_url"`
	LicenseShort string  `json:"license_short"`
	Artist       *string `json:"artist"`
	SHA256       string  `json:"sha256"`
	Ext          string  `json:"ext"`
	FetchedAtUTC string  `json:"fetched_at_utc"`
	// LocalPath is the on-disk clip location set by the coordinator after cache
	// resolution; never persisted (the store keeps filename + dir convention).
	LocalPath *string `json:"local_path,omitempty"`
	// Cached is true when the clip came from the on-disk cache (zero network);
	// transient, never persisted — the process log surfaces it honestly.
	Cached bool `json:"cached,omitempty"`
}

// RewriteHistoryItem is one persistent compose-history row (plan §11 amendment).
type RewriteHistoryItem struct {
	ID           int     `json:"id"`
	OriginalText string  `json:"original_text"`
	Tone         string  `json:"tone"`
	Rewritten    string  `json:"rewritten"`
	Note         *string `json:"note"`
	Cached       bool    `json:"cached"`
	CreatedAtUTC string  `json:"created_at_utc"`
}
