"""Build a copy of the website for its own domain (e.g. GitHub Pages on hetzeemonster.be).

    python scripts/build_site.py --api https://home.hetzeemonster.be \
        --domain hetzeemonster.be --out ../hetzeemonster-site

- copies custom_components/gastpagina/site/ to --out (overwriting those files);
- adds <meta name="gastpagina-api"> so the booking form talks to Home Assistant,
  and a Content-Security-Policy that allows exactly that one API origin;
- fetches every img/ file the pages refer to but the repo lacks (the photos) from
  --photos (default: <api>/verhuur/), unless it is already in --out;
- writes CNAME (for GitHub Pages) when --domain is given.

In gastpagina.yaml, list the site under `verhuur: websites:` so the API answers it.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import shutil
import urllib.request

SITE = Path(__file__).resolve().parent.parent / "custom_components" / "gastpagina" / "site"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", required=True, help="https://home.example.be")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--domain", help="custom domain, written to CNAME")
    parser.add_argument("--photos", help="where to fetch missing img/ files from")
    args = parser.parse_args()
    api = args.api.rstrip("/")
    if not re.fullmatch(r"https://[a-z0-9.-]+(:\d+)?", api):
        parser.error("--api must be https://host")
    photos = (args.photos or api + "/verhuur/").rstrip("/") + "/"
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    shutil.copytree(SITE, out, dirs_exist_ok=True)

    csp = (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        f"script-src 'self'; font-src 'self'; connect-src 'self' {api}; object-src 'none'; "
        "base-uri 'self'; form-action 'self'"
    )
    head = (
        f'<meta name="gastpagina-api" content="{api}">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{csp}">\n'
    )
    wanted: set[str] = set()
    for page in out.glob("*.html"):
        html = page.read_text(encoding="utf-8")
        html = re.sub(
            r'<meta (?:name="gastpagina-api"|http-equiv="Content-Security-Policy")[^>]*>\n?',
            "",
            html,
        )
        html = html.replace('<meta charset="utf-8">\n', '<meta charset="utf-8">\n' + head, 1)
        page.write_text(html, encoding="utf-8")
        wanted |= set(re.findall(r'["\'(](img/[A-Za-z0-9._/-]+)', html))
    for css in out.glob("css/*.css"):
        wanted |= {
            "img/" + m for m in re.findall(r"url\(\.\./img/([A-Za-z0-9._/-]+)\)", css.read_text())
        }

    for rel in sorted(wanted):
        target = out / rel
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(photos + rel, timeout=30) as resp:  # noqa: S310 - https only
            target.write_bytes(resp.read())
        print("fetched", rel)

    if args.domain:
        (out / "CNAME").write_text(args.domain + "\n")
    print("site ready in", out)


if __name__ == "__main__":
    main()
