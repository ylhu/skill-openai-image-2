---
name: openai-image-2
description: Generate images with OpenAI GPT Image 2 using a reusable Python script and Codex authentication. Use for any user request to generate an image, create an image, make a picture, render visual artwork, or produce an image asset, whether from only a prompt or from a prompt plus one or more reference images. Also use for image generation requests that mention chatgpt-image-2 or gpt-image-2.
---

# OpenAI Image 2

Use this skill whenever the user wants to generate an image. It generates images through the OpenAI Image API with the official model ID `gpt-image-2`.
If the user says `chatgpt-image-2`, treat that as a colloquial alias and call the API with `gpt-image-2`.

## Workflow

1. Decide the mode from the inputs:
   - Prompt only: call the script without `--image`; it uses `/v1/images/generations`.
   - Prompt plus reference images: pass each reference with `--image`; it uses `/v1/images/edits`.
2. Write the output to a concrete path with `--out`.
3. Prefer the bundled Python script instead of hand-writing API calls.

## Commands

Prompt-only generation:

```bash
python scripts/openai_image_2.py --prompt "A clean product render of a transparent mechanical keyboard on a white desk" --out output.png
```

Prompt plus multiple reference images:

```bash
python scripts/openai_image_2.py --prompt "Create a cohesive poster using the style of the first image and the product from the second image" --image style.png --image product.jpg --out poster.png
```

Use `--prompt-file prompt.txt` when the prompt is long or contains shell-sensitive characters.

Useful options:

```bash
python scripts/openai_image_2.py --help
python scripts/openai_image_2.py --prompt "..." --size 1024x1024 --quality high --out image.png
python scripts/openai_image_2.py --prompt "..." --image ref.png --output-format png --out edited.png
```

## Authentication

The script resolves credentials in this order:

1. `OPENAI_API_KEY`
2. `OPENAI_ACCESS_TOKEN`
3. `HERMES_AUTH_FILE`
4. `CODEX_AUTH_FILE`
5. `CODEX_HOME/auth.json`
6. `/opt/data/auth.json` (Hermes Agent/OpenAI Codex auth)
7. `/opt/hermes/auth.json`
8. `~/.codex/auth.json`

For Codex auth files, it reads `OPENAI_API_KEY` if present, otherwise `tokens.access_token`, `providers.openai-codex.tokens.access_token`, `providers.openai.tokens.access_token`, `credential_pool.openai-codex[*].access_token`, or `credential_pool.openai[*].access_token`.
Never print or paste token values into chat, logs, filenames, or generated files.

When troubleshooting auth, run the script with `--dry-run` first. If the credential source is Hermes/OpenAI Codex OAuth, dry-run should show `mode: codex-responses` and endpoint `https://chatgpt.com/backend-api/codex/responses`; the script routes through the Codex Responses API image_generation tool instead of `/v1/images/generations`.

More details: `references/hermes-codex-auth.md`.

## Notes

- The script uses only the Python standard library.
- Reference images must be local files.
- Multiple reference images are uploaded as repeated multipart image fields.
- Organization verification may be required before GPT Image models work on an account.
