# Monthly refresh

## TL;DR

```
1. Drop fresh statement PDFs into:
     data/statements/cimb/CC_Statement_<Month><Year>_*.pdf
     data/statements/bri/<num>_Billing_Statement_3400.pdf

2. In your normal Chrome:
   - Log in to Shopee → click 📦 Shopee bookmarklet on /user/purchase/
   - Log in to Tokopedia → click 🛒 Tokopedia bookmarklet on /order-list

3. Move downloads + run pipeline:
     ./intake.sh
     .venv/bin/python analyze.py
     open output/report.html
```

## One-time setup

1. **Install bookmarklets** — open `bookmarklets/install.html` in Chrome,
   drag both yellow buttons to your bookmark bar.

## Why bookmarklets, not headless scraping

Shopee's Web Application Firewall (Akamai/anti-bot) returns error 90309999
when called from a Playwright/Selenium browser, even with valid cookies +
matching User-Agent. Running the same JS from your *normal* Chrome's page
context bypasses this — the request looks identical to clicking the page's
own UI.

## When something breaks

| Symptom | Fix |
|---|---|
| Bookmarklet does nothing | Open DevTools (⌥⌘I) → Console — error will print there. |
| Shopee API error 90309999 | You're not on `shopee.co.id/user/purchase/`. Navigate there first, then click the bookmarklet. |
| Tokopedia HTTP 403/410 | Akamai cookie expired. Refresh the order-list page, then click again. |
| `intake.sh` says "nothing to move" | Files weren't downloaded — check ~/Downloads or re-run the bookmarklet. |
| BRI parser fails | BRI changed PDF layout. Run `.venv/bin/python -m parsers.bri data/statements/bri/<file>.pdf` to debug. |
| New merchant in `output/uncategorized.csv` | Add a regex line in `categories.yaml` and re-run `analyze.py`. |
| Bank totals don't match report | Audit footer in the report shows parsed vs bank totals. >0.5% gap = parser bug. |

## Data layout

```
familyfinancials/
  bookmarklets/
    shopee.js               # readable source
    tokopedia.js
    build.py                # generates install.html from the .js sources
    install.html            # open this and drag buttons to bookmark bar
  data/
    statements/
      cimb/   CC_Statement_<MMM><YYYY>_*.pdf
      bri/    <num>_Billing_Statement_3400.pdf       (password: <redacted — see BRI_PDF_PASSWORD in .env>)
    marketplace/
      shopee_orders.json
      tokopedia_orders.json
  output/
    report.html             # the dashboard
    transactions.csv        # all cleaned rows
    uncategorized.csv       # rows the categorize rules didn't match
  intake.sh                 # ~/Downloads/*.json → data/marketplace/
```

## What's NOT automated

- **Statement PDFs** — banks don't expose APIs. Download from CIMB Octo /
  BRI BRImo apps each month and drop into `data/statements/<bank>/`.
- **PDF passwords** — BRI password is read from the `BRI_PDF_PASSWORD` env
  var (loaded from `.env`). If the bank changes it, update `.env`.
- **Multiple Shopee accounts in same browser** — log out / switch user
  between bookmarklet clicks.
