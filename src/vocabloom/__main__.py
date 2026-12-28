"""Application entry point.

Default wiring resolves the lexical pack via application settings (user-data
dir first, dev-checkout fallback), loads the confirmed M3 bundle model profile
from the pinned manifest with one-time integrity verification, and runs a
managed llama-server sidecar on a UNIX domain socket (plan §10 — no TCP port
is bound). ``--no-ai`` forces dictionary-only mode; ``--demo`` seeds
clearly-labelled fixtures with a fake provider for UI exercises without any
model or dataset.
"""

from __future__ import annotations

import argparse
import asyncio
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

from PySide6.QtWidgets import QApplication

from vocabloom.application.audio import PronunciationCoordinator
from vocabloom.application.cache import (
    DOMAIN_SCHEMA_VERSION,
    CacheContext,
)
from vocabloom.application.prompts import PROMPT_VERSION
from vocabloom.application.retrieval import RetrievalPolicy
from vocabloom.application.settings import (
    default_app_paths,
    resolve_lexicon_path,
    resolve_model_file,
    resolve_runtime_binary,
)
from vocabloom.bootstrap import build_services
from vocabloom.domain.models import ModelLookupDraft, ModelSenseDraft
from vocabloom.domain.protocols import LexiconRepository
from vocabloom.infrastructure.lexicon.repository import (
    SqliteLexiconRepository,
    read_dataset_version,
)
from vocabloom.infrastructure.providers.factory import (
    OPENAI_COMPAT,
    RemoteProviderConfig,
    api_key_name,
    build_remote_provider,
)
from vocabloom.infrastructure.retrieval import WiktionaryFetcher
from vocabloom.infrastructure.retrieval.audio import PronunciationAudioFetcher
from vocabloom.infrastructure.runtime import (
    ManagedProvider,
    ModelDownloader,
    ModelManagement,
    ServerManager,
    bundle_profile,
    default_profile,
    get_profile,
    is_verified,
    mark_verified,
    verify,
)
from vocabloom.infrastructure.secrets import FileKeyStore
from vocabloom.infrastructure.storage.app_state import AppStateRepository
from vocabloom.testing.fakes import DEMO_ENTRIES, FakeLLMProvider, InMemoryLexiconRepository
from vocabloom.ui.main_window import MainWindow


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ai-dictionary", description=__doc__)
    parser.add_argument(
        "--demo",
        action="store_true",
        help="use in-memory demo fixtures and a fake provider (no model, no real data)",
    )
    parser.add_argument(
        "--lexicon",
        type=Path,
        default=None,
        help="lexical pack SQLite path (default: repo data/lexicon.sqlite when present)",
    )
    parser.add_argument(
        "--no-ai",
        action="store_true",
        help="disable local AI enrichment even when a pinned model is installed",
    )
    args = parser.parse_args(argv)

    manager: ServerManager | None = None
    fetcher: WiktionaryFetcher | None = None
    if args.demo:
        draft = ModelLookupDraft(
            headword=None,
            senses=(ModelSenseDraft(meaning_zh=("（演示数据）",)),),
            examples=(),
        )
        services = build_services(
            lexicon=InMemoryLexiconRepository(DEMO_ENTRIES),
            provider=FakeLLMProvider(drafts=(draft,)),
        )
    else:
        # User-state storage (plan §12): history/favourites/caches live in a
        # separate app.sqlite under the platform user-data dir — never inside
        # the immutable lexical pack. Unavailable storage degrades honestly.
        app_state: AppStateRepository | None = None
        try:
            app_state = AppStateRepository(default_app_paths().app_sqlite)
        except (OSError, sqlite3.Error) as exc:
            print(
                f"warning: user-state storage unavailable ({exc}); history and cache disabled",
                file=sys.stderr,
            )

        # ADR-0001 credential store for user-supplied remote provider API keys.
        keystore = FileKeyStore(default_app_paths().user_data / "secrets.json")

        provider = None
        model_fingerprint = "dictionary-only"
        # One pinned-profile resolution shared by the AI wiring below and the
        # Settings model-management facade (bugfix 2026-12-28: no split brains).
        pinned = bundle_profile()
        if not args.no_ai:

            async def _read_ai_settings() -> tuple[str, str, str, str]:
                """Persisted ADR-0001 backend selection; unset/corrupt → local."""
                if app_state is None:
                    return "local", OPENAI_COMPAT, "", ""
                backend = await app_state.get_setting("ai_backend", "local") or "local"
                if backend not in ("none", "local", "remote"):
                    backend = "local"
                ptype = (
                    await app_state.get_setting("remote_provider_type", OPENAI_COMPAT)
                    or OPENAI_COMPAT
                )
                base_url = await app_state.get_setting("remote_base_url", "") or ""
                model = await app_state.get_setting("remote_model", "") or ""
                return backend, ptype, base_url, model

            ai_backend, remote_type, remote_base_url, remote_model = asyncio.run(
                _read_ai_settings()
            )

            if ai_backend == "remote":
                # User-supplied provider (ADR-0001): incomplete configuration
                # degrades honestly to dictionary-only with an actionable warning.
                config = RemoteProviderConfig(
                    provider_type=remote_type,
                    base_url=remote_base_url,
                    model=remote_model,
                )
                api_key = keystore.get(api_key_name(remote_type))
                remote_provider, warning = build_remote_provider(config, api_key=api_key)
                if remote_provider is not None:
                    provider = remote_provider
                    model_fingerprint = f"remote:{remote_type}:{remote_model.strip()}"
                elif warning is not None:
                    print(f"warning: {warning}", file=sys.stderr)
            elif ai_backend == "local":
                # Managed lifecycle (plan §10): the sidecar starts on demand over a
                # UNIX domain socket and unloads when idle. Profile identity +
                # chat-template flags come from the pinned manifest (M3); the
                # recommended model is UD-Q3_K_XL (user decision 2026-12-25,
                # acquisition opt-in per ADR-0001).
                # Unified resolution (bugfix 2026-12-28): packaged builds must
                # recognise the user-data model Settings downloads and the runtime
                # embedded in the frozen tree; dev-layout default_profile() only
                # ever saw source-tree paths, so installed apps reported "no local
                # model" next to a verified artifact.
                profile = default_profile(
                    model_file=resolve_model_file(
                        filename=pinned.filename, profile_id=pinned.profile_id
                    ),
                    binary_path=resolve_runtime_binary(),
                )
                if not profile.binary_path.is_file():
                    print(
                        "warning: local inference runtime (llama.cpp sidecar) not "
                        "found in this build; AI enrichment disabled — configure a "
                        "remote provider in Settings, or run from a dev checkout",
                        file=sys.stderr,
                    )
                elif not profile.model_path.is_file():
                    print(
                        "warning: no pinned model installed; download it via "
                        "Settings → AI backend (dictionary-only mode)",
                        file=sys.stderr,
                    )
                else:
                    # First-run integrity (plan §13): one SHA-256 pass per install,
                    # recorded via a size-keyed marker so later launches skip it.
                    pinned_profile = get_profile(profile.profile_id)
                    integrity_ok = True
                    if pinned_profile is not None and not is_verified(
                        pinned_profile, profile.model_path
                    ):
                        print(
                            "verifying model integrity (one-time SHA-256 pass) …",
                            file=sys.stderr,
                        )
                        integrity_ok = verify(pinned_profile, profile.model_path)
                        if integrity_ok:
                            mark_verified(pinned_profile, profile.model_path)
                    if integrity_ok:
                        manager = ServerManager(profile)
                        provider = ManagedProvider(
                            manager, chat_template_kwargs=profile.chat_template_kwargs
                        )
                        model_fingerprint = profile.profile_id
                    else:
                        print(
                            "warning: model failed integrity verification; AI "
                            "enrichment disabled (dictionary-only mode)",
                            file=sys.stderr,
                        )

        lexicon_path = resolve_lexicon_path(args.lexicon)
        if lexicon_path is not None and lexicon_path.is_file():
            lexicon: LexiconRepository = SqliteLexiconRepository(lexicon_path)
        else:
            # No pack installed yet: honest empty dictionary until the build
            # (scripts/build_lexicon.py) or release packaging provides one.
            print(
                "warning: no lexical pack found (user-data dir and repo data/ "
                "checked); lookups will report not-found — run `uv run python "
                "-m scripts.build_lexicon`",
                file=sys.stderr,
            )
            lexicon = InMemoryLexiconRepository()

        # Real provenance (M3): built packs stamp their own dataset version;
        # unstamped/pre-M3 packs degrade to an honest placeholder so cache keys
        # stay well-formed without claiming false invalidation behaviour.
        dataset_version = read_dataset_version(lexicon_path) if lexicon_path is not None else None

        cache_context = None
        retrieval_policy: RetrievalPolicy | None = None
        audio_coordinator: PronunciationCoordinator | None = None
        if app_state is not None:
            cache_context = CacheContext(
                model_fingerprint=model_fingerprint,
                prompt_version=PROMPT_VERSION,
                schema_version=DOMAIN_SCHEMA_VERSION,
                dataset_version=dataset_version or "unstamped-dev",
            )
            # §8: retrieval is opt-in; seed the policy from persisted consent.
            # Without user-state storage there is no way to persist or cache
            # consent, so online retrieval stays unavailable entirely.
            stored = asyncio.run(app_state.get_setting("retrieval_enabled", "0"))
            retrieval_policy = RetrievalPolicy(enabled=stored == "1")
            # ADR-0007 consent is its own setting (one-time speaker-button prompt),
            # deliberately NOT coupled to the web-evidence opt-in.
            stored_audio = asyncio.run(app_state.get_setting("audio_enabled", "0"))
            fetcher = WiktionaryFetcher()
            # ADR-0007: pronunciation audio shares the §8 consent gate and the
            # persistent cache; storage-less mode leaves it None (honest empty).
            audio_coordinator = PronunciationCoordinator(
                fetcher=PronunciationAudioFetcher(),
                store=app_state,
                policy=RetrievalPolicy(enabled=stored_audio == "1"),
                audio_dir=default_app_paths().audio_dir,
            )

        # Bundle-model management (plan §13): Settings-view status/verify/repair.
        # Same resolver as the AI wiring above — one policy, no split brains.
        model_management = ModelManagement(
            profile=pinned,
            model_file=resolve_model_file(filename=pinned.filename, profile_id=pinned.profile_id),
            downloader=ModelDownloader(),
        )

        services = build_services(
            lexicon=lexicon,
            provider=provider,
            app_state=app_state,
            cache_context=cache_context,
            fetcher=fetcher,
            retrieval_policy=retrieval_policy,
            audio=audio_coordinator if app_state is not None else None,
            model_management=model_management,
            keystore=keystore,
        )

    app = QApplication(list(sys.argv[:1]))
    # Force the Fusion style so this app's palette and stylesheet fully control
    # rendering on every platform (field feedback 2026-12-27): the macOS native
    # style ignores QPalette for many elements, which made the real app diverge
    # from verified offscreen renders. Fusion + the ADR-0002 stylesheet is the
    # modern flat look that gets verified.
    QApplication.setStyle("Fusion")

    async def _shutdown_all() -> None:
        """Graceful exit (plan §10): stop the sidecar, close the retrieval client."""
        if manager is not None:
            await manager.shutdown()
        if fetcher is not None:
            await fetcher.close()

    window = MainWindow(
        services,
        on_close=_shutdown_all if (manager is not None or fetcher is not None) else None,
    )
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
