# Push Instructions — Viewport Forge

## If `gh` CLI or `git push` fails, follow these manual steps:

### 1. Create the GitHub Repository

Go to https://github.com/new and create a public repo named `viewport-forge-site`.

Or use the GitHub API:
```bash
curl -s -X POST https://api.github.com/user/repos \
  -H "Authorization: token $GITHUB_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name": "viewport-forge-site", "public": true, "description": "Single-viewport website built by Viewport Forge AI pipeline"}'
```

### 2. Initialize and Push

```bash
cd /path/to/viewport-forge-site
git init
git remote add origin https://github.com/<username>/viewport-forge-site.git
git add -A
git commit -m "[viewport-forge] Initial commit"
git branch -M main
git push -u origin main
```

### 3. Connect to Vercel

1. Go to https://vercel.com/new
2. Import the `viewport-forge-site` repository
3. Framework Preset: **Other** (it's static HTML)
4. Build Command: leave empty
5. Output Directory: `.` (root)
6. Click Deploy

After this, every push to `main` will auto-deploy.

### 4. Get the Live URL

Vercel will assign a URL like: `https://viewport-forge-site.vercel.app`

Copy this URL — it's needed for QA testing in Phase 4.

## Environment Variables Required

| Variable | Purpose | Where to Set |
|----------|---------|-------------|
| `OPENAI_API_KEY` | gpt-image-1.5 image generation | `.env` or shell |
| `GITHUB_TOKEN` or `GH_TOKEN` | Git push authentication | `.env` or shell |
| `BRAVE_API_KEY` | Fallback site verification | `.env` (optional) |
