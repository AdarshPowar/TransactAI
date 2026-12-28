"""Synthetic archives only. These tests never invoke a Docker daemon."""
import os
import secrets

import pytest

from backend.api.keyring import new_ring
from backend.api.vault import StorageError, key_check
from scripts import pg_backup as backup


@pytest.fixture
def sample():
    ring = new_ring()
    key = secrets.token_bytes(32)
    plain = b"PGDMP" + secrets.token_bytes(512)
    return ring, key, plain, key_check(ring)


def test_roundtrip_randomized_and_private(sample):
    ring, key, plain, token = sample
    one = backup.encrypt(plain, token, key)
    two = backup.encrypt(plain, token, key)
    assert one != two and plain not in one and token.encode() not in one
    assert backup.decrypt(one, key, ring) == backup.decrypt(two, key, ring) == plain


@pytest.mark.parametrize("change", ["format", "tag", "truncated", "wrong-key", "wrong-ring", "appended"])
def test_reject_before_createdb(tmp_path, sample, monkeypatch, change):
    ring, key, plain, token = sample
    data = backup.encrypt(plain, token, key)
    if change == "format":
        data = b"?" + data[1:]
    elif change == "tag":
        data = data[:-1] + bytes([data[-1] ^ 1])
    elif change == "truncated":
        data = data[:-100]
    elif change == "wrong-key":
        key = secrets.token_bytes(32)
    elif change == "wrong-ring":
        ring = new_ring()
    else:
        data += b"extra"
    path = tmp_path / "invalid.taibak"
    path.write_bytes(data)
    pg = object.__new__(backup.Postgres)
    monkeypatch.setattr(pg, "command", lambda *_a, **_kw: pytest.fail("Reached PostgreSQL"))
    with pytest.raises((ValueError, StorageError)):
        pg.restore(path, key, ring)


def test_no_overwrite_or_partial_file(tmp_path, monkeypatch):
    path = tmp_path / "out.taibak"
    backup.save_new(path, b"first")
    with pytest.raises(FileExistsError):
        backup.save_new(path, b"replacement")
    assert path.read_bytes() == b"first"
    monkeypatch.setattr(os, "fsync", lambda _: (_ for _ in ()).throw(OSError("Disk full")))
    with pytest.raises(OSError):
        backup.save_new(tmp_path / "another.taibak", b"data")
    assert list(tmp_path.iterdir()) == [path]


def test_refuse_key_reuse_and_colocation(tmp_path):
    directory = tmp_path / "private"
    directory.mkdir(mode=0o700)
    key = directory / "backup.key"
    ring = new_ring()
    path = directory / "data_keys"
    ring.write_new(path)
    key.write_bytes(ring.keys[ring.active].lookup)
    with pytest.raises(ValueError, match="separate backup key"):
        backup.load_keys(key, path, tmp_path / "a.taibak")
    key.write_bytes(secrets.token_bytes(32))
    with pytest.raises(ValueError, match="separate from archives"):
        backup.load_keys(key, path, directory / "a.taibak")
    assert backup.load_keys(key, path, tmp_path / "a.taibak") == (key.read_bytes(), ring)


def test_rotation_during_dump_does_not_publish(tmp_path, monkeypatch, sample):
    ring, key, plain, token = sample
    pg = object.__new__(backup.Postgres)
    tokens = iter((token, key_check(ring.next())))
    monkeypatch.setattr(pg, "sql", lambda *_: next(tokens))
    monkeypatch.setattr(pg, "command", lambda *_a, **_kw: plain)
    with pytest.raises(ValueError, match="keys changed"):
        pg.backup(tmp_path / "a.taibak", key, ring)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("endpoint,ids,image", [
    (b"tcp://example.invalid", b"a" * 64, b"postgres:14"),
    (b"unix:///sock", b"", b"postgres:14"),
    (b"unix:///sock", b"a" * 64 + b"\n" + b"b" * 64, b"postgres:14"),
    (b"npipe://local", b"b" * 64, b"postgres:16"),
])
def test_reject_unsafe_docker_targets(monkeypatch, endpoint, ids, image):
    replies = iter((endpoint, ids, image))
    monkeypatch.setattr(backup, "docker", lambda *_: next(replies))
    with pytest.raises(ValueError):
        backup.Postgres("transactai-unit")


def test_refuse_oversize_and_non_custom(sample, monkeypatch):
    ring, key, plain, token = sample
    monkeypatch.setattr(backup, "LIMIT", len(plain) - 1)
    for data in (plain, b"sql"):
        with pytest.raises(ValueError):
            backup.encrypt(data, token, key)
