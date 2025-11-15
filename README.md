# Dynamic QR Link Maker

This project provides a FastAPI-based service for creating dynamic QR codes linked to short URLs. Each user receives an API key that must be provided when managing short links. The service stores UTM parameters, tracks scans, and exposes endpoints for downloading QR codes as PNG or SVG files.

## Requirements

Install dependencies with:

```bash
pip install -r requirements.txt
```

## Running the server

```bash
uvicorn app.main:app --reload
```

The automatic documentation is available at `http://127.0.0.1:8000/docs` once the server is running.

## API overview

1. **Create a user**
    ```bash
    curl -X POST http://127.0.0.1:8000/users \
         -H "Content-Type: application/json" \
         -d '{"username": "demo", "email": "demo@example.com"}'
    ```
    The response contains the API key used in subsequent requests.

2. **Create a short link**
    ```bash
    curl -X POST http://127.0.0.1:8000/short-links \
         -H "Content-Type: application/json" \
         -H "X-API-Key: <API_KEY>" \
         -d '{
               "target_url": "https://example.com/pricing",
               "utm_source": "newsletter",
               "utm_medium": "email",
               "utm_campaign": "spring"
             }'
    ```
    The response returns the short URL and download links for PNG/SVG QR codes.

3. **Serve the QR code**
    - Download PNG: `GET /qr/{slug}.png`
    - Download SVG: `GET /qr/{slug}.svg`

4. **Redirect endpoint**
    - `GET /s/{slug}` automatically appends UTM parameters, records the scan, and redirects to the destination.

5. **Stats for a link**
    ```bash
    curl http://127.0.0.1:8000/short-links/{slug}/stats -H "X-API-Key: <API_KEY>"
    ```

The stats endpoint returns total scans and detailed metadata for each visit.
