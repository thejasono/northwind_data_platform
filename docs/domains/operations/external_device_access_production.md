# External Device (LAN) Access — Production Mode

## Overview

To connect another device (e.g., phone, tablet, second PC) to the API over HTTPS in production mode, you must satisfy three independent requirements:

1.  **Network / policy allowlist** → CIDR rules
2.  **Server identity** → TLS certificate must match the address used
3.  **Client authentication** → mTLS client certificate

All three must be correct simultaneously.

## Step 1 — Allow the client network

Update your environment configuration in `.env.prod`:

```bash
API_ALLOWED_CIDRS=<your-subnet-or-ip>
TRUSTED_PROXY_SOURCES=<proxy-only-if-applicable>
```

### Guidance

| Variable | Recommendation |
| :--- | :--- |
| **API_ALLOWED_CIDRS** | Use your LAN subnet (e.g. `10.16.170.0/24`) or a specific client IP (`10.16.170.xxx/32`). This controls which clients are allowed to access the API. |
| **TRUSTED_PROXY_SOURCES** | Only include actual proxies/load balancers. Do not put your phone IP here unless it is acting as a proxy. |

After updating, restart the stack:

```bash
make down
make up-full-production
```

## Step 2 — Regenerate TLS server certificate

The server certificate must include the LAN IP in its Subject Alternative Name (SAN).

**Required:**
- IP Address: `<server-lan-ip>`

**Example:**
- IP Address: `10.16.170.217`

### Important

- **Reuse the existing CA.**
- Do not rotate client certificates unless necessary.
- Only the server cert (`tls.crt`) needs updating.

Restart the stack after regeneration.

## Step 3 — Copy client credentials to the external device

Copy these files to the external device:
- `ca.crt`
- `client.crt`
- `client.key`

**Do not copy:**
- `tls.crt`
- `tls.key`

Those are server-only.

## Step 4 — Verify server certificate (on laptop)

### 4.1 Check cert on disk
```bash
openssl x509 -in secrets/tls/tls.crt -text -noout | grep -A 2 "Subject Alternative Name"
```

**Expected:**
```text
IP Address:<server-lan-ip>
```

### 4.2 Check cert served over network
```bash
openssl s_client -connect <server-lan-ip>:443 -servername <server-lan-ip> </dev/null 2>/dev/null \
| openssl x509 -text -noout | grep -A 2 "Subject Alternative Name"
```

This ensures the running service is using the updated certificate.

## Step 5 — Validate TLS + mTLS from external device

### 5.1 Health check
```bash
curl -i \
  --cacert ~/storage/shared/certs/ca.crt \
  --cert ~/storage/shared/certs/client.crt \
  --key ~/storage/shared/certs/client.key \
  https://<server-lan-ip>/health
```

**Expected:** `HTTP/1.1 200 OK`

This proves:
- TLS trust chain is valid
- SAN matches the IP used
- client certificate is accepted
- network path is open

### 5.2 Readiness check
```bash
curl -i \
  --cacert ~/storage/shared/certs/ca.crt \
  --cert ~/storage/shared/certs/client.crt \
  --key ~/storage/shared/certs/client.key \
  https://<server-lan-ip>/ready
```

**Expected:** `HTTP/1.1 200 OK`

### 5.3 Authenticated route
```bash
curl -i \
  --cacert ~/storage/shared/certs/ca.crt \
  --cert ~/storage/shared/certs/client.crt \
  --key ~/storage/shared/certs/client.key \
  -H "X-API-Key: <api-key>" \
  "https://<server-lan-ip>/api/v1/orders?limit=1"
```

**Expected:**
- `200` → fully working
- `500` → application issue (not TLS)

## Step 6 — Optional diagnostics

### Verbose TLS output
```bash
curl -v \
  --cacert ~/storage/shared/certs/ca.crt \
  --cert ~/storage/shared/certs/client.crt \
  --key ~/storage/shared/certs/client.key \
  https://<server-lan-ip>/health
```

### Negative test (verify CA enforcement)
```bash
curl -i \
  --cert ~/storage/shared/certs/client.crt \
  --key ~/storage/shared/certs/client.key \
  https://<server-lan-ip>/health
```

**Expected:** failure if CA is not globally trusted.

---

## Critical clarification

- **Regenerate server TLS cert only.**
- **Copy client + CA certs only if they changed.**

Otherwise the instruction is misleading and encourages unnecessary key movement.
