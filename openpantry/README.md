# openPantry

Your own ingredient and recipe database. Scan or type a product, check the numbers against the label, and keep a clean copy.
Built to feed openNutrition's "Mine" list. Claude can help, but nothing requires it.

## Status

Step 1 of the plan: ingredient entry with label check and warnings. No sign-in, sync, scanning or recipes yet.

- Label values per serving are converted to per 100 g or ml.
- Warnings flag identical protein, carbs and sugars, calories that disagree with the macros, sugars above carbs, and missing fields.
- Barcodes are stored as the 13-digit and 12-digit forms so any scan matches.
- Export everything as JSON at `/api/export`.

## Run

```
pip install -r requirements.txt
uvicorn app.main:app --port 8000
```

Or with Docker: `docker build -t openpantry . && docker run -p 8000:8000 -v pantry:/data openpantry`

## Test

```
pip install pytest
pytest -q
```
