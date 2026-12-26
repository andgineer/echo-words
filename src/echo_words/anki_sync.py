"""The AnkiWeb side of a collection: its login, its syncs and its one-way transfers."""

import json
from pathlib import Path
from typing import Protocol

from anki.collection import Collection
from anki.errors import SyncError, SyncErrorKind
from anki.sync import SyncAuth
from anki.sync_pb2 import SyncCollectionResponse, SyncStatusResponse

from echo_words.anki_notes import AnkiError
from echo_words.config import Settings


class FullSyncRequiredError(AnkiError):
    """Anki requires a destructive one-way transfer that must be resolved manually."""

    def __init__(self) -> None:
        super().__init__("Anki requires a one-way full sync — resolve it manually")


class SyncBackend(Protocol):
    """The only network-capable part of the store; tests replace this boundary."""

    def login(
        self,
        collection: Collection,
        username: str,
        password: str,
        endpoint: str | None,
    ) -> SyncAuth: ...

    def sync_collection(
        self,
        collection: Collection,
        auth: SyncAuth,
    ) -> SyncCollectionResponse: ...

    def sync_status(
        self,
        collection: Collection,
        auth: SyncAuth,
    ) -> SyncStatusResponse: ...

    def full_download(
        self,
        collection: Collection,
        auth: SyncAuth,
        server_usn: int,
    ) -> None: ...

    def full_upload(
        self,
        collection: Collection,
        auth: SyncAuth,
        server_usn: int,
    ) -> None: ...


class PylibSyncBackend:
    """Calls Anki's own synchronization implementation without a GUI."""

    def login(
        self,
        collection: Collection,
        username: str,
        password: str,
        endpoint: str | None,
    ) -> SyncAuth:
        return collection.sync_login(username, password, endpoint)

    def sync_collection(
        self,
        collection: Collection,
        auth: SyncAuth,
    ) -> SyncCollectionResponse:
        return collection.sync_collection(auth, sync_media=True)

    def sync_status(
        self,
        collection: Collection,
        auth: SyncAuth,
    ) -> SyncStatusResponse:
        return collection.sync_status(auth)

    def full_download(
        self,
        collection: Collection,
        auth: SyncAuth,
        server_usn: int,
    ) -> None:
        self._full_transfer(collection, auth, server_usn, upload=False)

    def full_upload(
        self,
        collection: Collection,
        auth: SyncAuth,
        server_usn: int,
    ) -> None:
        self._full_transfer(collection, auth, server_usn, upload=True)

    def _full_transfer(
        self,
        collection: Collection,
        auth: SyncAuth,
        server_usn: int,
        *,
        upload: bool,
    ) -> None:
        collection.close_for_full_sync()
        try:
            collection.full_upload_or_download(
                auth=auth,
                server_usn=server_usn,
                upload=upload,
            )
        finally:
            collection.reopen(after_full_sync=True)


def sync_retrying_login(
    collection: Collection,
    settings: Settings,
    backend: SyncBackend,
) -> tuple[SyncAuth, SyncCollectionResponse]:
    try:
        auth = resolve_auth(collection, settings, backend)
        output = backend.sync_collection(collection, auth)
    except SyncError as exc:
        if exc.kind != SyncErrorKind.AUTH:
            raise
        auth_path(settings).unlink(missing_ok=True)
        auth = resolve_auth(collection, settings, backend)
        output = backend.sync_collection(collection, auth)
    auth = follow_endpoint(auth, output.new_endpoint)
    save_auth(settings, auth)
    return auth, output


def check_sync_credentials(settings: Settings) -> None:
    if not settings.ankiweb_user or not settings.ankiweb_password:
        raise AnkiError(
            "ECHOWORDS_ANKIWEB_USER and ECHOWORDS_ANKIWEB_PASSWORD are required "
            "when Anki sync is enabled",
        )


def auth_path(settings: Settings) -> Path:
    return settings.data_dir / "anki-sync.json"


def resolve_auth(collection: Collection, settings: Settings, backend: SyncBackend) -> SyncAuth:
    stored = _load_auth(settings)
    if stored is not None:
        return stored
    auth = backend.login(
        collection,
        settings.ankiweb_user,
        settings.ankiweb_password,
        settings.sync_endpoint or None,
    )
    save_auth(settings, auth)
    return auth


def _load_auth(settings: Settings) -> SyncAuth | None:
    try:
        value = json.loads(auth_path(settings).read_text(encoding="utf-8"))
        hkey = value["hkey"]
        endpoint = value.get("endpoint", "")
        username = value["username"]
        configured_endpoint = value["configured_endpoint"]
    except (OSError, json.JSONDecodeError, KeyError, TypeError):
        return None
    if not isinstance(hkey, str) or not hkey:
        return None
    if username != settings.ankiweb_user:
        return None
    if configured_endpoint != settings.sync_endpoint:
        return None
    return SyncAuth(hkey=hkey, endpoint=endpoint if isinstance(endpoint, str) else "")


def save_auth(settings: Settings, auth: SyncAuth) -> None:
    path = auth_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "hkey": auth.hkey,
                "endpoint": auth.endpoint,
                "username": settings.ankiweb_user,
                "configured_endpoint": settings.sync_endpoint,
            },
        ),
        encoding="utf-8",
    )


def follow_endpoint(auth: SyncAuth, endpoint: str) -> SyncAuth:
    if not endpoint or endpoint == auth.endpoint:
        return auth
    return SyncAuth(hkey=auth.hkey, endpoint=endpoint)
