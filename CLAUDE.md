# Olive Tree Writing Club feed

A static site that merges the writing club's Substack RSS feeds into one page and one combined RSS feed (`docs/feed.xml`). A GitHub Action (`.github/workflows/build.yml`) runs `build.py` every 3 hours, commits `docs/` and `data/`, and GitHub Pages serves `docs/`.

## How it works
- `config.json`: title, tagline, the list of feeds, and the sign-up form settings (`form_post_url`, `form_entry`, `sheet_csv_url`).
- Writers come from `feeds` in the config plus approved rows of a published Google Sheet (env `SHEET_CSV_URL`, a column whose header contains "substack"/"url", and an "Approved" column). The same column doubles as opt-out: a value in `REMOVE_VALUES` (`build.py`) excludes that URL from the build even if it's hardcoded in `feeds` or was previously approved. Same paste box both ways - an existing member opts out by pasting their own link, then the admin types e.g. `remove` instead of `yes`.
- `data/posts.json` archives every post ever seen, keyed by link, so the archive outlives each feed's roughly 20-item window. Posts from writers no longer listed are dropped.
- The "paste your Substack" box POSTs to Google Forms' `formResponse` with `mode: 'no-cors'` (no response is readable; success can only be checked in the Sheet).
- The writer filter is a `<details>` checklist; the selection is saved in localStorage.
- Substack returns 403 to GitHub Actions' IP ranges, so feed fetches (not the Sheet CSV fetch) go through `worker/relay.js`, a Cloudflare Worker, when env `RELAY_URL`/`RELAY_KEY` are set. Unset, `fetch()` goes direct — that's what local runs do. See `worker/relay.js` for deploy notes.
- No OPML/per-writer-feed export, intentionally: each writer's own Substack feed ships full post content, so subscribing to it directly (instead of clicking through from this page or the teaser-only `feed.xml`) costs that writer a page view. Don't re-add an OPML export without raising this tradeoff first.

## Constraints
- Python standard library only. No dependencies.
- The page is rendered from an f-string in `render_page`: CSS/JS braces are doubled (`{{ }}`). Don't put backslash escapes like `\25BE` or `\00a0` in it, because Python turns them into control characters. Use the literal character (▾, ↗) instead.
- One bad feed must never fail the build. Only exit non-zero if every feed fails.

## Design: it should not look AI-made
Plain and hand-made, like a magazine's contents page: white background, Times, black text, one red accent (month headings, hover), monospace for dates and the footer. Posts are grouped under month headings, one per row: date / title ↗ — author / small square cover. No cards, pill buttons, rounded corners, drop shadows, gradients, cream-and-olive palettes, or upbeat marketing copy. The dropdown opens inline and pushes content down.

## Testing
Substack may be unreachable from sandboxed environments. To test layout, point `feeds` at local `file://` RSS fixtures in a scratch copy of the repo, run `python build.py`, and open `docs/index.html`. Don't commit fixtures or a modified config.
