from __future__ import annotations

import hashlib
from pathlib import Path

import orjson
import pytest

from visverity.projects.project_index import ProjectIndex


def _index(tmp_path: Path) -> ProjectIndex:
    index = ProjectIndex(tmp_path / "project.sqlite")
    index.initialize()
    return index


def test_record_audit_event_creates_user_and_first_hash_chain_entry(
    tmp_path: Path,
) -> None:
    index = _index(tmp_path)
    try:
        event_id = index.record_audit_event(
            user_id="annotator-1",
            oxen_commit_hash="commit-1",
            summary={"object_count": 2},
            timestamp="2026-09-18T12:00:00+00:00",
        )

        row = (
            index._get_connection()
            .execute(
                "SELECT user_id, prev_oxen_commit_hash, oxen_commit_hash, timestamp, summary, previous_entry_hash, entry_hash "
                "FROM dataset_traceability_logs WHERE id = ?",
                (event_id,),
            )
            .fetchone()
        )
        assert row is not None
        assert row[0] == "annotator-1"
        assert row[1] is None
        assert row[2] == "commit-1"
        assert orjson.loads(row[4]) == {"object_count": 2}
        assert row[5] is None
        assert len(row[6]) == hashlib.sha256().digest_size * 2
        assert (
            index._get_connection()
            .execute("SELECT user_id FROM users WHERE user_id = 'annotator-1'")
            .fetchone()
            is not None
        )
    finally:
        index.close()


def test_record_audit_event_chains_to_previous_entry(tmp_path: Path) -> None:
    index = _index(tmp_path)
    try:
        first_id = index.record_audit_event(
            user_id="local_user",
            oxen_commit_hash="commit-1",
            timestamp="2026-09-18T12:00:00+00:00",
        )
        first = (
            index._get_connection()
            .execute(
                "SELECT entry_hash FROM dataset_traceability_logs WHERE id = ?",
                (first_id,),
            )
            .fetchone()
        )
        assert first is not None

        second_id = index.record_audit_event(
            user_id="local_user",
            oxen_commit_hash="commit-2",
            timestamp="2026-09-18T12:01:00+00:00",
        )
        second = (
            index._get_connection()
            .execute(
                "SELECT prev_oxen_commit_hash, previous_entry_hash FROM dataset_traceability_logs WHERE id = ?",
                (second_id,),
            )
            .fetchone()
        )
        assert second is not None
        assert second[0] == "commit-1"
        assert second[1] == first[0]
    finally:
        index.close()


def test_record_audit_event_requires_user_id(tmp_path: Path) -> None:
    index = _index(tmp_path)
    try:
        with pytest.raises(ValueError, match="user_id"):
            index.record_audit_event(user_id="")
    finally:
        index.close()


def test_project_user_lookup_and_upsert(tmp_path: Path) -> None:
    index = _index(tmp_path)
    try:
        assert (
            index.find_user_by_identity(
                user_id="ada-lovelace", name="Ada", email="ada@example.com"
            )
            is None
        )

        created = index.upsert_user(
            user_id="ada-lovelace",
            name="Ada",
            email="ada@example.com",
        )
        assert created.user_id == "ada-lovelace"
        assert (
            index.find_user_by_identity(
                user_id="ada-lovelace", name="Ada", email="ada@example.com"
            )
            == created
        )
        assert (
            index.find_user_by_identity(
                user_id="other", name="Ada", email="ada@example.com"
            )
            is None
        )

        updated = index.upsert_user(
            user_id="ada-lovelace",
            name="Ada Lovelace",
            email="ada@example.com",
        )
        assert updated.name == "Ada Lovelace"
        assert (
            index.find_user_by_identity(
                user_id="ada-lovelace", name="Ada Lovelace", email="ada@example.com"
            )
            == updated
        )
    finally:
        index.close()
