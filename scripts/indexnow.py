"""Notify IndexNow about changed canonical pages after Pages publishes them."""
import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOST = "777xsz.shop"
SITE = f"https://{HOST}"
KEY = "777xszcde9364cf0b5b979753025461d"
KEY_URL = f"{SITE}/{KEY}.txt"
NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


def sitemap(data):
    result = {}
    for item in ET.fromstring(data).findall(NS + "url"):
        url = (item.findtext(NS + "loc") or "").strip()
        u = urllib.parse.urlsplit(url)
        if u.scheme != "https" or u.netloc != HOST or u.query or u.fragment:
            raise ValueError(f"Unexpected canonical URL: {url}")
        path = urllib.parse.unquote(u.path)
        if not path.startswith("/") or ".." in path.split("/") or path.startswith("//"):
            raise ValueError(f"Unexpected canonical path: {path}")
        result[url] = (path[1:] + "index.html" if path.endswith("/") else path[1:],
                       tuple((child.tag, (child.text or '').strip(),
                              tuple(sorted(child.attrib.items()))) for child in item))
    return result


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def changes(local, before, all_urls):
    if all_urls:
        return sorted(local)
    if not before or set(before) == {"0"}:
        return []
    changed = set(git("diff", "--no-renames", "--name-only", "-z", before, "HEAD")
                  .decode("utf-8").rstrip("\0").split("\0"))
    if "sitemap.xml" not in changed:
        return sorted(url for url, (path, _) in local.items() if path in changed)
    previous = sitemap(git("show", f"{before}:sitemap.xml"))
    return sorted(url for url in set(previous) | set(local)
                  if local.get(url) != previous.get(url)
                  or (url in local and local[url][0] in changed))


def fetch(url, nonce):
    request = urllib.request.Request(f"{url}?indexnow_check={nonce}",
                                     headers={"User-Agent": "777xsz-indexnow/1.0",
                                              "Cache-Control": "no-cache"})
    with urllib.request.urlopen(request, timeout=12) as response:
        return response.geturl(), response.read()


def ready(local, selected):
    expected = {}
    deleted = []
    for url in selected:
        u = urllib.parse.urlsplit(url)
        path = urllib.parse.unquote(u.path)
        file = ROOT / (path[1:] + "index.html" if path.endswith("/") else path[1:])
        if file.is_file():
            expected[url] = file.read_bytes()
        elif url in local:
            raise ValueError(f"Canonical URL has no checked-in page: {url}")
        else:
            deleted.append(url)

    for retry in range(20):
        nonce = int(time.time())
        try:
            if fetch(KEY_URL, nonce)[1].decode().strip() != KEY:
                raise ValueError("live key mismatch")
            if sitemap(fetch(f"{SITE}/sitemap.xml", nonce)[1]) != local:
                raise ValueError("live sitemap has not reached this revision")
            for url, content in expected.items():
                actual_url, actual = fetch(url, nonce)
                if actual_url.split("?")[0] != url or actual != content:
                    raise ValueError(f"live page has not reached this revision: {url}")
            for url in deleted:
                try:
                    actual_url, _ = fetch(url, nonce)
                    if actual_url.split("?")[0] == url:
                        raise ValueError(f"deleted URL is still served: {url}")
                except urllib.error.HTTPError as exc:
                    if exc.code not in (404, 410):
                        raise
            return
        except (OSError, ValueError, ET.ParseError) as exc:
            print(f"Pages publication check {retry + 1}: {exc}", flush=True)
            if retry < 19:
                time.sleep(12)
    raise SystemExit("Published Pages revision not confirmed; skipped IndexNow.")


def main():
    local = sitemap((ROOT / "sitemap.xml").read_bytes())
    selected = changes(local, os.environ.get("BEFORE", ""),
                       os.environ.get("ALL_URLS") == "true")
    if not selected:
        print("No changed canonical URLs; nothing submitted.")
        return
    ready(local, selected)
    payload = {"host": HOST, "key": KEY, "keyLocation": KEY_URL, "urlList": selected}
    request = urllib.request.Request("https://api.indexnow.org/indexnow",
                                     data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json; charset=utf-8"},
                                     method="POST")
    with urllib.request.urlopen(request, timeout=30) as response:
        if response.status not in (200, 202):
            raise SystemExit(f"Unexpected IndexNow HTTP status: {response.status}")
        print(f"IndexNow HTTP {response.status} URLs: {len(selected)}")


if __name__ == "__main__":
    main()
