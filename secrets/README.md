# Local secrets (untracked)

The `secrets/` directory is ignored by git by default.

## API key secret file (local dev)
1. Copy `secrets/api-keys/local-dev-api-keys.example.json` to `secrets/api-keys/local-dev-api-keys.json`.
2. Replace example values with local-only material.
3. Point runtime config to the local file:
   - `API_KEY_SECRET_PATH=/workspace/secrets/api-keys/local-dev-api-keys.json`

## pgAdmin TLS files
Generate local development cert/key files (self-signed example):

```bash
mkdir -p secrets/pgadmin
openssl req -x509 -nodes -newkey rsa:2048 \
  -keyout secrets/pgadmin/tls.key \
  -out secrets/pgadmin/tls.crt \
  -days 365 \
  -subj '/CN=localhost'
```

Use secret management in non-local environments; do not commit generated files.
