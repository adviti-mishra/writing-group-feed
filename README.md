# Olive Tree Writing Club feed

One page and one combined RSS feed with every post from the group's Substacks.
A GitHub Action rebuilds it every 3 hours. No server to run, no cost.

**What it publishes** (in `docs/`, served by GitHub Pages):

- `index.html`: posts newest first, with buttons to filter by writer
- `feed.xml`: one combined RSS feed for reader apps (latest 50 posts) — a teaser only
  (title + short blurb) per post, so reading it still means clicking through to the
  writer's own Substack page

There's deliberately no OPML/per-writer-feed export: that would let people subscribe to
each writer's native Substack feed directly, which ships full post content inline and
cuts down the page views each writer gets from people actually visiting their site.

`data/posts.json` keeps every post it has ever seen, so the archive grows past
the roughly 20 posts each Substack feed holds.

## Setup (about 10 minutes)

1. Make a new GitHub repo and upload these files (keep the `.github` folder).
2. **Settings → Actions → General → Workflow permissions:** pick *Read and write*.
3. **Deploy the fetch relay** (Substack returns 403 to GitHub Actions' IP ranges, so feeds are fetched through a small Cloudflare Worker instead of directly):
   - At [dash.cloudflare.com](https://dash.cloudflare.com) (free account), **Workers & Pages → Create → Create Worker**, and paste in the contents of `worker/relay.js`. Deploy it.
   - In the Worker's **Settings → Variables and Secrets**, add a secret named `RELAY_KEY` — any long random string.
   - In the repo, **Settings → Secrets and variables → Actions → New secret**, add `RELAY_URL` (the Worker's `https://....workers.dev` address) and `RELAY_KEY` (the same value you just set in Cloudflare).
4. **Actions tab → Build feed site → Run workflow.** The first build takes about a minute.
5. **Settings → Pages:** Source *Deploy from a branch*, branch `main`, folder `/docs`.
   The site is at `https://<you>.github.io/<repo>/`.
6. Put that address in `site_url` in `config.json`.

## Letting people add themselves

1. Make a Google Form with one question: **"Your Substack URL"**.
2. In the form's Responses tab, link it to a Google Sheet.
3. In the sheet, add a column with the header **Approved**.
4. **File → Share → Publish to web**, choose the responses sheet as **CSV**, then copy the link.
5. In the repo, go to **Settings → Secrets and variables → Actions → New secret**,
   name it `SHEET_CSV_URL` and paste the link.
6. Connect the "paste your Substack here" box on the page to the form:
   - Open the form, click **⋮ → Get pre-filled link**, type `test` in the question, click **Get link**, then copy it.
     The link contains `entry.` followed by a number (for example `entry.1234567890`). Copy that into `form_entry` in `config.json`.
   - Take the form's address, `https://docs.google.com/forms/d/e/LONG_ID/viewform`, change `viewform` at the end
     to `formResponse`, and put it in `form_post_url`.
   - What people paste goes straight into your Sheet. They never see the Google Form.
   (If you'd rather just link to the form, leave those two empty and put the form's link in `form_url`.)

To approve someone, type `yes` in their Approved cell. They show up after the next build.
To remove someone, clear the cell. Their posts disappear from the site after the next build.

Anyone can opt out, including the writers listed directly in `feeds` in `config.json`: have them
paste their own Substack link into the same box, then type `remove` (instead of `yes`) in their
Approved cell. That excludes them from the next build even though they're in `config.json`.

Accepted link formats: `name.substack.com`, `open.substack.com/pub/name`, `substack.com/@name`,
or a custom domain.

## Changing things

- Add or remove writers directly: edit `feeds` in `config.json`.
- Change the name or tagline: `title` and `tagline` in `config.json`.
- Change how often it updates: the `cron` line in `.github/workflows/build.yml`.
- Run it locally: `python build.py` (Python 3.9+, no packages needed).

If one feed fails, the build skips it and carries on. Check the Action's log for lines starting with `!`.
