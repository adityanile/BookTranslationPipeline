#!/usr/bin/env python3
import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone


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


def parse_connection_string(connection_string: str) -> tuple[str, str]:
    parts = {}
    for item in connection_string.split(";"):
        if "=" in item:
            k, v = item.split("=", 1)
            parts[k] = v

    account_name = parts.get("AccountName")
    account_key = parts.get("AccountKey")

    if not account_name or not account_key:
        raise ValueError(
            "AZURE_STORAGE_CONNECTION_STRING must include AccountName and AccountKey "
            "to generate SAS URLs."
        )

    return account_name, account_key


def http_json_request(
    method: str,
    url: str,
    headers: dict[str, str],
    body: dict | None = None,
    timeout: int = 180,
) -> tuple[int, dict, dict[str, str]]:
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")

    req = urllib.request.Request(url=url, data=data, method=method)
    for k, v in headers.items():
        req.add_header(k, v)

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.status
            raw = resp.read().decode("utf-8")
            payload = json.loads(raw) if raw else {}
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return status, payload, resp_headers
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            payload = {"error": {"message": raw}}
        raise RuntimeError(f"HTTP {exc.code} calling {url}: {payload}") from exc


def find_markdown_in_result(result_dict: dict) -> str | None:
    preferred_paths = [
        ["markdown"],
        ["result", "markdown"],
        ["analyzeResult", "markdown"],
        ["output", "markdown"],
        ["contents", "markdown"],
        ["contents", "0", "markdown"],
        ["analyzeResult", "content"],
        ["content"],
    ]

    for path in preferred_paths:
        cursor = result_dict
        ok = True
        for part in path:
            if part.isdigit():
                idx = int(part)
                if isinstance(cursor, list) and 0 <= idx < len(cursor):
                    cursor = cursor[idx]
                else:
                    ok = False
                    break
            else:
                if isinstance(cursor, dict) and part in cursor:
                    cursor = cursor[part]
                else:
                    ok = False
                    break
        if ok and isinstance(cursor, str) and cursor.strip():
            return cursor

    best_markdown = None
    best_content = None

    def walk(node):
        nonlocal best_markdown, best_content
        if isinstance(node, dict):
            for k, v in node.items():
                key = str(k).lower()
                if isinstance(v, str) and v.strip():
                    if "markdown" in key:
                        if best_markdown is None or len(v) > len(best_markdown):
                            best_markdown = v
                    elif key in ("content", "text"):
                        if best_content is None or len(v) > len(best_content):
                            best_content = v
                walk(v)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(result_dict)
    return best_markdown or best_content


def extract_markdown_with_content_understanding(
    endpoint: str,
    key: str | None,
    api_version: str,
    analyzer_id: str,
    file_url: str,
) -> str:
    from azure.ai.contentunderstanding import ContentUnderstandingClient
    from azure.ai.contentunderstanding.models import AnalysisInput
    from azure.core.credentials import AzureKeyCredential
    from azure.identity import DefaultAzureCredential

    credential = AzureKeyCredential(key) if key else DefaultAzureCredential()
    client = ContentUnderstandingClient(endpoint=endpoint, credential=credential, api_version=api_version)

    poller = client.begin_analyze(
        analyzer_id=analyzer_id,
        inputs=[AnalysisInput(url=file_url)],
    )
    result = poller.result()
    result_dict = result.as_dict() if hasattr(result, "as_dict") else {}

    markdown = find_markdown_in_result(result_dict)
    if not markdown:
        raise RuntimeError("Content Understanding returned no markdown/content text.")

    return markdown


def translate_markdown_with_translator_gpt(
    endpoint: str,
    api_key: str,
    region: str | None,
    api_version: str,
    deployment: str,
    markdown: str,
    target_language_code: str,
    source_language_code: str | None = None,
) -> str:
    endpoint_base = endpoint.rstrip("/")
    lowered = endpoint_base.lower()
    if "/api/projects/" in lowered or ".services.ai.azure.com" in lowered:
        raise RuntimeError(
            "Translator requires the regional Cognitive Services endpoint, not a Foundry project endpoint. "
            "Use AZURE_TRANSLATOR_ENDPOINT=https://<resource-name>.cognitiveservices.azure.com/ "
            "and AZURE_TRANSLATOR_KEY=<translator-resource-key>."
        )
    headers = {
        "Ocp-Apim-Subscription-Key": api_key,
        "Content-Type": "application/json",
    }
    if region:
        headers["Ocp-Apim-Subscription-Region"] = region

    input_item = {"text": markdown}
    if source_language_code:
        input_item["language"] = source_language_code

    target = {
        "language": target_language_code,
    }
    if deployment:
        target["deploymentName"] = deployment

    body = {
        "inputs": [
            {
                **input_item,
                "targets": [target],
            }
        ],
    }

    url = f"{endpoint_base}/translator/text/translate?api-version={urllib.parse.quote(api_version)}"
    _, payload, _ = http_json_request("POST", url, headers, body=body, timeout=300)

    values = payload.get("value") or []
    if not values:
        raise RuntimeError(f"No value returned from Translator API: {payload}")
    translations = values[0].get("translations") or []
    if not translations:
        raise RuntimeError(f"No translations returned from Translator API: {payload}")
    translated_text = translations[0].get("text")
    if not isinstance(translated_text, str) or not translated_text.strip():
        raise RuntimeError(f"Translated text missing from Translator API response: {payload}")
    return translated_text


def read_config(args: argparse.Namespace) -> dict:
    shared_endpoint = first_env("AZURE_AI_SERVICE_ENDPOINT")
    shared_key = first_env("AZURE_AI_SERVICE_KEY")
    return {
        "document_path": args.document_path,
        "markdown_output_path": args.markdown_output_path,
        "target_language": args.target_language or os.getenv("TARGET_LANGUAGE", "mr"),
        "source_language": args.source_language or os.getenv("SOURCE_LANGUAGE"),
        "cu_endpoint": args.content_understanding_endpoint
        or first_env("AZURE_CONTENT_UNDERSTANDING_ENDPOINT")
        or shared_endpoint,
        "cu_key": args.content_understanding_key
        or first_env("CONTENT_UNDERSTANDING_KEY")
        or shared_key,
        "cu_api_version": args.content_understanding_api_version
        or os.getenv("AZURE_CONTENT_UNDERSTANDING_API_VERSION", "2025-11-01"),
        "cu_analyzer_id": args.content_understanding_analyzer_id
        or os.getenv("AZURE_CONTENT_UNDERSTANDING_ANALYZER_ID", "prebuilt-read"),
        "translator_endpoint": args.translator_endpoint
        or first_env("AZURE_TRANSLATOR_ENDPOINT", "AZURE_AI_TRANSLATOR_ENDPOINT")
        or shared_endpoint,
        "translator_key": args.translator_key
        or first_env("AZURE_TRANSLATOR_KEY", "AZURE_AI_TRANSLATOR_KEY")
        or shared_key,
        "translator_region": args.translator_region
        or first_env("AZURE_TRANSLATOR_REGION", "AZURE_AI_SERVICE_REGION"),
        "translator_api_version": args.translator_api_version
        or os.getenv("AZURE_TRANSLATOR_API_VERSION", "2026-06-06"),
        "translator_deployment": args.translator_deployment
        or os.getenv("AZURE_TRANSLATOR_DEPLOYMENT", "gpt-5.1"),
        "storage_connection_string": args.storage_connection_string
        or first_env(
            "AZURE_STORAGE_CONNECTION_STRING",
            "AZURE_STORAGE_CONNECTIONSTRING",
            "STORAGE_CONNECTION_STRING",
        ),
        "source_container": args.source_container or os.getenv("AZURE_SOURCE_CONTAINER", "source"),
        "markdown_container": args.markdown_container or os.getenv("AZURE_MARKDOWN_CONTAINER", "markdown"),
        "translated_container": args.translated_container or os.getenv("AZURE_TRANSLATED_CONTAINER", "translated"),
    }


def validate_config(config: dict) -> None:
    missing = []
    if not config["cu_endpoint"]:
        missing.append("AZURE_CONTENT_UNDERSTANDING_ENDPOINT")
    if not config["translator_endpoint"]:
        missing.append("AZURE_TRANSLATOR_ENDPOINT")
    if not config["translator_key"]:
        missing.append("AZURE_TRANSLATOR_KEY")
    if not config["storage_connection_string"]:
        missing.append("AZURE_STORAGE_CONNECTION_STRING")

    if missing:
        raise ValueError(
            "Missing required configuration: "
            + ", ".join(missing)
            + "\nProvide them as env vars or CLI args."
        )

    if not os.path.isfile(config["document_path"]):
        raise FileNotFoundError(f"Document not found: {config['document_path']}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Extract markdown with Azure Content Understanding, then translate markdown with Azure Translator GPT deployment."
    )
    parser.add_argument("--document-path", default="MihirDoc1.png", help="Local path to input document/image")
    parser.add_argument("--markdown-output-path", help="Local markdown output path (default: <input-filename>.md)")
    parser.add_argument("--target-language", help="Target language code, default: mr")
    parser.add_argument("--source-language", help="Optional source language code")

    parser.add_argument("--content-understanding-endpoint", help="Azure Content Understanding endpoint")
    parser.add_argument("--content-understanding-key", help="Azure Content Understanding key (optional if using DefaultAzureCredential)")
    parser.add_argument("--content-understanding-api-version", help="Content Understanding API version (default: 2025-11-01)")
    parser.add_argument("--content-understanding-analyzer-id", help="Analyzer ID (default: prebuilt-read)")

    parser.add_argument("--translator-endpoint", help="Azure Translator endpoint")
    parser.add_argument("--translator-key", help="Azure Translator key")
    parser.add_argument("--translator-region", help="Azure Translator resource region (optional but often required)")
    parser.add_argument("--translator-api-version", help="Azure Translator API version (default: 2026-06-06)")
    parser.add_argument("--translator-deployment", help="Translator deployment name (default: gpt-5.1)")

    parser.add_argument("--storage-connection-string", help="Azure Storage connection string")
    parser.add_argument("--source-container", help="Source container name (default: source)")
    parser.add_argument("--markdown-container", help="Markdown container name (default: markdown)")
    parser.add_argument("--translated-container", help="Translated output container name (default: translated)")
    args = parser.parse_args()

    load_dotenv()
    config = read_config(args)

    try:
        validate_config(config)
    except Exception as exc:
        print(f"[ERROR] {exc}")
        return 1

    try:
        from azure.core.exceptions import ResourceExistsError
        from azure.storage.blob import (
            BlobSasPermissions,
            BlobServiceClient,
            generate_blob_sas,
        )
        from azure.ai.contentunderstanding import ContentUnderstandingClient  # noqa: F401
        from azure.ai.contentunderstanding.models import AnalysisInput  # noqa: F401
        from azure.identity import DefaultAzureCredential  # noqa: F401
    except ImportError:
        print(
            "[ERROR] Missing Azure SDK packages. Install with:\n"
            "  pip install azure-ai-contentunderstanding azure-identity azure-storage-blob"
        )
        return 1

    try:
        account_name, account_key = parse_connection_string(config["storage_connection_string"])
        blob_service_client = BlobServiceClient.from_connection_string(config["storage_connection_string"])
    except Exception as exc:
        print(f"[ERROR] Could not connect to Azure Blob Storage: {exc}")
        return 1

    source_container_client = blob_service_client.get_container_client(config["source_container"])
    markdown_container_client = blob_service_client.get_container_client(config["markdown_container"])
    translated_container_client = blob_service_client.get_container_client(config["translated_container"])

    for container_client in (source_container_client, markdown_container_client, translated_container_client):
        try:
            container_client.create_container()
        except ResourceExistsError:
            pass

    document_filename = os.path.basename(config["document_path"])
    file_key = os.path.splitext(document_filename)[0]
    markdown_blob_name = f"{file_key}.md"
    translated_blob_name = f"{file_key}.md"
    local_markdown_path = config["markdown_output_path"] or markdown_blob_name

    with open(config["document_path"], "rb") as stream:
        source_container_client.upload_blob(name=document_filename, data=stream, overwrite=True)
    print(f"Uploaded source: {config['document_path']} -> {config['source_container']}/{document_filename}")

    source_file_sas = generate_blob_sas(
        account_name=account_name,
        container_name=config["source_container"],
        blob_name=document_filename,
        account_key=account_key,
        permission=BlobSasPermissions(read=True),
        expiry=datetime.now(timezone.utc) + timedelta(hours=4),
    )
    source_file_url = (
        f"https://{account_name}.blob.core.windows.net/{config['source_container']}/"
        f"{urllib.parse.quote(document_filename)}?{source_file_sas}"
    )

    try:
        markdown = extract_markdown_with_content_understanding(
            endpoint=config["cu_endpoint"],
            key=config["cu_key"],
            api_version=config["cu_api_version"],
            analyzer_id=config["cu_analyzer_id"],
            file_url=source_file_url,
        )
    except Exception as exc:
        print(f"[ERROR] Content Understanding markdown extraction failed: {exc}")
        return 1

    with open(local_markdown_path, "w", encoding="utf-8") as f:
        f.write(markdown)
    print(f"Saved markdown: {local_markdown_path}")

    with open(local_markdown_path, "rb") as stream:
        markdown_container_client.upload_blob(name=markdown_blob_name, data=stream, overwrite=True)
    print(f"Uploaded markdown: {local_markdown_path} -> {config['markdown_container']}/{markdown_blob_name}")

    try:
        translated_markdown = translate_markdown_with_translator_gpt(
            endpoint=config["translator_endpoint"],
            api_key=config["translator_key"],
            region=config["translator_region"],
            api_version=config["translator_api_version"],
            deployment=config["translator_deployment"],
            markdown=markdown,
            target_language_code=config["target_language"],
            source_language_code=config["source_language"],
        )
    except Exception as exc:
        print(f"[ERROR] Translator GPT translation failed: {exc}")
        return 1

    translated_container_client.upload_blob(
        name=translated_blob_name,
        data=translated_markdown.encode("utf-8"),
        overwrite=True,
    )
    print(
        f"Uploaded translated markdown -> "
        f"{config['translated_container']}/{translated_blob_name}"
    )

    print("\n=== Outputs ===")
    print(f"Source container: {config['source_container']}")
    print(f"Markdown container: {config['markdown_container']}")
    print(f"Translated container: {config['translated_container']}")
    print(f"Object key: {file_key}")
    print(f"Target language: {config['target_language']}")
    print(f"Translator deployment: {config['translator_deployment']}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
