"""Build the single-file app from id-finder.html + id-finder-settings.html + id-finder-core.js + id-finder.css.

Usage (from the repo root):  python3 tools/build_single.py
Writes: txt/id-finder-all.txt, txt/ID.html and desktop/app/index.html (used by the Windows app).
"""
import os, re, sys
root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
css=open(root+'/id-finder.css', encoding='utf-8').read(); core=open(root+'/id-finder-core.js', encoding='utf-8').read()
def parts(p):
    s=open(p, encoding='utf-8').read()
    return re.search(r'<main>\n(.*?)</main>',s,re.S).group(1), re.findall(r'<script>\n(.*?)</script>',s,re.S)[-1]
sm,ss=parts(root+'/id-finder-settings.html'); um,us=parts(root+'/id-finder.html')
for a,b in [('href="id-finder.html"','href="#"'),('href="id-finder-settings.html"','href="#settings"')]:
    sm=sm.replace(a,b); um=um.replace(a,b)
html=f'''<!doctype html>
<html lang="en" dir="ltr" translate="no">
<head>
<meta charset="utf-8">
<meta name="google" content="notranslate">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ID Finder</title>
<!-- One file with two screens: Enter F (default) and Settings (#settings).
     Save this file with a .html extension and open it in a browser. -->
<style>
{css}</style>
</head>
<body>
<main>
<div id="viewUser" class="hidden">
{um}</div>
<div id="viewSettings" class="hidden">
{sm}</div>
</main>

<script>
{core}</script>
<script>
(function () {{
  "use strict";
  var isSettings = location.hash === "#settings";
  document.getElementById(isSettings ? "viewSettings" : "viewUser").classList.remove("hidden");
  // Switching screens reloads the page so each screen reads the latest saved data.
  window.addEventListener("hashchange", function () {{ location.reload(); }});
  if (isSettings) {{
    /* ===== Settings screen ===== */
{ss}  }} else {{
    /* ===== Enter F screen ===== */
{us}  }}
}})();
</script>
</body>
</html>
'''
for out in ("txt/id-finder-all.txt", "txt/ID.html", "desktop/app/index.html"):
    path = os.path.join(root, out)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    print("wrote", out)
