# WaterWorks Journal

Static site for waterworksjournal.com — a global civil/environmental/water
engineering journal with paid article submissions via Stripe.

## Structure

```
index.html          Homepage
submit.html          Submission form → redirects to Stripe Checkout
thank-you.html        Confirmation page after payment
assets/style.css      All styling
articles/             Put published article pages here (one .html per article)
worker/                Cloudflare Worker — payment backend (deployed separately)
```

## Setup — Steps

### 1. Create the GitHub repo (web UI)
- github.com → New repository → name it `waterworks-journal`
- Upload all files in this folder via "Add file → Upload files" (drag and drop)
- Commit to `main`

### 2. Connect Cloudflare Pages
- Cloudflare dashboard → Workers & Pages → Create → Pages → Connect to Git
- Select the `waterworks-journal` repo
- Build settings: none needed (static HTML) — leave build command empty, output directory `/`
- Deploy

### 3. Point your domain
- Cloudflare dashboard → your domain → add waterworksjournal.com as a custom domain on the Pages project
- (You're already using Cloudflare for DNS/redirects on australiaawardshub.com — same account works)

### 4. Create the Stripe account
- stripe.com → sign up → get API keys (Developers → API keys)
- Start in **test mode** first

### 5. Deploy the payment Worker
- Install Wrangler locally (or use Cloudflare dashboard's Worker editor directly — no CLI needed):
  - Cloudflare dashboard → Workers & Pages → Create → Worker
  - Paste in the contents of `worker/worker.js`
  - Go to Settings → Variables → add secrets: `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`
  - Add variables: `SITE_URL`, `PUBLISHING_FEE_CENTS` (see `worker/wrangler.toml` for values)
  - Deploy — copy the `*.workers.dev` URL

### 6. Connect the form to the Worker
- Open `submit.html`, find `WORKER_URL` near the bottom, paste your Worker's URL

### 7. Set up the Stripe webhook
- Stripe dashboard → Developers → Webhooks → Add endpoint
- URL: `https://<your-worker>.workers.dev/webhook`
- Event: `checkout.session.completed`
- Copy the signing secret into the Worker's `STRIPE_WEBHOOK_SECRET`

### 8. Test end to end
- Use Stripe test card `4242 4242 4242 4242`, any future date/CVC
- Submit the form → should redirect to Stripe → pay → land on `thank-you.html`
- Check Worker logs (Cloudflare dashboard → your Worker → Logs) to confirm the submission was received

### 9. Go live
- Switch Stripe to live mode, swap in live API keys
- Add real articles as new `.html` pages inside `/articles`, link them from `index.html`

## Still to do
- Persist submissions somewhere durable (Worker currently only logs them) — options: Cloudflare D1, KV, or auto-create a GitHub Issue per submission for editor review
- Verify the Stripe webhook signature in the Worker (currently trusts payload — fine for testing, not for production)

## Daily water research digest
`.github/workflows/water-digest.yml` runs `scripts/water_digest.py` every day (04:30 UTC) and commits new pages to `main`; Cloudflare Pages redeploys.
- Sources (free): Crossref (MDPI *Water* + IWA journals by ISSN), DOAJ, and OpenAlex if the optional `OPENALEX_API_KEY` secret is set.
- Copyright: every item links to the original. Abstract excerpts are shown only for CC BY / CC BY-SA articles, with credit.
- Output: `articles/digest-YYYY-MM-DD.html`, `articles/index.html`, homepage block between `DIGEST:START/END`, `sitemap.xml`. State: `data/digests.json`, `data/digest-seen.json`.
- Run by hand: Actions tab → "Daily water research digest" → Run workflow.
