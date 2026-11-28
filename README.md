# sijba-eliza

A toy "therapist" for **SIJBA Core** demos: it answers every message with a question, the way
ELIZA did in 1966. No LLM, no network beyond Core, no state. German and English (guessed per
message). Used by the demo tenant so there is something to talk to without an LLM.

## How it works

1. Starts a tiny HTTP server (`/health`, `/invoke`).
2. `POST`s to Core `/api/register` as an *inbound* handler. By default it matches every message
   (`match.regex = (?s).*`); set `ELIZA_MATCH_SOURCES` to limit it, e.g. `webhook:example`.
3. Heartbeats so the registration does not expire (and re-registers if Core forgot it).
4. For each message Core `POST`s the envelope to `/invoke`; Eliza replies with
   `{"continue": false, "respond": {"text": …, "target": "source"}}`. An empty message passes through.

The same text always gets the same reply, so it is easy to test and show.

## Configure

| Env | Default | Description |
|-----|---------|-------------|
| `SIJBA_URL` | *(required)* | Core base URL, in a tenant `http://sijba.<namespace>.svc.cluster.local:8080` |
| `SIJBA_TOKEN` | *(required)* | Bearer token for Core's API (the tenant's service token) |
| `SIJBA_TOKEN_FALLBACK` | | Used when `SIJBA_TOKEN` is empty (old tenants without a service token) |
| `ELIZA_MATCH_SOURCES` | *(all)* | Comma-separated envelope sources to answer, e.g. `webhook:example` |
| `ADVERTISE_URL` | auto | URL Core uses to call `/invoke`; in k8s the Service DNS name |
| `HANDLER_ID` | `eliza` | Registered handler id |
| `LISTEN_HOST` / `LISTEN_PORT` | `0.0.0.0` / `9102` | Bind address |
| `TTL_SECONDS` | `90` | Registration TTL (heartbeat at ttl/6) |
| `REGISTER_PRIORITY` | `50` | Priority among the other inbound handlers |

## Run locally

```bash
SIJBA_URL=http://localhost:8080 SIJBA_TOKEN=secret python3 main.py
```

## Tests

```bash
docker build -f Dockerfile.test .
```
