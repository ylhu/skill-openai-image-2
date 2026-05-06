#!/usr/bin/env python3
"""Generate or edit images with OpenAI GPT Image 2.

This script intentionally uses only the Python standard library so it can run in
Codex, Claude Code, OpenCode, and similar agent environments without installing
SDK dependencies.
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request
import uuid


DEFAULT_API_BASE = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-image-2"


class Image2Error(RuntimeError):
    pass


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate or edit images with OpenAI GPT Image 2."
    )
    prompt_group = parser.add_mutually_exclusive_group(required=True)
    prompt_group.add_argument("--prompt", help="Text prompt for the image.")
    prompt_group.add_argument(
        "--prompt-file", help="Path to a UTF-8 text file containing the prompt."
    )
    parser.add_argument(
        "--image",
        action="append",
        default=[],
        help="Reference image path. Repeat this flag for multiple images.",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Output image path. Defaults to openai-image-2-<timestamp>.png.",
    )
    parser.add_argument("--model", default=DEFAULT_MODEL, help="OpenAI image model.")
    parser.add_argument("--size", help="Optional image size, for example 1024x1024.")
    parser.add_argument("--quality", help="Optional quality, for example high.")
    parser.add_argument(
        "--output-format",
        dest="output_format",
        help="Optional output format, for example png, jpeg, or webp.",
    )
    parser.add_argument(
        "--n",
        type=int,
        default=1,
        help="Number of images to request for prompt-only generation. Default: 1.",
    )
    parser.add_argument(
        "--api-base",
        default=DEFAULT_API_BASE,
        help="OpenAI API base URL. Default: https://api.openai.com/v1",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=300,
        help="Request timeout in seconds. Default: 300.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate inputs and print the selected endpoint without calling the API.",
    )
    return parser.parse_args()


def read_prompt(args: argparse.Namespace) -> str:
    if args.prompt_file:
        prompt = Path(args.prompt_file).read_text(encoding="utf-8")
    else:
        prompt = args.prompt or ""
    prompt = prompt.strip()
    if not prompt:
        raise Image2Error("Prompt is empty.")
    return prompt


def read_json_file(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise
    except Exception as exc:
        raise Image2Error(f"Could not read JSON auth file {path}: {exc}") from exc


def _jwt_chatgpt_account_id(access_token: str) -> str | None:
    """Extract ChatGPT account id from a Codex OAuth JWT without validating it."""
    try:
        parts = access_token.split(".")
        if len(parts) < 2:
            return None
        payload_b64 = parts[1] + "=" * (-len(parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload_b64))
        acct_id = claims.get("https://api.openai.com/auth", {}).get("chatgpt_account_id")
        return acct_id if isinstance(acct_id, str) and acct_id else None
    except Exception:
        return None


def codex_headers(access_token: str, content_type: str = "application/json") -> dict[str, str]:
    """Headers required by chatgpt.com/backend-api/codex.

    The Codex backend is fronted by Cloudflare and expects first-party Codex
    client headers. ChatGPT-Account-ID is derived from the OAuth token when
    present. Do not log the token.
    """
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": content_type,
        "User-Agent": "codex_cli_rs/0.0.0 (Hermes Agent skill-openai-image-2)",
        "originator": "codex_cli_rs",
    }
    acct_id = _jwt_chatgpt_account_id(access_token)
    if acct_id:
        headers["ChatGPT-Account-ID"] = acct_id
    return headers


def candidate_codex_auth_files() -> list[Path]:
    paths: list[Path] = []
    hermes_auth = os.environ.get("HERMES_AUTH_FILE")
    if hermes_auth:
        paths.append(Path(hermes_auth).expanduser())

    explicit = os.environ.get("CODEX_AUTH_FILE")
    if explicit:
        paths.append(Path(explicit).expanduser())

    codex_home = os.environ.get("CODEX_HOME")
    if codex_home:
        paths.append(Path(codex_home).expanduser() / "auth.json")

    # Hermes Agent deployments often keep OAuth auth here.
    paths.append(Path('/opt/data/auth.json'))
    paths.append(Path('/opt/hermes/auth.json'))
    paths.append(Path.home() / ".codex" / "auth.json")
    return paths


def resolve_token() -> tuple[str, str, bool, str | None]:
    """Return (token, source, is_codex_oauth, codex_base_url)."""
    api_key = os.environ.get("OPENAI_API_KEY")
    if api_key:
        return api_key, "OPENAI_API_KEY", False, None

    access_token = os.environ.get("OPENAI_ACCESS_TOKEN")
    if access_token:
        # OPENAI_ACCESS_TOKEN can be either a regular OpenAI bearer token or a
        # Codex/ChatGPT OAuth JWT. Treat JWT-like values as Codex OAuth so they
        # use the Codex Responses surface rather than /v1/images/generations.
        is_codex = bool(_jwt_chatgpt_account_id(access_token))
        return access_token, "OPENAI_ACCESS_TOKEN", is_codex, "https://chatgpt.com/backend-api/codex" if is_codex else None

    for auth_file in candidate_codex_auth_files():
        try:
            data = read_json_file(auth_file)
        except FileNotFoundError:
            continue

        codex_api_key = data.get("OPENAI_API_KEY")
        if codex_api_key:
            return str(codex_api_key), f"{auth_file} OPENAI_API_KEY", False, None

        tokens = data.get("tokens") or {}
        codex_access_token = tokens.get("access_token")
        if codex_access_token:
            return str(codex_access_token), f"{auth_file} tokens.access_token", True, "https://chatgpt.com/backend-api/codex"

        providers = data.get("providers") or {}
        if isinstance(providers, dict):
            for provider_name in ("openai-codex", "openai"):
                provider = providers.get(provider_name) or {}
                if isinstance(provider, dict):
                    provider_tokens = provider.get("tokens") or {}
                    provider_access_token = provider_tokens.get("access_token")
                    if provider_access_token:
                        is_codex = provider_name == "openai-codex" or bool(_jwt_chatgpt_account_id(str(provider_access_token)))
                        base_url = provider.get("base_url") if isinstance(provider.get("base_url"), str) else None
                        return str(provider_access_token), f"{auth_file} providers.{provider_name}.tokens.access_token", is_codex, base_url or ("https://chatgpt.com/backend-api/codex" if is_codex else None)

        credential_pool = data.get("credential_pool") or {}
        if isinstance(credential_pool, dict):
            for provider_name in ("openai-codex", "openai"):
                entries = credential_pool.get(provider_name) or []
                if isinstance(entries, list):
                    for index, entry in enumerate(entries):
                        if isinstance(entry, dict):
                            pool_access_token = entry.get("access_token")
                            if pool_access_token:
                                is_codex = provider_name == "openai-codex" or bool(_jwt_chatgpt_account_id(str(pool_access_token)))
                                base_url = entry.get("base_url") if isinstance(entry.get("base_url"), str) else None
                                return str(pool_access_token), f"{auth_file} credential_pool.{provider_name}[{index}].access_token", is_codex, base_url or ("https://chatgpt.com/backend-api/codex" if is_codex else None)
    raise Image2Error(
        "No OpenAI credential found. Set OPENAI_API_KEY, OPENAI_ACCESS_TOKEN, "
        "HERMES_AUTH_FILE, CODEX_AUTH_FILE, or log in with Codex so ~/.codex/auth.json exists."
    )

def validate_images(paths: list[str]) -> list[Path]:
    image_paths: list[Path] = []
    for value in paths:
        path = Path(value).expanduser()
        if not path.is_file():
            raise Image2Error(f"Reference image does not exist or is not a file: {path}")
        image_paths.append(path)
    return image_paths


def output_paths(base_out: str | None, count: int, output_format: str | None) -> list[Path]:
    suffix = "." + (output_format or "png").lstrip(".")
    if base_out:
        base = Path(base_out).expanduser()
    else:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        base = Path(f"openai-image-2-{stamp}{suffix}")

    if count <= 1:
        return [base]

    stem = base.with_suffix("")
    extension = base.suffix or suffix
    return [Path(f"{stem}-{index + 1}{extension}") for index in range(count)]


def request_json(
    url: str, token: str, payload: dict, timeout: int
) -> dict:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    return perform_request(request, timeout)


def encode_multipart(
    fields: list[tuple[str, str]], files: list[tuple[str, Path]]
) -> tuple[bytes, str]:
    boundary = f"----openai-image-2-{uuid.uuid4().hex}"
    chunks: list[bytes] = []

    for name, value in fields:
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8")
        )
        chunks.append(str(value).encode("utf-8"))
        chunks.append(b"\r\n")

    for field_name, path in files:
        filename = path.name
        content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            (
                f'Content-Disposition: form-data; name="{field_name}"; '
                f'filename="{filename}"\r\n'
            ).encode("utf-8")
        )
        chunks.append(f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"))
        chunks.append(path.read_bytes())
        chunks.append(b"\r\n")

    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def request_multipart(
    url: str,
    token: str,
    fields: list[tuple[str, str]],
    files: list[tuple[str, Path]],
    timeout: int,
) -> dict:
    body, content_type = encode_multipart(fields, files)
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": content_type,
        },
    )
    return perform_request(request, timeout)


def perform_request(request: urllib.request.Request, timeout: int) -> dict:
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raw_error = exc.read().decode("utf-8", errors="replace")
        message = extract_error_message(raw_error) or raw_error
        raise Image2Error(f"OpenAI API returned HTTP {exc.code}: {message}") from exc
    except urllib.error.URLError as exc:
        raise Image2Error(f"OpenAI API request failed: {exc}") from exc

    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise Image2Error(f"OpenAI API returned non-JSON response: {raw[:500]}") from exc


def extract_error_message(raw_error: str) -> str | None:
    try:
        data = json.loads(raw_error)
    except json.JSONDecodeError:
        return None
    error = data.get("error")
    if isinstance(error, dict):
        return str(error.get("message") or error)
    return str(error) if error else None


def codex_size_from_args(args: argparse.Namespace) -> str:
    if args.size:
        return args.size
    return "1024x1024"


def image_path_to_data_url(path: Path) -> str:
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{content_type};base64,{encoded}"


def build_codex_payload(prompt: str, args: argparse.Namespace, images: list[Path]) -> dict:
    content: list[dict] = [{"type": "input_text", "text": prompt}]
    for path in images:
        content.append({"type": "input_image", "image_url": image_path_to_data_url(path)})

    tool: dict[str, str | int] = {
        "type": "image_generation",
        "model": args.model,
        "size": codex_size_from_args(args),
        "quality": args.quality or "high",
        "output_format": args.output_format or "png",
        "background": "opaque",
        "partial_images": 1,
    }

    return {
        "model": "gpt-5.4",
        "store": False,
        "instructions": (
            "You are an assistant that must fulfill image generation requests "
            "by using the image_generation tool when provided."
        ),
        "input": [{
            "type": "message",
            "role": "user",
            "content": content,
        }],
        "tools": [tool],
        "tool_choice": {
            "type": "allowed_tools",
            "mode": "required",
            "tools": [{"type": "image_generation"}],
        },
    }


def find_codex_images(obj) -> list[str]:
    found: list[str] = []
    if isinstance(obj, dict):
        if obj.get("type") == "image_generation_call" and isinstance(obj.get("result"), str):
            found.append(obj["result"])
        for key in ("result", "b64_json", "image_b64", "partial_image_b64"):
            value = obj.get(key)
            if isinstance(value, str) and len(value) > 100:
                found.append(value)
        for value in obj.values():
            found.extend(find_codex_images(value))
    elif isinstance(obj, list):
        for item in obj:
            found.extend(find_codex_images(item))
    return found


def request_codex_responses(api_base: str, token: str, prompt: str, args: argparse.Namespace, images: list[Path]) -> dict:
    url = f"{api_base.rstrip('/')}/responses"
    payload = build_codex_payload(prompt, args, images)
    payload["stream"] = True
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers=codex_headers(token),
    )

    found: list[str] = []
    try:
        with urllib.request.urlopen(request, timeout=args.timeout) as response:
            for raw_line in response:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data = line[len("data:"):].strip()
                if data == "[DONE]":
                    break
                try:
                    event = json.loads(data)
                except json.JSONDecodeError:
                    continue
                found.extend(find_codex_images(event))
    except urllib.error.HTTPError as exc:
        raw_error = exc.read().decode("utf-8", errors="replace")
        message = extract_error_message(raw_error) or raw_error
        raise Image2Error(f"OpenAI API returned HTTP {exc.code}: {message}") from exc
    except urllib.error.URLError as exc:
        raise Image2Error(f"OpenAI API request failed: {exc}") from exc

    deduped = list(dict.fromkeys(found))
    # Codex streaming can emit multiple partial images before the final image.
    # This script writes one output file for a Codex request, so keep the last
    # image payload observed (the final/best version when present).
    if len(deduped) > 1:
        deduped = [deduped[-1]]
    return {"data": [{"b64_json": value} for value in deduped]}


def build_common_options(args: argparse.Namespace) -> dict:
    payload: dict[str, str | int] = {"model": args.model}
    if args.size:
        payload["size"] = args.size
    if args.quality:
        payload["quality"] = args.quality
    if args.output_format:
        payload["output_format"] = args.output_format
    return payload


def save_images(response: dict, paths: list[Path]) -> None:
    data = response.get("data")
    if not isinstance(data, list) or not data:
        raise Image2Error(f"No image data returned. Response keys: {sorted(response.keys())}")

    if len(paths) < len(data):
        raise Image2Error("Internal error: fewer output paths than returned images.")

    saved = 0
    for index, item in enumerate(data):
        if not isinstance(item, dict):
            continue
        image_b64 = item.get("b64_json")
        if not image_b64:
            continue
        image_bytes = base64.b64decode(image_b64)
        out_path = paths[index]
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(image_bytes)
        print(f"saved {out_path}")
        revised_prompt = item.get("revised_prompt")
        if revised_prompt:
            print(f"revised_prompt[{index + 1}]: {revised_prompt}")
        saved += 1

    if saved == 0:
        raise Image2Error("No b64_json image payload was returned by the API.")


def main() -> int:
    args = parse_args()
    prompt = read_prompt(args)
    images = validate_images(args.image)
    token, token_source, is_codex_oauth, codex_base_url = resolve_token()
    api_base = (codex_base_url if is_codex_oauth and codex_base_url else args.api_base).rstrip("/")
    is_edit = bool(images)
    if is_codex_oauth:
        endpoint = "/responses"
    else:
        endpoint = "/images/edits" if is_edit else "/images/generations"
    url = f"{api_base}{endpoint}"

    if args.dry_run:
        mode = "codex-responses" if is_codex_oauth else ("edit" if is_edit else "generate")
        print(f"mode: {mode}")
        print(f"endpoint: {url}")
        print(f"model: {args.model}")
        print(f"references: {len(images)}")
        print(f"credential_source: {token_source}")
        return 0

    if is_codex_oauth:
        if args.n != 1:
            raise Image2Error("Codex OAuth image generation supports --n 1 only.")
        response = request_codex_responses(api_base, token, prompt, args, images)
        out_paths = output_paths(args.out, 1, args.output_format)
    elif is_edit:
        fields = [("prompt", prompt)]
        fields.extend((name, str(value)) for name, value in build_common_options(args).items())
        field_name = "image[]" if len(images) > 1 else "image"
        files = [(field_name, path) for path in images]
        response = request_multipart(url, token, fields, files, args.timeout)
        out_paths = output_paths(args.out, 1, args.output_format)
    else:
        payload = build_common_options(args)
        payload["prompt"] = prompt
        payload["n"] = args.n
        response = request_json(url, token, payload, args.timeout)
        out_paths = output_paths(args.out, args.n, args.output_format)

    save_images(response, out_paths)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Image2Error as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
