#!/usr/bin/env python3
"""Merge a writing group's Substack feeds into one page and one combined RSS feed.

Standard library only. Run:  python build.py
Writers come from config.json ("feeds") plus, optionally, approved rows of a
published Google Sheet (config "sheet_csv_url" or env SHEET_CSV_URL).
"""
import csv
import email.utils
import html
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import quote, urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "docs")
ARCHIVE = os.path.join(ROOT, "data", "posts.json")
UA = "Mozilla/5.0 (writing-group-feed; +https://github.com)"
# Substack blocks requests from GitHub Actions' IP ranges with a 403. When
# set, feed fetches go through a small Cloudflare Worker relay instead (see
# worker/relay.js); unset (e.g. running locally), feeds are fetched directly.
RELAY_URL = os.environ.get("RELAY_URL", "")
RELAY_KEY = os.environ.get("RELAY_KEY", "")
NS = {
    "content": "http://purl.org/rss/1.0/modules/content/",
    "dc": "http://purl.org/dc/elements/1.1/",
}


# ---------- inputs ----------

def load_config():
    with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
        return json.load(f)


def fetch(url, timeout=20, via_relay=False, retries=3):
    headers = {"User-Agent": UA}
    target = url
    if via_relay and RELAY_URL and url.startswith("http"):
        target = f"{RELAY_URL}?url={quote(url, safe='')}"
        headers["X-Relay-Key"] = RELAY_KEY
    req = urllib.request.Request(target, headers=headers)
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            # Fetching 13 feeds through one relay in quick succession can
            # trip Substack's rate limit; back off and retry rather than
            # treating a 429 as a dead feed.
            if e.code == 429 and attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            raise


def feed_url(raw):
    """Turn any common Substack link into its /feed URL. Returns None if unusable."""
    raw = (raw or "").strip()
    if not raw:
        return None
    if raw.startswith("file://"):
        return raw  # local test fixtures
    if not re.match(r"^https?://", raw):
        raw = "https://" + raw
    u = urlparse(raw)
    host = u.netloc.lower().removeprefix("www.")
    path = u.path.rstrip("/")
    if host == "open.substack.com" and path.startswith("/pub/"):
        host = path.split("/")[2] + ".substack.com"
    elif host == "substack.com" and path.startswith("/@"):
        # Profile link: the publication almost always shares the handle.
        host = path[2:].split("/")[0] + ".substack.com"
    elif not host or "." not in host:
        return None
    return f"https://{host}/feed"


APPROVE_VALUES = {"yes", "y", "true", "x", "✓", "approved"}
REMOVE_VALUES = {"no", "n", "remove", "opt-out", "opt out", "optout", "stop"}


def sheet_feeds(csv_url):
    """(approved, opted_out) Substack URLs from a published Google Sheet (CSV).

    Two ways to opt out, both gated by the same "Approved" column meaning
    "confirmed": a dedicated opt-out question/column (its header has "opt" or
    "leave" in it) if the form has one, or - always available as a fallback -
    an existing member pasting their own link into the join box and the admin
    typing a REMOVE_VALUES entry (e.g. "remove") instead of "yes". Either way
    it excludes that URL even if it's hardcoded in config.json's feeds or was
    previously approved.
    """
    if not csv_url:
        return [], []
    try:
        text = fetch(csv_url).decode("utf-8-sig")
    except Exception as e:
        print(f"! sheet: {e}", file=sys.stderr)
        return [], []
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return [], []
    head = [h.strip().lower() for h in rows[0]]
    leave_col = next((i for i, h in enumerate(head) if "opt" in h or "leave" in h), None)
    url_col = next((i for i, h in enumerate(head)
                     if i != leave_col and ("substack" in h or "url" in h or "link" in h)), None)
    ok_col = next((i for i, h in enumerate(head) if "approved" in h), None)
    if url_col is None or ok_col is None:
        print("! sheet needs a Substack/URL column and an 'Approved' column", file=sys.stderr)
        return [], []
    approved, opted_out = [], []
    for r in rows[1:]:
        if len(r) <= max(i for i in (url_col, ok_col, leave_col) if i is not None):
            continue
        status = r[ok_col].strip().lower()
        confirmed = status in APPROVE_VALUES
        leave_url = r[leave_col].strip() if leave_col is not None and len(r) > leave_col else ""
        if leave_url:
            if confirmed:
                opted_out.append(leave_url)
            continue  # this row answered the opt-out question, not the join one
        if not r[url_col].strip():
            continue
        if confirmed:
            approved.append(r[url_col])
        elif status in REMOVE_VALUES:
            opted_out.append(r[url_col])
    return approved, opted_out


# ---------- parsing ----------

TAG_RE = re.compile(r"<[^>]+>")


def text_of(el, path):
    found = el.find(path, NS)
    return (found.text or "").strip() if found is not None and found.text else ""


def parse_date(s):
    try:
        return email.utils.parsedate_to_datetime(s).astimezone(timezone.utc)
    except Exception:
        return None


def parse_feed(xml_bytes, source):
    root = ET.fromstring(xml_bytes)
    ch = root.find("channel")
    if ch is None:
        raise ValueError("not an RSS feed")
    pub_name = text_of(ch, "title")
    pub_link = text_of(ch, "link")
    image = text_of(ch, "image/url")
    posts = []
    for it in ch.findall("item"):
        link = text_of(it, "link")
        if not link:
            continue
        body = text_of(it, "content:encoded")
        words = len(TAG_RE.sub(" ", html.unescape(body)).split()) if body else 0
        enc = it.find("enclosure")
        cover = enc.get("url") if enc is not None and (enc.get("type") or "").startswith("image") else ""
        d = parse_date(text_of(it, "pubDate"))
        posts.append({
            "link": link.split("?")[0],
            "title": html.unescape(text_of(it, "title")) or "(untitled)",
            "subtitle": html.unescape(TAG_RE.sub("", text_of(it, "description")))[:300],
            "author": text_of(it, "dc:creator") or pub_name,
            "publication": pub_name,
            "pub_link": pub_link,
            "pub_image": image,
            "cover": cover,
            "date": d.isoformat() if d else "",
            "minutes": max(1, round(words / 230)) if words else None,
            "source": source,
        })
    return {"name": pub_name, "link": pub_link, "image": image, "feed": source}, posts


# ---------- outputs ----------

def esc(s):
    return html.escape(s or "", quote=True)


def nice_date(iso):
    if not iso:
        return ""
    d = datetime.fromisoformat(iso)
    return f"{d.strftime('%b')} {d.day}, {d.year}"


def render_page(cfg, pubs, posts, built):
    names = sorted({p["name"] for p in pubs} | {p["publication"] for p in posts}, key=str.lower)
    boxes = "".join(f'<label><input type="checkbox" value="{esc(n)}"> {esc(n)}</label>' for n in names)

    rows, month = [], None
    for p in posts:
        d = datetime.fromisoformat(p["date"]) if p.get("date") else None
        m = d.strftime("%B %Y") if d else "Undated"
        if m != month:
            month = m
            rows.append(f'<h2 class="month">{esc(m)}</h2>')
        day = f'{d.strftime("%b")} {d.day}' if d else ""
        thumb = (f'<img src="{esc(p["cover"])}" alt="" loading="lazy">' if p.get("cover") else "<span></span>")
        rows.append(f"""<a class="row" href="{esc(p['link'])}" data-pub="{esc(p['publication'])}">
  <span class="day">{esc(day)}</span>
  <span><span class="t">{esc(p['title'])}</span><span class="who"> — {esc(p['author'])}</span></span>
  {thumb}
</a>""")

    title = esc(cfg.get("title", "Writing Group"))
    tagline = f'<p class="tag">{esc(cfg["tagline"])}</p>' if cfg.get("tagline") else ""
    join = ""
    if cfg.get("form_post_url") and cfg.get("form_entry"):
        join_box = f"""<form class="join" data-action="{esc(cfg['form_post_url'])}" data-entry="{esc(cfg['form_entry'])}">
<label for="sub">In the group? Paste your Substack here:</label>
<div><input id="sub" type="text" inputmode="url" autocomplete="off" placeholder="yourname.substack.com" required><button>Add</button></div>
<p class="msg" aria-live="polite"></p></form>"""
    elif cfg.get("form_url"):
        join_box = ""
        join = f' &middot; <a href="{esc(cfg["form_url"])}">add your substack</a>'
    else:
        join_box = ""
    leave_box = ""
    if cfg.get("form_post_url") and cfg.get("leave_form_entry"):
        leave_box = f"""<form class="join leave" data-action="{esc(cfg['form_post_url'])}" data-entry="{esc(cfg['leave_form_entry'])}">
<label for="leave">Want out? Paste your Substack here:</label>
<div><input id="leave" type="text" inputmode="url" autocomplete="off" placeholder="yourname.substack.com" required><button>Remove</button></div>
<p class="msg" aria-live="polite"></p></form>"""
    links = (f'<p class="links">“I hate algorithmic feeds, but want to easily discover and support '
              f'Substack posts written by Olive Tree members”</p>'
              f'<p class="links">Here is a lightweight attempt to cut through the noise.</p>'
              f'<details class="about"><summary>What is this?</summary>'
              f'<p class="links">This page is a feed that’s continually updated with links to Substack '
              f'posts by Olive Tree members. This way, you can discover writing here and support them on '
              f'Substack easily.</p></details>'
              f'<details class="about"><summary>How this works?</summary>'
              f'<p class="links">Substack publishes an RSS feed for every publication’s ~20 most recent '
              f'posts (you can see yours by adding "/feed" to your publication URL). You can read '
              f'someone’s posts in a distraction-free environment by pasting their RSS feed URL into an '
              f'RSS reader app like NetNewsWire. The downside is that Substack does not track engagement '
              f'metrics for Substack posts read outside its app or email (sigh). The workaround: this '
              f'page simply subscribes to everyone’s RSS feed. However, instead of rendering the post '
              f'within this page, it hyperlinks the original Substack posts.</p></details>'
              f'<p class="links">P.S.: For those who use RSS reader apps, I created an RSS feed for this '
              f'page (accomplishing the same thing). You can use <a href="feed.xml">this link</a>'
              f'{join}.</p>')
    return f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="alternate" type="application/rss+xml" title="{title}" href="feed.xml">
<style>
body {{ margin:0; background:#fff; color:#111; font:18px/1.45 "Times New Roman", Times, serif; }}
.wrap {{ max-width:620px; margin:0 auto; padding:40px 18px 60px; }}
h1 {{ font-size:1.6rem; font-weight:normal; margin:0; }}
.tag {{ margin:4px 0 0; font-style:italic; }}
a {{ color:inherit; }}
a:hover {{ color:#b3261e; }}
.links {{ margin:16px 0 0; font-style:italic; color:#666; }}
.about {{ margin:16px 0 0; }}
.about summary {{ cursor:pointer; list-style:none; display:inline-block; border-bottom:1px solid currentColor; }}
.about summary::-webkit-details-marker {{ display:none; }}
.about summary::before {{ content:"▸ "; font-size:.8em; }}
.about[open] summary::before {{ content:"▾ "; }}
.about .links {{ font-style:normal; }}
.pick {{ margin:22px 0 4px; font-size:.95rem; }}
.pick summary {{ cursor:pointer; list-style:none; display:inline-block; border-bottom:1px solid currentColor; }}
.pick summary::-webkit-details-marker {{ display:none; }}
.pick summary::after {{ content:" ▾"; font-size:.8em; }}
.pick[open] summary::after {{ content:" ▴"; }}
.pick .menu {{ margin-top:12px; padding:6px 0; border-top:1px solid #111; border-bottom:1px solid #111; }}
.pick input {{ accent-color:#111; margin:0 8px 0 0; vertical-align:-1px; }}
.pick label {{ display:block; padding:5px 0; cursor:pointer; }}
.pick .clear {{ font:italic .9rem "Times New Roman", Times, serif; background:none; border:0; padding:6px 0 2px; color:#666; text-decoration:underline; cursor:pointer; }}
.month {{ font:600 .72rem/1 ui-monospace, Menlo, Consolas, monospace; letter-spacing:.08em; text-transform:uppercase; color:#b3261e; margin:32px 0 10px; }}
.row {{ display:grid; grid-template-columns:3.6rem 1fr 56px; gap:.7rem; align-items:start; padding:8px 0; text-decoration:none; }}
.row img {{ width:56px; height:56px; object-fit:cover; display:block; filter:grayscale(.15); }}
.row:hover .t {{ text-decoration:underline; }}
.t::after {{ content:"↗"; margin-left:.25em; font-size:.75em; color:#999; display:inline-block; transition:transform .12s; }}
.row:hover .t::after {{ color:#b3261e; transform:translate(2px,-2px); }}
.day {{ font:.78rem/1.9 ui-monospace, Menlo, Consolas, monospace; color:#888; }}
.who {{ color:#666; }}
.hidden {{ display:none; }}
.joinwrap {{ display:flex; flex-wrap:wrap; gap:28px; margin:18px 0 24px; }}
.join {{ flex:1 1 220px; margin:0; }}
.join label {{ display:block; font-style:italic; margin-bottom:6px; }}
.join div {{ display:flex; gap:8px; }}
.join input {{ flex:1; min-width:0; font:inherit; font-size:1rem; padding:4px 2px; border:0; border-bottom:1px solid #999; border-radius:0; background:transparent; color:inherit; }}
.join input:focus {{ outline:0; border-color:#111; }}
.join button {{ font:600 .8rem ui-monospace, Menlo, Consolas, monospace; padding:0 14px; border:1px solid #111; border-radius:0; background:#111; color:#fff; cursor:pointer; }}
.join .msg {{ font:.78rem ui-monospace, Menlo, Consolas, monospace; color:#666; min-height:1.2em; margin:6px 0 0; }}
footer {{ margin-top:28px; padding-top:10px; border-top:1px solid #111; font:.78rem/1.6 ui-monospace, Menlo, Consolas, monospace; color:#666; }}
@media (prefers-color-scheme: dark) {{
  body {{ background:#111; color:#ddd; }} .who, footer, .links {{ color:#999; }} footer {{ border-color:#ddd; }}
  .month, a:hover {{ color:#ff8a80; }} .pick .clear {{ color:#999; }}
  .join input, .join button {{ border-color:#666; }} .join input:focus {{ border-color:#ddd; }}
  .join button {{ border-color:#ddd; background:#ddd; color:#111; }}
  .pick .menu {{ border-color:#ddd; }}
}}
</style></head>
<body><div class="wrap">
<h1>{title}</h1>
{tagline}
{links}
{f'<details class="about"><summary>Want to join or opt out?</summary>'
 f'<div class="joinwrap">{join_box}{leave_box}</div></details>' if join_box or leave_box else ''}
<details class="pick"><summary>Reading: everyone</summary>
<div class="menu">{boxes}<button class="clear" type="button">show everyone</button></div></details>
<main>{''.join(rows) or '<p>Nothing yet.</p>'}</main>
<footer>{len(names)} writers &middot; updated {esc(built.strftime('%b %d, %H:%M UTC'))}</footer>
</div>
<script>
const pick = document.querySelector('.pick'), sum = pick.querySelector('summary');
const boxes = [...pick.querySelectorAll('input')], rows = document.querySelectorAll('.row'), months = document.querySelectorAll('.month');
function apply(save) {{
  const on = boxes.filter(b => b.checked).map(b => b.value);
  rows.forEach(r => r.classList.toggle('hidden', on.length > 0 && !on.includes(r.dataset.pub)));
  months.forEach(m => {{  // hide month headings with nothing under them
    let n = m.nextElementSibling, any = false;
    while (n && !n.classList.contains('month')) {{ if (!n.classList.contains('hidden')) any = true; n = n.nextElementSibling; }}
    m.classList.toggle('hidden', !any);
  }});
  sum.textContent = 'Reading: ' + (on.length === 0 ? 'everyone' : on.length === 1 ? on[0] : on.length + ' publications');
  if (save) try {{ localStorage.setItem('picked', JSON.stringify(on)); }} catch (e) {{}}
}}
boxes.forEach(b => b.addEventListener('change', () => apply(true)));
pick.querySelector('.clear').addEventListener('click', () => {{ boxes.forEach(b => b.checked = false); apply(true); pick.open = false; }});
try {{ const saved = JSON.parse(localStorage.getItem('picked') || '[]'); boxes.forEach(b => b.checked = saved.includes(b.value)); }} catch (e) {{}}
apply(false);
document.querySelectorAll('.join').forEach(join => join.addEventListener('submit', async e => {{
  e.preventDefault();
  const input = join.querySelector('input'), msg = join.querySelector('.msg'), v = input.value.trim();
  if (!/^(https?:\/\/)?[\w.-]+\.[a-z]{{2,}}(\/\S*)?$/i.test(v) && !/substack\.com\/@\w+/i.test(v)) {{ msg.textContent = "That doesn't look like a link."; return; }}
  msg.textContent = 'Sending…';
  try {{
    await fetch(join.dataset.action, {{ method: 'POST', mode: 'no-cors', body: new URLSearchParams({{ [join.dataset.entry]: v }}) }});
    input.value = '';
    msg.textContent = join.classList.contains('leave')
      ? "Got it. You'll be removed once it's confirmed."
      : "Got it. You'll show up here once it's approved.";
  }} catch (err) {{ msg.textContent = "Couldn't send. Try again in a minute."; }}
}}));
</script>
</body></html>
"""


def render_rss(cfg, posts, built, limit=50):
    rss = ET.Element("rss", {"version": "2.0", "xmlns:dc": NS["dc"]})
    ch = ET.SubElement(rss, "channel")
    ET.SubElement(ch, "title").text = cfg.get("title", "Writing Group")
    ET.SubElement(ch, "link").text = cfg.get("site_url") or ""
    ET.SubElement(ch, "description").text = cfg.get("tagline", "")
    ET.SubElement(ch, "lastBuildDate").text = email.utils.format_datetime(built)
    for p in posts[:limit]:
        it = ET.SubElement(ch, "item")
        ET.SubElement(it, "title").text = p["title"]
        ET.SubElement(it, "link").text = p["link"]
        ET.SubElement(it, "guid").text = p["link"]
        ET.SubElement(it, "dc:creator").text = f'{p["author"]} ({p["publication"]})'
        ET.SubElement(it, "description").text = p.get("subtitle", "")
        if p.get("date"):
            ET.SubElement(it, "pubDate").text = email.utils.format_datetime(datetime.fromisoformat(p["date"]))
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(rss, encoding="utf-8")


# ---------- main ----------

def main():
    cfg = load_config()
    approved, opted_out = sheet_feeds(os.environ.get("SHEET_CSV_URL") or cfg.get("sheet_csv_url"))
    raw = cfg.get("feeds", []) + approved
    excluded = {u for u in map(feed_url, opted_out) if u}
    feeds = list(dict.fromkeys(f for f in map(feed_url, raw) if f and f not in excluded))

    archive = {}
    if os.path.exists(ARCHIVE):
        with open(ARCHIVE, encoding="utf-8") as f:
            archive = {p["link"]: p for p in json.load(f)}

    pubs, failed = [], []
    for i, url in enumerate(feeds):
        if i and url.startswith("http"):
            time.sleep(0.5)  # spread requests out so the relay doesn't trip Substack's rate limit
        try:
            pub, posts = parse_feed(fetch(url, via_relay=True), url)
        except Exception as e:
            failed.append(url)
            print(f"! {url}: {e}", file=sys.stderr)
            continue
        pubs.append(pub)
        for p in posts:
            archive[p["link"]] = p  # newest copy wins (edits to titles etc.)
        print(f"ok {pub['name']}: {len(posts)} posts")

    # Drop archived posts from writers no longer listed (removed or unapproved).
    keep = set(feeds)
    posts = sorted((p for p in archive.values() if p.get("source") in keep),
                   key=lambda p: p.get("date") or "", reverse=True)

    built = datetime.now(timezone.utc)
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(os.path.dirname(ARCHIVE), exist_ok=True)
    with open(ARCHIVE, "w", encoding="utf-8") as f:
        json.dump(posts, f, ensure_ascii=False, indent=1)
    with open(os.path.join(OUT, "index.html"), "w", encoding="utf-8") as f:
        f.write(render_page(cfg, pubs, posts, built))
    with open(os.path.join(OUT, "feed.xml"), "wb") as f:
        f.write(render_rss(cfg, posts, built))
    open(os.path.join(OUT, ".nojekyll"), "w").close()
    print(f"built {len(posts)} posts from {len(pubs)} writers; {len(failed)} failed")
    # Fail the run only if everything failed (e.g. network outage), so one bad feed never blocks updates.
    if feeds and not pubs:
        sys.exit(1)


if __name__ == "__main__":
    main()
