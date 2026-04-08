# Transport and network policy

**Owner:** Platform Security Team  
**Tier:** T1-required  
**Last reviewed:** 2026-03-08  
**Review cadence:** 60 days


## Normative controls

1. **TLS minimum version**: External ingress and edge proxies MUST reject TLS versions below **TLS 1.2**. TLS 1.3 SHOULD be preferred.
2. **Mutual TLS (mTLS) for client-to-edge path**: Production ingress MUST enforce client certificate verification (`ssl_verify_client on`) against an approved client CA chain.
3. **Trusted proxy restrictions**: `TRUSTED_PROXY_ENABLED` MUST remain disabled unless `TRUSTED_PROXY_SOURCES` is explicitly restricted to controlled network hops.
4. **Forwarding-header spoofing**: When trusted proxy mode is disabled or request source is not trusted, `X-Forwarded-For` and `X-Real-IP` MUST NOT override direct client source.
5. **Forwarded protocol trust boundary**: `X-Forwarded-Proto` MUST be honored only from `TRUSTED_PROXY_SOURCES`; otherwise HTTPS determination MUST use direct socket scheme.
6. **Gateway/WAF controls**: Gateway or WAF MUST enforce request size limits, path deny rules, rate limits, and bot mitigation controls before app traffic reaches API workers.
7. **CORS constraints**: Allowed origins MUST be explicitly configured and wildcard origins MUST NOT be used for protected API routes.
8. **Security headers**: Transport responses MUST include `X-Content-Type-Options: nosniff` and `X-Frame-Options: DENY`; `Referrer-Policy` MUST be constrained (`same-origin` or stricter).
9. **HSTS policy**: Non-local deployments MUST enable `Strict-Transport-Security` with organization-approved max-age unless an approved waiver is explicitly set (`TRANSPORT_HSTS_WAIVED=true`).


## Runtime hardening toggles

- `TRANSPORT_ENFORCE_HTTPS`: enforce HTTPS-only transport posture; MUST be `true` in staging/production (startup invariant check).
- `TRANSPORT_STRICT_HEALTH_ENDPOINTS`: include `/health` and `/ready` in HTTPS enforcement scope.
- `TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES`: require explicitly bounded `TRUSTED_PROXY_SOURCES` whenever `TRUSTED_PROXY_ENABLED=true`.
- `TRANSPORT_HSTS_ENABLED` + `TRANSPORT_HSTS_MAX_AGE_SECONDS`: enable HSTS header for HTTPS-enforced traffic in non-local environments; use `TRANSPORT_HSTS_WAIVED=true` only with an approved exception.
- `REQUEST_SIZE_LIMIT_ENABLED` + `MAX_REQUEST_BYTES`: enable app-level request body size limiting with standardized `413` responses.
- Release review must verify transport invariants pass during startup before declaring readiness.

## SMB go-live restricted ingress enforcement
- Production baseline is `FIREWALL_SCOPE=api-only`.
- `scripts/security/apply_firewall_policy.sh` is the authoritative apply/rollback path.
- Deterministic ingress verification is required via `scripts/network/verify_api_ingress_policy.sh` using environment-first resolution (`API_LAN_HOST`, `API_ALLOWED_CIDRS`, optional `API_PROTECTED_PATH`, `API_INGRESS_TEST_KEY`/`API_KEY`):
  - same-host mode is automatically selected when `API_LAN_HOST` is assigned to a local interface on the machine running the script;
  - in same-host mode, listener + allowed-path verification is authoritative, but disallowed checks are skipped by default because another local IP outside `API_ALLOWED_CIDRS` is not automatically equivalent to an external blocked client for Docker-published ingress;
  - remote-target mode requires the allowed source to succeed and the disallowed source to be blocked or return `403`;
  - automatic single-source fallback is the recommended default for same-host verification and remains available when no disallowed source exists and `API_REQUIRE_DISALLOWED_SOURCE=false`;
  - `--force-local-disallowed-check` is diagnostic only; if it returns `HTTP 200`, treat that as inconclusive topology bypass rather than authoritative blocked-ingress failure evidence.
- Idempotency requirement: repeated apply must leave exactly one managed jump/rule block.

## VPN/CIDR source-of-truth variables
- `API_EDGE_ALLOWED_CIDRS`: allowed client/VPN source CIDRs for API ingress.
- `PGADMIN_EDGE_ALLOWED_CIDRS`: administrative ingress CIDRs (not enabled in `api-only` scope).
- `FIREWALL_SCOPE`: scope selector (`api-only` for production).
