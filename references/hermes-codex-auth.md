# Hermes Codex auth notes for OpenAI Image 2

Session finding: in this environment, Codex/OpenAI OAuth credentials are stored in `/opt/data/auth.json`, not only in `~/.codex/auth.json` or `/opt/hermes/auth.json`.

Observed non-secret structure:

```text
active_provider: openai-codex
providers.openai-codex.tokens.access_token
providers.openai-codex.tokens.refresh_token
credential_pool.openai-codex[0].access_token
credential_pool.openai-codex[0].refresh_token
credential_pool.openai-codex[0].base_url = https://chatgpt.com/backend-api/codex
```

Recommended resolver order for this skill:

1. Environment variables: `OPENAI_API_KEY`, then `OPENAI_ACCESS_TOKEN`.
2. Explicit auth locations: `HERMES_AUTH_FILE`, `CODEX_AUTH_FILE`, `CODEX_HOME/auth.json`.
3. Hermes/OpenAI Codex auth: `/opt/data/auth.json`.
4. Legacy/alternate auth: `/opt/hermes/auth.json`, `~/.codex/auth.json`.

For JSON auth files, check these token locations without printing token values:

- `OPENAI_API_KEY`
- `tokens.access_token`
- `providers.openai-codex.tokens.access_token`
- `providers.openai.tokens.access_token`
- `credential_pool.openai-codex[*].access_token`
- `credential_pool.openai[*].access_token`

Important routing rule:

- Regular `OPENAI_API_KEY` uses OpenAI Images API endpoints: `/v1/images/generations` or `/v1/images/edits`.
- Hermes `openai-codex` OAuth access tokens must use the Codex Responses API endpoint, normally `https://chatgpt.com/backend-api/codex/responses`, with `stream: true`, the `image_generation` tool, `originator: codex_cli_rs`, a Codex-shaped `User-Agent`, and `ChatGPT-Account-ID` extracted from the OAuth JWT when present.
- Do not send Hermes `openai-codex` access tokens to `https://api.openai.com/v1/images/generations`; that can fail with missing `api.model.images.request` scope even though the same token works through the Codex Responses surface.

Verification command:

```bash
python3 /opt/data/skills/creative/openai-image-2/scripts/openai_image_2.py \
  --prompt "credential probe" \
  --out /opt/data/cache/images/openai-image-2-probe.png \
  --dry-run
```

Expected successful dry-run includes:

```text
mode: codex-responses
endpoint: https://chatgpt.com/backend-api/codex/responses
credential_source: /opt/data/auth.json providers.openai-codex.tokens.access_token
```

Live verification command:

```bash
python3 /opt/data/skills/creative/openai-image-2/scripts/openai_image_2.py \
  --prompt "A tiny pastel cupcake icon on a clean white background, vector style" \
  --size 1024x1024 \
  --quality high \
  --out /opt/data/cache/images/openai-image-2-codex-skill-test.png
```

The script writes one final image for Codex OAuth requests. Codex streaming can emit multiple partial image payloads; keep the last observed payload as the final/best version.
