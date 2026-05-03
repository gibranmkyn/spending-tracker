"""Generate install.html with draggable bookmarklet links from the .js sources."""
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
HTML = HERE / "install.html"

BOOKMARKLETS = [
    ("Shopee → JSON", "shopee.js", "📦"),
    ("Tokopedia → JSON", "tokopedia.js", "🛒"),
]


def js_to_bookmarklet(js: str) -> str:
    # Strip any leading shebang-ish doc comment so the IIFE runs cleanly.
    # Wrap in void() to suppress navigation if the IIFE returns a value.
    body = f"void(function(){{{js}}})()"
    # Browsers tolerate quite a lot un-encoded; we encode only the truly unsafe ones.
    return "javascript:" + quote(body, safe="(){}[]'/?+=:&,.;<>|*!@$_-#%^*~`")


def main():
    parts = []
    for label, src, emoji in BOOKMARKLETS:
        js = (HERE / src).read_text()
        url = js_to_bookmarklet(js)
        parts.append(f'''
        <li>
          <a class="bm" href="{url}">{emoji} {label}</a>
          <span class="hint">drag to your bookmark bar</span>
        </li>''')

    HTML.write_text(f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Install familyfinancials bookmarklets</title>
<style>
  body {{ font: 16px/1.5 -apple-system, BlinkMacSystemFont, system-ui, sans-serif; max-width: 720px; margin: 40px auto; padding: 0 20px; color: #222; }}
  h1 {{ font-size: 22px; margin-bottom: 8px; }}
  ol li, ul li {{ margin: 12px 0; }}
  a.bm {{
    display: inline-block; padding: 10px 16px; background: #ffd83d; color: #222;
    border-radius: 6px; font-weight: 600; text-decoration: none;
    border: 1px solid #c9a700;
  }}
  .hint {{ color: #888; margin-left: 8px; font-size: 14px; }}
  code {{ background: #f3f3f3; padding: 1px 6px; border-radius: 3px; }}
  .step {{ background: #f7f7f7; padding: 12px 16px; border-radius: 6px; margin: 12px 0; }}
</style>
</head>
<body>
<h1>familyfinancials bookmarklets</h1>
<p>One-click order export from Shopee + Tokopedia, runs in your normal Chrome.</p>

<h2>Install</h2>
<ol>
  <li>Make sure your bookmark bar is visible (<code>⌘⇧B</code> in Chrome).</li>
  <li>Drag each yellow button below to the bookmark bar:
    <ul>{''.join(parts)}</ul>
  </li>
</ol>

<h2>Use</h2>
<div class="step">
  <strong>Shopee:</strong> log in → go to
  <code>https://shopee.co.id/user/purchase/</code> → click 📦 Shopee → JSON.
  Browser downloads <code>shopee_orders.json</code>.
</div>
<div class="step">
  <strong>Tokopedia:</strong> log in → go to
  <code>https://www.tokopedia.com/order-list</code> → click 🛒 Tokopedia → JSON.
  Browser downloads <code>tokopedia_orders.json</code>.
</div>
<div class="step">
  <strong>Move the files into the project:</strong>
  <pre>cd ~/Documents/workdoc/familyfinancials &amp;&amp; ./intake.sh</pre>
  Then run <code>.venv/bin/python analyze.py</code>.
</div>

<h2>Re-build</h2>
<pre>python bookmarklets/build.py</pre>
</body>
</html>
""")
    print(f"Wrote {HTML}")


if __name__ == "__main__":
    main()
