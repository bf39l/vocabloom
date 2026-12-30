export namespace domain {
	
	export class AudioClip {
	    headword: string;
	    language: string;
	    variant: string;
	    filename: string;
	    source_url: string;
	    license_short: string;
	    artist?: string;
	    sha256: string;
	    ext: string;
	    fetched_at_utc: string;
	    local_path?: string;
	    cached?: boolean;
	
	    static createFrom(source: any = {}) {
	        return new AudioClip(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.headword = source["headword"];
	        this.language = source["language"];
	        this.variant = source["variant"];
	        this.filename = source["filename"];
	        this.source_url = source["source_url"];
	        this.license_short = source["license_short"];
	        this.artist = source["artist"];
	        this.sha256 = source["sha256"];
	        this.ext = source["ext"];
	        this.fetched_at_utc = source["fetched_at_utc"];
	        this.local_path = source["local_path"];
	        this.cached = source["cached"];
	    }
	}
	export class Example {
	    english: string;
	    chinese: string;
	    generated: boolean;
	
	    static createFrom(source: any = {}) {
	        return new Example(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.english = source["english"];
	        this.chinese = source["chinese"];
	        this.generated = source["generated"];
	    }
	}
	export class FavouriteItem {
	    id: number;
	    headword: string;
	    language: string;
	    source_entry_id?: string;
	    note?: string;
	    label_id?: number;
	    result_json?: string;
	    created_at_utc: string;
	    label_path: string[];
	
	    static createFrom(source: any = {}) {
	        return new FavouriteItem(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.id = source["id"];
	        this.headword = source["headword"];
	        this.language = source["language"];
	        this.source_entry_id = source["source_entry_id"];
	        this.note = source["note"];
	        this.label_id = source["label_id"];
	        this.result_json = source["result_json"];
	        this.created_at_utc = source["created_at_utc"];
	        this.label_path = source["label_path"];
	    }
	}
	export class FavouriteLabel {
	    id: number;
	    name: string;
	    parent_id?: number;
	    created_at_utc: string;
	
	    static createFrom(source: any = {}) {
	        return new FavouriteLabel(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.id = source["id"];
	        this.name = source["name"];
	        this.parent_id = source["parent_id"];
	        this.created_at_utc = source["created_at_utc"];
	    }
	}
	export class HistoryItem {
	    id: number;
	    query: string;
	    title: string;
	    source_language: string;
	    target_language: string;
	    kind: string;
	    status: string;
	    result_json: string;
	    created_at_utc: string;
	
	    static createFrom(source: any = {}) {
	        return new HistoryItem(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.id = source["id"];
	        this.query = source["query"];
	        this.title = source["title"];
	        this.source_language = source["source_language"];
	        this.target_language = source["target_language"];
	        this.kind = source["kind"];
	        this.status = source["status"];
	        this.result_json = source["result_json"];
	        this.created_at_utc = source["created_at_utc"];
	    }
	}
	export class LexicalEntry {
	    entry_id: string;
	    headword: string;
	    language: string;
	    source_id: string;
	    part_of_speech?: string;
	    definition_en?: string;
	    meaning_zh: string[];
	    ipa?: string;
	    pinyin?: string;
	
	    static createFrom(source: any = {}) {
	        return new LexicalEntry(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.entry_id = source["entry_id"];
	        this.headword = source["headword"];
	        this.language = source["language"];
	        this.source_id = source["source_id"];
	        this.part_of_speech = source["part_of_speech"];
	        this.definition_en = source["definition_en"];
	        this.meaning_zh = source["meaning_zh"];
	        this.ipa = source["ipa"];
	        this.pinyin = source["pinyin"];
	    }
	}
	export class Origin {
	    kind: string;
	    source_id: string;
	    entry_id?: string;
	    url?: string;
	    license_id?: string;
	
	    static createFrom(source: any = {}) {
	        return new Origin(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.kind = source["kind"];
	        this.source_id = source["source_id"];
	        this.entry_id = source["entry_id"];
	        this.url = source["url"];
	        this.license_id = source["license_id"];
	    }
	}
	export class Sense {
	    part_of_speech?: string;
	    definition_en?: string;
	    meaning_zh: string[];
	    usage_note?: string;
	    evidence_ids: string[];
	
	    static createFrom(source: any = {}) {
	        return new Sense(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.part_of_speech = source["part_of_speech"];
	        this.definition_en = source["definition_en"];
	        this.meaning_zh = source["meaning_zh"];
	        this.usage_note = source["usage_note"];
	        this.evidence_ids = source["evidence_ids"];
	    }
	}
	export class LookupResult {
	    query: string;
	    headword: string;
	    source_language: string;
	    target_language: string;
	    status: string;
	    senses: Sense[];
	    ipa?: string;
	    pinyin?: string;
	    examples: Example[];
	    origins: Origin[];
	    caveat?: string;
	    suggestions?: string[];
	    cached: boolean;
	
	    static createFrom(source: any = {}) {
	        return new LookupResult(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.query = source["query"];
	        this.headword = source["headword"];
	        this.source_language = source["source_language"];
	        this.target_language = source["target_language"];
	        this.status = source["status"];
	        this.senses = this.convertValues(source["senses"], Sense);
	        this.ipa = source["ipa"];
	        this.pinyin = source["pinyin"];
	        this.examples = this.convertValues(source["examples"], Example);
	        this.origins = this.convertValues(source["origins"], Origin);
	        this.caveat = source["caveat"];
	        this.suggestions = source["suggestions"];
	        this.cached = source["cached"];
	    }
	
		convertValues(a: any, classs: any, asMap: boolean = false): any {
		    if (!a) {
		        return a;
		    }
		    if (a.slice && a.map) {
		        return (a as any[]).map(elem => this.convertValues(elem, classs));
		    } else if ("object" === typeof a) {
		        if (asMap) {
		            for (const key of Object.keys(a)) {
		                a[key] = new classs(a[key]);
		            }
		            return a;
		        }
		        return new classs(a);
		    }
		    return a;
		}
	}
	
	export class RewriteHistoryItem {
	    id: number;
	    original_text: string;
	    tone: string;
	    rewritten: string;
	    note?: string;
	    cached: boolean;
	    created_at_utc: string;
	
	    static createFrom(source: any = {}) {
	        return new RewriteHistoryItem(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.id = source["id"];
	        this.original_text = source["original_text"];
	        this.tone = source["tone"];
	        this.rewritten = source["rewritten"];
	        this.note = source["note"];
	        this.cached = source["cached"];
	        this.created_at_utc = source["created_at_utc"];
	    }
	}
	export class RewriteResult {
	    original_text: string;
	    tone: string;
	    status: string;
	    rewritten?: string;
	    note?: string;
	    reasoning?: string;
	    caveat?: string;
	    evidence_kind: string;
	    cached: boolean;
	
	    static createFrom(source: any = {}) {
	        return new RewriteResult(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.original_text = source["original_text"];
	        this.tone = source["tone"];
	        this.status = source["status"];
	        this.rewritten = source["rewritten"];
	        this.note = source["note"];
	        this.reasoning = source["reasoning"];
	        this.caveat = source["caveat"];
	        this.evidence_kind = source["evidence_kind"];
	        this.cached = source["cached"];
	    }
	}
	
	export class TranslationResult {
	    source_text: string;
	    source_language: string;
	    target_language: string;
	    status: string;
	    translation?: string;
	    note?: string;
	    caveat?: string;
	    evidence_kind: string;
	    cached: boolean;
	
	    static createFrom(source: any = {}) {
	        return new TranslationResult(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.source_text = source["source_text"];
	        this.source_language = source["source_language"];
	        this.target_language = source["target_language"];
	        this.status = source["status"];
	        this.translation = source["translation"];
	        this.note = source["note"];
	        this.caveat = source["caveat"];
	        this.evidence_kind = source["evidence_kind"];
	        this.cached = source["cached"];
	    }
	}

}

export namespace uiapp {
	
	export class BackendConfigView {
	    backend: string;
	    provider_type: string;
	    base_url: string;
	    model: string;
	    has_key: boolean;
	    has_openai_key: boolean;
	    has_anthropic_key: boolean;
	
	    static createFrom(source: any = {}) {
	        return new BackendConfigView(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.backend = source["backend"];
	        this.provider_type = source["provider_type"];
	        this.base_url = source["base_url"];
	        this.model = source["model"];
	        this.has_key = source["has_key"];
	        this.has_openai_key = source["has_openai_key"];
	        this.has_anthropic_key = source["has_anthropic_key"];
	    }
	}
	export class ComposeView {
	    result?: domain.RewriteResult;
	    provenance_label: string;
	
	    static createFrom(source: any = {}) {
	        return new ComposeView(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.result = this.convertValues(source["result"], domain.RewriteResult);
	        this.provenance_label = source["provenance_label"];
	    }
	
		convertValues(a: any, classs: any, asMap: boolean = false): any {
		    if (!a) {
		        return a;
		    }
		    if (a.slice && a.map) {
		        return (a as any[]).map(elem => this.convertValues(elem, classs));
		    } else if ("object" === typeof a) {
		        if (asMap) {
		            for (const key of Object.keys(a)) {
		                a[key] = new classs(a[key]);
		            }
		            return a;
		        }
		        return new classs(a);
		    }
		    return a;
		}
	}
	export class ImportResult {
	    imported: number;
	    skipped: number;
	    no_deck_info?: boolean;
	
	    static createFrom(source: any = {}) {
	        return new ImportResult(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.imported = source["imported"];
	        this.skipped = source["skipped"];
	        this.no_deck_info = source["no_deck_info"];
	    }
	}
	export class LookupView {
	    result?: domain.LookupResult;
	    provenance_label: string;
	
	    static createFrom(source: any = {}) {
	        return new LookupView(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.result = this.convertValues(source["result"], domain.LookupResult);
	        this.provenance_label = source["provenance_label"];
	    }
	
		convertValues(a: any, classs: any, asMap: boolean = false): any {
		    if (!a) {
		        return a;
		    }
		    if (a.slice && a.map) {
		        return (a as any[]).map(elem => this.convertValues(elem, classs));
		    } else if ("object" === typeof a) {
		        if (asMap) {
		            for (const key of Object.keys(a)) {
		                a[key] = new classs(a[key]);
		            }
		            return a;
		        }
		        return new classs(a);
		    }
		    return a;
		}
	}
	export class ModelStatusView {
	    profile_id: string;
	    path: string;
	    state: string;
	    expected_size: number;
	
	    static createFrom(source: any = {}) {
	        return new ModelStatusView(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.profile_id = source["profile_id"];
	        this.path = source["path"];
	        this.state = source["state"];
	        this.expected_size = source["expected_size"];
	    }
	}
	export class TranslateView {
	    result?: domain.TranslationResult;
	    provenance_label: string;
	
	    static createFrom(source: any = {}) {
	        return new TranslateView(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.result = this.convertValues(source["result"], domain.TranslationResult);
	        this.provenance_label = source["provenance_label"];
	    }
	
		convertValues(a: any, classs: any, asMap: boolean = false): any {
		    if (!a) {
		        return a;
		    }
		    if (a.slice && a.map) {
		        return (a as any[]).map(elem => this.convertValues(elem, classs));
		    } else if ("object" === typeof a) {
		        if (asMap) {
		            for (const key of Object.keys(a)) {
		                a[key] = new classs(a[key]);
		            }
		            return a;
		        }
		        return new classs(a);
		    }
		    return a;
		}
	}

}

