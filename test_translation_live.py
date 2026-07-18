#!/usr/bin/env python3
import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request


def load_dotenv(dotenv_path: str = ".env") -> None:
    if not os.path.isfile(dotenv_path):
        return
    with open(dotenv_path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export ") :]
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip("'").strip('"')
            if key and key not in os.environ:
                os.environ[key] = value


def first_env(*names: str) -> str | None:
    for name in names:
        value = os.getenv(name)
        if value:
            return value
    return None


def call_translator(
    endpoint: str,
    key: str,
    region: str | None,
    api_version: str,
    deployment: str,
    text: str,
    target_language: str,
    source_language: str | None = None,
    debug: bool = False,
) -> dict:
    url = f"{endpoint.rstrip('/')}/translator/text/translate?api-version={urllib.parse.quote(api_version)}"
    headers = {
        "Ocp-Apim-Subscription-Key": key,
        "Content-Type": "application/json",
    }
    if region:
        headers["Ocp-Apim-Subscription-Region"] = region

    input_item = {"text": text}
    if source_language:
        input_item["language"] = source_language

    target = {"language": target_language}
    if deployment:
        target["deploymentName"] = deployment

    body = {
        "inputs": [
            {
                **input_item,
                "targets": [target],
            }
        ]
    }

    if debug:
        safe_headers = dict(headers)
        if "Ocp-Apim-Subscription-Key" in safe_headers:
            safe_headers["Ocp-Apim-Subscription-Key"] = "***"
        print("[DEBUG] URL:", url)
        print("[DEBUG] Headers:", json.dumps(safe_headers, indent=2))
        print("[DEBUG] Body:", json.dumps(body, indent=2, ensure_ascii=False))

    req = urllib.request.Request(
        url=url,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers=headers,
    )

    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        raise RuntimeError(f"HTTP {exc.code}: {raw}") from exc


def main() -> int:
    parser = argparse.ArgumentParser(description="Live Azure Translator GPT test call.")
    parser.add_argument("--endpoint", default=None, help="Translator endpoint")
    parser.add_argument("--key", default=None, help="Translator key")
    parser.add_argument("--api-version", default=None, help="Translator API version")
    parser.add_argument("--deployment", default=None, help="Translator deployment name")
    parser.add_argument("--text", default="Doctor is available next Monday. Do you want to schedule an appointment?", help="Input text")
    parser.add_argument("--target-language", default="mr", help="Target language code")
    parser.add_argument("--source-language", default="en", help="Source language code")
    parser.add_argument("--debug", action="store_true", help="Print request URL/headers/body before calling API")
    args = parser.parse_args()

    load_dotenv()

    endpoint = args.endpoint or first_env("AZURE_TRANSLATOR_ENDPOINT", "AZURE_AI_SERVICE_ENDPOINT")
    key = args.key or first_env("AZURE_TRANSLATOR_KEY", "AZURE_AI_SERVICE_KEY")
    region = first_env("AZURE_TRANSLATOR_REGION", "AZURE_AI_SERVICE_REGION")
    api_version = args.api_version or os.getenv("AZURE_TRANSLATOR_API_VERSION", "2026-06-06")
    deployment = args.deployment or os.getenv("AZURE_TRANSLATOR_DEPLOYMENT", "gpt-5.1")

    missing = []
    if not endpoint:
        missing.append("AZURE_TRANSLATOR_ENDPOINT or AZURE_AI_SERVICE_ENDPOINT")
    if not key:
        missing.append("AZURE_TRANSLATOR_KEY or AZURE_AI_SERVICE_KEY")
    if missing:
        print("[ERROR] Missing required config: " + ", ".join(missing))
        return 1

    try:
        result = call_translator(
            endpoint=endpoint,
            key=key,
            region=region,
            api_version=api_version,
            deployment=deployment,
            text=args.text,
            target_language=args.target_language,
            source_language=args.source_language,
            debug=args.debug,
        )
    except Exception as exc:
        print(f"[ERROR] Translation failed: {exc}")
        return 1

    try:
        translations = result["value"][0]["translations"]
    except Exception:
        print("[ERROR] Unexpected response shape:")
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 1

    print("=== Translation Result ===")
    for t in translations:
        print(f"Language: {t.get('language')}")
        print(f"Text: {t.get('text')}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
