#!/usr/bin/env bash
set -euo pipefail

cat > .env.local <<'EOF'
ENV=local
PROJECT_DATABASE_NAME=northwind
POSTGRES_DB=northwind
POSTGRES_USER=postgres
POSTGRES_PASSWORD=local-dev-postgres-password
DATABASE_URL=postgresql://postgres:local-dev-postgres-password@127.0.0.1:55432/northwind
DB_HOST=127.0.0.1
DB_PORT=55432
DB_USER=postgres
DB_PASSWORD=local-dev-postgres-password
DB_NAME=northwind
API_KEYS=local-dev-api-key:admin
API_ROLE_SCOPES={"admin":["read","write"],"read":["read"]}
RATE_LIMIT_REDIS_DSN=redis://localhost:56379/0
TRANSPORT_ENFORCE_HTTPS=false
TRUSTED_PROXY_ENABLED=false
TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES=false
TRANSPORT_HSTS_ENABLED=false
TRANSPORT_HSTS_WAIVED=true
INGRESS_MTLS_REQUIRED=false
WAF_POLICY_VERSION=dev
DDOS_PROTECTION_MODE=off
EOF

cat > .env.prod <<'EOF'
ENV=production
PROJECT_DATABASE_NAME=platform
POSTGRES_DB=platform
POSTGRES_USER=postgres
POSTGRES_PASSWORD=replace-with-long-random-secret
DATABASE_URL=postgresql://postgres:replace-with-long-random-secret@db:5432/platform
API_KEYS=prod-testing-admin-key:admin
API_ROLE_SCOPES={"admin":["read","write"],"read":["read"]}
RATE_LIMIT_REDIS_DSN=redis://redis:6379/0
TRANSPORT_ENFORCE_HTTPS=true
TRUSTED_PROXY_ENABLED=true
TRUSTED_PROXY_SOURCES=172.16.0.0/12,10.0.0.0/8,192.168.0.0/16
TRANSPORT_REQUIRE_TRUSTED_PROXY_SOURCES=true
TRANSPORT_HSTS_ENABLED=true
TRANSPORT_HSTS_WAIVED=false
INGRESS_MTLS_REQUIRED=true
WAF_POLICY_VERSION=2026-03-01
DDOS_PROTECTION_MODE=strict
EOF
