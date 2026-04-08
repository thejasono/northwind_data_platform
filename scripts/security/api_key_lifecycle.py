#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import secrets
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from app.observability.security_audit import EventType, emit_security_audit_event


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def _iso(ts: dt.datetime | None) -> str | None:
    if ts is None:
        return None
    return ts.isoformat().replace('+00:00', 'Z')


def _parse_ts(raw: str | None) -> dt.datetime | None:
    if not raw:
        return None
    return dt.datetime.fromisoformat(raw.replace('Z', '+00:00')).astimezone(dt.timezone.utc)


@dataclass
class APICredential:
    id: str
    hashed_secret: str
    owner: str
    scopes: list[str]
    created_at: str
    expires_at: str
    revoked_at: str | None = None
    last_used_at: str | None = None

    def is_active(self, now: dt.datetime) -> bool:
        expires = _parse_ts(self.expires_at)
        revoked = _parse_ts(self.revoked_at)
        return bool(expires and now < expires and (revoked is None or now < revoked))


class CredentialStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.payload = {'credentials': []}
        if path.exists():
            self.payload = json.loads(path.read_text(encoding='utf-8'))
            if 'credentials' not in self.payload:
                self.payload['credentials'] = []

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.payload, indent=2, sort_keys=True) + '\n', encoding='utf-8')

    def records(self) -> list[APICredential]:
        return [APICredential(**row) for row in self.payload.get('credentials', [])]

    def upsert(self, record: APICredential) -> None:
        rows = self.payload['credentials']
        for idx, row in enumerate(rows):
            if row['id'] == record.id:
                rows[idx] = asdict(record)
                return
        rows.append(asdict(record))


def _hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode('utf-8')).hexdigest()


def issue_key(store: CredentialStore, owner: str, scopes: list[str], ttl_hours: int) -> tuple[str, APICredential]:
    secret = secrets.token_urlsafe(32)
    now = _utc_now()
    record = APICredential(
        id=f'key-{uuid.uuid4()}',
        hashed_secret=_hash_secret(secret),
        owner=owner,
        scopes=scopes,
        created_at=_iso(now) or '',
        expires_at=_iso(now + dt.timedelta(hours=ttl_hours)) or '',
    )
    store.upsert(record)
    emit_security_audit_event(
        EventType.API_KEY_CREATED,
        outcome='info',
        reason_code='credential_created',
        route='internal:api_key_lifecycle',
        method='KEY_CREATE',
        actor_type='system',
        actor_id_or_role=owner,
        credential_id=record.id,
    )
    return secret, record


def revoke_key(store: CredentialStore, key_id: str, actor: str) -> APICredential:
    now = _utc_now()
    for record in store.records():
        if record.id == key_id:
            record.revoked_at = _iso(now)
            store.upsert(record)
            emit_security_audit_event(
                EventType.API_KEY_REVOKED,
                outcome='info',
                reason_code='credential_revoked',
                route='internal:api_key_lifecycle',
                method='KEY_REVOKE',
                actor_type='system',
                actor_id_or_role=actor,
                credential_id=record.id,
            )
            return record
    raise ValueError(f'credential not found: {key_id}')


def rotate_key(
    store: CredentialStore,
    old_key_id: str,
    owner: str,
    scopes: list[str],
    ttl_hours: int,
    overlap_minutes: int,
) -> tuple[str, APICredential, APICredential]:
    old = None
    for record in store.records():
        if record.id == old_key_id:
            old = record
            break
    if old is None:
        raise ValueError(f'credential not found: {old_key_id}')
    new_secret, new_record = issue_key(store, owner=owner, scopes=scopes, ttl_hours=ttl_hours)
    overlap_end = _utc_now() + dt.timedelta(minutes=overlap_minutes)
    emit_security_audit_event(
        EventType.API_KEY_ROTATED,
        outcome='info',
        reason_code='dual_valid_overlap_started',
        route='internal:api_key_lifecycle',
        method='KEY_ROTATE',
        actor_type='system',
        actor_id_or_role=owner,
        old_credential_id=old.id,
        new_credential_id=new_record.id,
        overlap_window_ends_at=_iso(overlap_end),
    )
    return new_secret, new_record, old


def validate_access(
    records: list[APICredential],
    provided_secret: str,
    required_scope: str,
    now: dt.datetime,
) -> bool:
    digest = _hash_secret(provided_secret)
    for record in records:
        if record.hashed_secret != digest:
            continue
        if not record.is_active(now):
            emit_security_audit_event(
                EventType.API_KEY_USE_FAILURE,
                outcome='deny',
                reason_code='expired_or_revoked',
                route='internal:api_key_lifecycle',
                method='KEY_USE',
                actor_type='api_key',
                actor_id_or_role=record.id,
            )
            return False
        if required_scope not in set(record.scopes):
            emit_security_audit_event(
                EventType.API_KEY_USE_FAILURE,
                outcome='deny',
                reason_code='scope_denied',
                route='internal:api_key_lifecycle',
                method='KEY_USE',
                actor_type='api_key',
                actor_id_or_role=record.id,
            )
            return False
        record.last_used_at = _iso(now)
        return True
    emit_security_audit_event(
        EventType.API_KEY_USE_FAILURE,
        outcome='deny',
        reason_code='unknown_credential',
        route='internal:api_key_lifecycle',
        method='KEY_USE',
        actor_type='api_key',
        actor_id_or_role='unknown',
    )
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description='Manage API key credential lifecycle with overlap rotation.')
    parser.add_argument('--store', default='secrets/api-keys/smb-prod-like-api-keys.json')
    sub = parser.add_subparsers(dest='command', required=True)

    issue = sub.add_parser('issue')
    issue.add_argument('--owner', required=True)
    issue.add_argument('--scopes', required=True, help='comma-separated scopes')
    issue.add_argument('--ttl-hours', type=int, default=24 * 30)

    rotate = sub.add_parser('rotate')
    rotate.add_argument('--old-key-id', required=True)
    rotate.add_argument('--owner', required=True)
    rotate.add_argument('--scopes', required=True)
    rotate.add_argument('--ttl-hours', type=int, default=24 * 30)
    rotate.add_argument('--overlap-minutes', type=int, default=60)

    revoke = sub.add_parser('revoke')
    revoke.add_argument('--key-id', required=True)
    revoke.add_argument('--actor', required=True)

    args = parser.parse_args()
    store = CredentialStore(Path(args.store))

    if args.command == 'issue':
        secret, record = issue_key(store, owner=args.owner, scopes=[s.strip() for s in args.scopes.split(',') if s.strip()], ttl_hours=args.ttl_hours)
        store.save()
        print(json.dumps({'credential_id': record.id, 'secret': secret, 'expires_at': record.expires_at}, indent=2))
        return 0

    if args.command == 'rotate':
        secret, new_record, old_record = rotate_key(
            store,
            old_key_id=args.old_key_id,
            owner=args.owner,
            scopes=[s.strip() for s in args.scopes.split(',') if s.strip()],
            ttl_hours=args.ttl_hours,
            overlap_minutes=args.overlap_minutes,
        )
        store.save()
        print(json.dumps({'old_credential_id': old_record.id, 'new_credential_id': new_record.id, 'new_secret': secret}, indent=2))
        return 0

    if args.command == 'revoke':
        record = revoke_key(store, key_id=args.key_id, actor=args.actor)
        store.save()
        print(json.dumps({'revoked_credential_id': record.id, 'revoked_at': record.revoked_at}, indent=2))
        return 0

    return 1


if __name__ == '__main__':
    raise SystemExit(main())
