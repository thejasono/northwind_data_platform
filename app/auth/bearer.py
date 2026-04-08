from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Mapping

import httpx
from fastapi import HTTPException, status

from app.auth.models import AuthContext
from app.core.config import Settings


@dataclass
class _JWKSCache:
    keys: dict[str, dict[str, Any]]
    loaded_at: float


class BearerTokenValidator:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._jwks_cache = _JWKSCache(keys={}, loaded_at=0.0)

    def authenticate(self, token: str) -> AuthContext | None:
        if not self.settings.auth_bearer_enabled:
            return None
        if self.settings.auth_bearer_introspection_url:
            claims = self._introspect_token(token)
        elif self.settings.auth_bearer_jwks_url:
            claims = self._validate_jwt(token)
        else:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Bearer auth is enabled but no token validation endpoint is configured.",
            )

        scopes = self._parse_scopes(claims)
        principal_id = str(claims.get("sub") or claims.get("client_id") or "unknown")
        allowed_customer_ids = self._parse_allowed_customer_ids(claims)
        return AuthContext(
            principal_id=principal_id,
            principal_type="bearer",
            role="bearer",
            scopes=scopes,
            token=token,
            issuer=str(claims.get("iss")) if claims.get("iss") else None,
            audience=self.settings.auth_bearer_audience,
            claims=claims,
            allowed_customer_ids=allowed_customer_ids,
        )

    def _parse_allowed_customer_ids(self, claims: Mapping[str, Any]) -> set[int] | None:
        raw = claims.get("customer_ids") or claims.get("customers")
        if raw is None:
            return None
        if not isinstance(raw, list):
            return set()
        normalized: set[int] = set()
        for item in raw:
            try:
                normalized.add(int(item))
            except (TypeError, ValueError):
                continue
        return normalized

    def _parse_scopes(self, claims: Mapping[str, Any]) -> set[str]:
        scope_claim = claims.get("scope")
        if isinstance(scope_claim, str):
            return {scope for scope in scope_claim.split(" ") if scope}
        scopes_claim = claims.get("scopes")
        if isinstance(scopes_claim, list):
            return {str(scope).strip() for scope in scopes_claim if str(scope).strip()}
        return set()

    def _validate_common_claims(self, claims: Mapping[str, Any]) -> None:
        now = int(time.time())
        exp = claims.get("exp")
        if not isinstance(exp, int) or exp <= now:
            raise HTTPException(
                status_code=401, detail="Bearer token expired or invalid exp claim."
            )

        nbf = claims.get("nbf")
        if isinstance(nbf, int) and nbf > now:
            raise HTTPException(status_code=401, detail="Bearer token not yet valid.")

        iss = claims.get("iss")
        if self.settings.auth_bearer_issuer and iss != self.settings.auth_bearer_issuer:
            raise HTTPException(status_code=401, detail="Bearer token issuer mismatch.")

        aud = claims.get("aud")
        expected_aud = self.settings.auth_bearer_audience
        if expected_aud:
            if isinstance(aud, str) and aud != expected_aud:
                raise HTTPException(
                    status_code=401, detail="Bearer token audience mismatch."
                )
            if isinstance(aud, list) and expected_aud not in aud:
                raise HTTPException(
                    status_code=401, detail="Bearer token audience mismatch."
                )

    def _normalize_upstream_error(self, exc: Exception) -> HTTPException:
        if isinstance(exc, HTTPException):
            return exc
        if isinstance(exc, httpx.TimeoutException):
            return HTTPException(
                status_code=503, detail="Bearer validation upstream timeout."
            )
        if isinstance(exc, httpx.HTTPStatusError):
            return HTTPException(
                status_code=401, detail="Bearer token introspection failed."
            )
        if isinstance(exc, httpx.HTTPError):
            return HTTPException(
                status_code=503, detail="Bearer validation upstream unavailable."
            )
        return HTTPException(
            status_code=503, detail="Bearer validation upstream error."
        )

    def _introspect_token(self, token: str) -> Mapping[str, Any]:
        try:
            with httpx.Client(
                timeout=self.settings.auth_bearer_timeout_seconds
            ) as client:
                response = client.post(
                    self.settings.auth_bearer_introspection_url,
                    data={"token": token},
                    auth=(
                        (
                            self.settings.auth_bearer_client_id,
                            self.settings.auth_bearer_client_secret,
                        )
                        if self.settings.auth_bearer_client_id
                        and self.settings.auth_bearer_client_secret
                        else None
                    ),
                )
                response.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            raise self._normalize_upstream_error(exc) from exc

        payload = response.json()
        if not payload.get("active"):
            raise HTTPException(status_code=401, detail="Bearer token is inactive.")

        self._validate_common_claims(payload)
        return payload

    def _refresh_jwks_cache(self) -> None:
        try:
            with httpx.Client(
                timeout=self.settings.auth_bearer_timeout_seconds
            ) as client:
                response = client.get(self.settings.auth_bearer_jwks_url)
                response.raise_for_status()
                jwks_payload = response.json()
        except Exception as exc:  # noqa: BLE001
            raise self._normalize_upstream_error(exc) from exc

        keys = {
            key["kid"]: key
            for key in jwks_payload.get("keys", [])
            if isinstance(key, dict) and key.get("kid")
        }
        self._jwks_cache = _JWKSCache(keys=keys, loaded_at=time.monotonic())

    def _validate_jwt(self, token: str) -> Mapping[str, Any]:
        try:
            import jwt
            from jwt.algorithms import RSAAlgorithm
        except ImportError as exc:  # pragma: no cover
            raise HTTPException(
                status_code=500,
                detail="PyJWT is required for JWKS bearer validation.",
            ) from exc

        cache_age = time.monotonic() - self._jwks_cache.loaded_at
        if (
            cache_age > self.settings.auth_bearer_jwks_cache_ttl_seconds
            or not self._jwks_cache.keys
        ):
            self._refresh_jwks_cache()

        try:
            unverified_headers = jwt.get_unverified_header(token)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status_code=401, detail="Bearer token header is invalid."
            ) from exc

        kid = unverified_headers.get("kid")
        if not isinstance(kid, str) or not kid:
            raise HTTPException(
                status_code=401, detail="Bearer token header missing kid."
            )

        jwk = self._jwks_cache.keys.get(kid)
        if jwk is None:
            self._refresh_jwks_cache()
            jwk = self._jwks_cache.keys.get(kid)
            if jwk is None:
                raise HTTPException(
                    status_code=401, detail="Bearer token signing key not found."
                )

        key = RSAAlgorithm.from_jwk(str(jwk))
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            audience=self.settings.auth_bearer_audience or None,
            issuer=self.settings.auth_bearer_issuer or None,
            options={"require": ["exp", "iss"]},
        )
        self._validate_common_claims(claims)
        return claims
