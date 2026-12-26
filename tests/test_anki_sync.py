import pytest
from anki.errors import SyncError, SyncErrorKind
from anki.sync import SyncAuth
from anki.sync_pb2 import SyncCollectionResponse
from fakes import FakeSyncBackend, make_note, synced_settings

from echo_words.anki_store import AnkiStore
from echo_words.anki_sync import PylibSyncBackend

pytestmark = pytest.mark.anyio


async def test_fresh_collection_bootstraps_by_download_and_follows_the_shard(tmp_path):
    backend = FakeSyncBackend([SyncCollectionResponse.FULL_SYNC])
    store = AnkiStore(synced_settings(tmp_path), sync_backend=backend)
    await store.open()
    try:
        assert backend.login_calls == [("owner@example.com", "secret", None)]
        assert backend.full_downloads == [("https://shard/", 42)]
        persisted = store.auth_path.read_text(encoding="utf-8")
        assert "persisted-key" in persisted
        assert "https://shard/" in persisted
    finally:
        await store.close()


@pytest.mark.parametrize(
    ("first_values", "second_values", "expected_endpoint"),
    [
        ({}, {"ankiweb_user": "other@example.com"}, None),
        ({}, {"sync_endpoint": "https://self-hosted/"}, "https://self-hosted/"),
        (
            {"sync_endpoint": "https://self-hosted/"},
            {"sync_endpoint": ""},
            None,
        ),
    ],
)
async def test_changed_account_or_configured_endpoint_invalidates_persisted_auth(
    tmp_path,
    first_values,
    second_values,
    expected_endpoint,
):
    first_backend = FakeSyncBackend([SyncCollectionResponse.NO_CHANGES])
    first = AnkiStore(synced_settings(tmp_path, **first_values), sync_backend=first_backend)
    await first.open()
    await first.close()

    second_backend = FakeSyncBackend([SyncCollectionResponse.NO_CHANGES])
    second_settings = synced_settings(tmp_path, **second_values)
    second = AnkiStore(second_settings, sync_backend=second_backend)
    await second.open()
    try:
        await second.add_note(make_note(), "English::Vocabulary")
        await second.wait_for_sync()
        assert second_backend.login_calls == [
            (
                second_settings.ankiweb_user,
                "secret",
                expected_endpoint,
            ),
        ]
    finally:
        await second.close()


async def test_auth_error_discards_persisted_key_and_relogs_in(tmp_path):
    auth_error = SyncError("expired", None, None, None, SyncErrorKind.AUTH)
    backend = FakeSyncBackend(
        [auth_error, SyncCollectionResponse.NO_CHANGES],
    )
    store = AnkiStore(synced_settings(tmp_path), sync_backend=backend)

    await store.open()
    try:
        assert backend.login_calls == [
            ("owner@example.com", "secret", None),
            ("owner@example.com", "secret", None),
        ]
        assert len(backend.auths) == 2
    finally:
        await store.close()


@pytest.mark.parametrize("raises", [False, True])
async def test_full_download_closes_and_reopens_collection_even_on_failure(raises):
    calls = []

    class FullSyncCollection:
        def close_for_full_sync(self):
            calls.append("close")

        def full_upload_or_download(self, **kwargs):
            calls.append(("download", kwargs))
            if raises:
                raise RuntimeError("download failed")

        def reopen(self, *, after_full_sync):
            calls.append(("reopen", after_full_sync))

    collection = FullSyncCollection()
    auth = SyncAuth(hkey="key", endpoint="https://shard/")
    backend = PylibSyncBackend()

    if raises:
        with pytest.raises(RuntimeError, match="download failed"):
            backend.full_download(collection, auth, 42)
    else:
        backend.full_download(collection, auth, 42)

    assert calls == [
        "close",
        (
            "download",
            {"auth": auth, "server_usn": 42, "upload": False},
        ),
        ("reopen", True),
    ]
