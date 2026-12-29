// Package retrieval implements the bounded evidence fetchers (plan §8): fixed
// registry of registered dictionary sources; fetcher code generates URLs ONLY from
// these entries plus the URL-encoded term — a model-supplied or arbitrary URL is
// never fetched. Each entry records the attribution and licensing obligations that
// must travel with retrieved content.
package retrieval

// SourceEntry is one registered dictionary source with its fixed access parameters.
type SourceEntry struct {
	SourceID    string
	Name        string
	APIBaseURL  string // fixed HTTPS endpoint; scheme+host validated at fetch time
	LicenseID   string
	Attribution string
	// HomepageURLTemplate substitutes {title} with the URL-encoded page title,
	// built by the fetcher — never taken from markup.
	HomepageURLTemplate string
}

// WiktionaryEN is the V1 English-language source (MediaWiki action API).
var WiktionaryEN = SourceEntry{
	SourceID:   "wiktionary-en",
	Name:       "English Wiktionary (MediaWiki action API)",
	APIBaseURL: "https://en.wiktionary.org/w/api.php",
	LicenseID:  "CC BY-SA 4.0",
	Attribution: "Definition excerpt from English Wiktionary (en.wiktionary.org), " +
		"© Wiktionary contributors, CC BY-SA 4.0",
	HomepageURLTemplate: "https://en.wiktionary.org/wiki/{title}",
}

// CommonsAudio is the pronunciation-audio source (M-G6b consumer).
var CommonsAudio = SourceEntry{
	SourceID:   "wikimedia-commons-audio",
	Name:       "Wikimedia Commons pronunciation audio (MediaWiki action API)",
	APIBaseURL: "https://commons.wikimedia.org/w/api.php",
	LicenseID:  "per-file (CC BY-SA / CC BY / public domain etc.)",
	Attribution: "Pronunciation recording from Wikimedia Commons; per-file license and " +
		"author shown with playback",
	HomepageURLTemplate: "https://commons.wikimedia.org/wiki/File:{title}",
}

// Registry lookup by source_id; the fetchers only ever use these entries.
var Registry = map[string]SourceEntry{
	WiktionaryEN.SourceID: WiktionaryEN,
	CommonsAudio.SourceID: CommonsAudio,
}

func GetSource(sourceID string) (SourceEntry, bool) {
	entry, ok := Registry[sourceID]
	return entry, ok
}
