# Book Translation Pipeline

Python pipeline that:
1. Uploads source document to Azure Blob (`source` container)
2. Extracts markdown with Azure Content Understanding (`prebuilt-read`)
3. Stores markdown in Blob (`markdown` container)
4. Translates markdown using Azure Translator + `gpt-5.1`
5. Stores translated markdown in Blob (`translated` container)

## Architecture

![Document Processing Architecture](docprocessing_architecture.png)

## Project Files

- `translate_document.py`: End-to-end pipeline (extract + translate + store)
- `test_translation_live.py`: Single live Translator API test call
- `docprocessing_architecture.png`: Architecture diagram

## Requirements

- Python 3.9+
- Azure resources/keys for:
  - Content Understanding
  - Translator (Cognitive Services endpoint)
  - Blob Storage

Install dependencies:

```bash
python -m pip install azure-ai-contentunderstanding azure-identity azure-storage-blob
```

## Environment Variables

### Required

```bash
export AZURE_CONTENT_UNDERSTANDING_ENDPOINT="https://<cu-resource>.services.ai.azure.com/"
export CONTENT_UNDERSTANDING_KEY="<cu-key>"

export AZURE_TRANSLATOR_ENDPOINT="https://<translator-resource>.cognitiveservices.azure.com/"
export AZURE_TRANSLATOR_KEY="<translator-key>"
export AZURE_TRANSLATOR_REGION="<translator-region>"

export AZURE_STORAGE_CONNECTION_STRING="DefaultEndpointsProtocol=https;AccountName=...;AccountKey=...;EndpointSuffix=core.windows.net"
```

### Optional (defaults shown)

```bash
export AZURE_CONTENT_UNDERSTANDING_API_VERSION="2025-11-01"
export AZURE_CONTENT_UNDERSTANDING_ANALYZER_ID="prebuilt-read"

export AZURE_TRANSLATOR_API_VERSION="2026-06-06"
export AZURE_TRANSLATOR_DEPLOYMENT="gpt-5.1"

export TARGET_LANGUAGE="mr"
export SOURCE_LANGUAGE="en"

export AZURE_SOURCE_CONTAINER="source"
export AZURE_MARKDOWN_CONTAINER="markdown"
export AZURE_TRANSLATED_CONTAINER="translated"
```

### Shared fallback vars

If you use a shared key/endpoint model, script also accepts:

- `AZURE_AI_SERVICE_ENDPOINT`
- `AZURE_AI_SERVICE_KEY`
- `AZURE_AI_SERVICE_REGION`

## Run Full Pipeline

```bash
python3 translate_document.py --document-path MihirDoc1.png
```

Useful flags:

```bash
python3 translate_document.py \
  --document-path MihirDoc1.png \
  --target-language mr \
  --source-language en \
  --translator-api-version 2026-06-06 \
  --translator-deployment gpt-5.1
```

## Run Live Translator Test Only

```bash
python3 test_translation_live.py --debug
```

`--debug` prints:
- exact request URL
- headers (with key masked)
- JSON payload

## Important Endpoint Note

For Translator, use regional Cognitive Services endpoint:

- Correct: `https://<resource>.cognitiveservices.azure.com/`
- Wrong for Translator API: `https://<resource>.services.ai.azure.com/api/projects/...`

Using Foundry project endpoint for Translator returns `401` or `404`.
