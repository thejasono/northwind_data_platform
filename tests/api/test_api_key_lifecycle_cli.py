from __future__ import annotations

import datetime as dt

from scripts.security.api_key_lifecycle import (
    APICredential,
    CredentialStore,
    issue_key,
    revoke_key,
    rotate_key,
    validate_access,
)


def test_issue_key_creates_valid_record(tmp_path):
    store = CredentialStore(tmp_path / 'keys.json')
    secret, record = issue_key(store, owner='ops', scopes=['read'], ttl_hours=1)
    assert secret
    assert record.owner == 'ops'
    assert record.scopes == ['read']

    assert validate_access(store.records(), secret, required_scope='read', now=dt.datetime.now(dt.timezone.utc)) is True


def test_validate_access_denies_expired_key(tmp_path):
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    record = APICredential(
        id='k1',
        hashed_secret='2bb80d537b1da3e38bd30361aa855686bde0ba5a9f2e95d65e9326f9f5a8b36e',  # sha256(secret)
        owner='ops',
        scopes=['read'],
        created_at=(now - dt.timedelta(hours=2)).isoformat().replace('+00:00', 'Z'),
        expires_at=(now - dt.timedelta(hours=1)).isoformat().replace('+00:00', 'Z'),
        revoked_at=None,
        last_used_at=None,
    )
    assert validate_access([record], 'secret', required_scope='read', now=now) is False


def test_validate_access_denies_revoked_key(tmp_path):
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    record = APICredential(
        id='k2',
        hashed_secret='2bb80d537b1da3e38bd30361aa855686bde0ba5a9f2e95d65e9326f9f5a8b36e',
        owner='ops',
        scopes=['read'],
        created_at=(now - dt.timedelta(hours=2)).isoformat().replace('+00:00', 'Z'),
        expires_at=(now + dt.timedelta(hours=1)).isoformat().replace('+00:00', 'Z'),
        revoked_at=(now - dt.timedelta(minutes=1)).isoformat().replace('+00:00', 'Z'),
        last_used_at=None,
    )
    assert validate_access([record], 'secret', required_scope='read', now=now) is False


def test_validate_access_denies_scope_mismatch(tmp_path):
    store = CredentialStore(tmp_path / 'keys.json')
    secret, _ = issue_key(store, owner='ops', scopes=['read'], ttl_hours=1)
    assert validate_access(store.records(), secret, required_scope='write', now=dt.datetime.now(dt.timezone.utc)) is False


def test_rotate_allows_overlap_then_revoke(tmp_path):
    store = CredentialStore(tmp_path / 'keys.json')
    old_secret, old = issue_key(store, owner='ops', scopes=['read'], ttl_hours=1)
    new_secret, new_record, old_record = rotate_key(
        store,
        old_key_id=old.id,
        owner='ops',
        scopes=['read'],
        ttl_hours=1,
        overlap_minutes=30,
    )

    now = dt.datetime.now(dt.timezone.utc)
    assert validate_access(store.records(), old_secret, required_scope='read', now=now) is True
    assert validate_access(store.records(), new_secret, required_scope='read', now=now) is True

    revoke_key(store, old_record.id, actor='ops')
    assert validate_access(store.records(), old_secret, required_scope='read', now=now + dt.timedelta(minutes=1)) is False
    assert validate_access(store.records(), new_secret, required_scope='read', now=now + dt.timedelta(minutes=1)) is True
