"""Firestore `DocumentBackend` and the process-wide client.

The emulator is picked up automatically from `FIRESTORE_EMULATOR_HOST`, which is
how `make test-emulator` exercises the real client and the real security rules
rather than the in-memory stand-in.
"""

from __future__ import annotations

import inspect
import os
from typing import Any

from google.api_core import exceptions as gcp_exceptions
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from provenance.config import Settings, get_settings
from provenance.store.backend import (
    DocumentBackend,
    DocumentExistsError,
    Filter,
    OrderBy,
)


def _walk(client: firestore.AsyncClient, path: tuple[str, ...]):
    """Alternate collection/document down the path.

    Segments alternate strictly: even indices name collections, odd indices name
    documents. Both callers share this so the two cannot drift apart — they did
    once, and only the emulator caught it, because the in-memory backend keys off
    the tuple and never walks the path at all.
    """
    ref = client.collection(path[0])
    for index in range(1, len(path)):
        ref = ref.document(path[index]) if index % 2 else ref.collection(path[index])
    return ref


def _document(client: firestore.AsyncClient, path: tuple[str, ...]):
    if len(path) < 2 or len(path) % 2 != 0:
        raise ValueError(f"{path!r} is a collection path, not a document path")
    return _walk(client, path)


def _collection(client: firestore.AsyncClient, path: tuple[str, ...]):
    if len(path) % 2 != 1:
        raise ValueError(f"{path!r} is a document path, not a collection path")
    return _walk(client, path)


class FirestoreBackend:
    """Thin adapter over `firestore.AsyncClient`.

    Deliberately thin: any cleverness here is cleverness the in-memory backend
    would have to reproduce, and a divergence between the two is a bug that only
    shows up in production.
    """

    def __init__(self, client: firestore.AsyncClient) -> None:
        self._client = client

    @property
    def client(self) -> firestore.AsyncClient:
        return self._client

    async def get(self, path: tuple[str, ...]) -> dict[str, Any] | None:
        snapshot = await _document(self._client, path).get()
        return snapshot.to_dict() if snapshot.exists else None

    async def create(self, path: tuple[str, ...], data: dict[str, Any]) -> None:
        try:
            await _document(self._client, path).create(data)
        except gcp_exceptions.AlreadyExists as exc:
            raise DocumentExistsError(path) from exc

    async def set(self, path: tuple[str, ...], data: dict[str, Any]) -> None:
        await _document(self._client, path).set(data)

    async def update(self, path: tuple[str, ...], data: dict[str, Any]) -> None:
        await _document(self._client, path).update(data)

    async def delete(self, path: tuple[str, ...]) -> None:
        await _document(self._client, path).delete()

    async def query(
        self,
        collection_path: tuple[str, ...],
        filters: list[Filter] | None = None,
        order_by: list[OrderBy] | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        query = _collection(self._client, collection_path)
        for field_path, op, value in filters or []:
            query = query.where(filter=FieldFilter(field_path, op, value))
        for field_path, direction in order_by or []:
            query = query.order_by(
                field_path,
                direction=(
                    firestore.Query.DESCENDING if direction == "desc" else firestore.Query.ASCENDING
                ),
            )
        if limit is not None:
            query = query.limit(limit)
        return [snapshot.to_dict() async for snapshot in query.stream()]

    async def close(self) -> None:
        # `close()` is inherited from BaseClient and is synchronous, but it is
        # not part of the documented AsyncClient surface. Tolerate either shape
        # rather than pinning to an undocumented detail.
        closer = getattr(self._client, "close", None)
        if closer is None:
            return
        result = closer()
        if inspect.isawaitable(result):
            await result


def build_client(settings: Settings | None = None) -> firestore.AsyncClient:
    settings = settings or get_settings()
    if settings.firestore_emulator_host:
        os.environ["FIRESTORE_EMULATOR_HOST"] = settings.firestore_emulator_host
    kwargs: dict[str, Any] = {}
    if settings.google_cloud_project:
        kwargs["project"] = settings.google_cloud_project
    if settings.firestore_database and settings.firestore_database != "(default)":
        kwargs["database"] = settings.firestore_database
    return firestore.AsyncClient(**kwargs)


def build_backend(settings: Settings | None = None) -> DocumentBackend:
    """Return the backend named by `STORE_BACKEND`.

    `memory` exists so the fleet, the broker and the API can be run and demoed
    end to end with no cloud dependency at all. It is not a production mode.
    """
    settings = settings or get_settings()
    if settings.store_backend == "memory":
        from provenance.store.memory_backend import InMemoryBackend

        return InMemoryBackend()
    return FirestoreBackend(build_client(settings))
