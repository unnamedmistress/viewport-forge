---
name: viewport-forge
description: >-
  Fully autonomous website builder that creates stunning, mobile-first, single-viewport websites
  from scratch. Uses a 7-agent pipeline: visionary → designer → developer → QA engineer → critic →
  publisher. All visual assets generated via OpenAI gpt-image-1.5. QA loops use the browser relay
  (with Playwright and Brave Search as fallbacks) to screenshot every viewport and iterate until
  pixel-perfect. Pushes to GitHub after every phase — connect Vercel for auto-deploy.
  Trigger with "viewport forge", "build me a website", "forge a site", or "create a site about".
---

# Viewport Forge — Autonomous Single-Viewport Website Builder

## Overview

Creates a **complete, production-ready website** that fits entirely within a single viewport — no scrolling on any device. The skill orchestrates 7 AI agents through a 6-phase pipeline with iterative QA loops until the orchestrator's quality bar is fully satisfied.

Every visual asset (hero images, icons, illustrations, backgrounds) is generated using **OpenAI gpt-image-1.5** via the API. No stock photos. No placeholder images. Every pixel is intentional.

## Architecture

### Agents

| # | Agent | Model | Role |
|---|-------|-------|------|
| 0 | **Orchestrator** | `kimi` | Quality gatekeeper — sets the bar, drives refinement loops, refuses to advance until standards met |
| 1 | **Visionary** | `sonnet` | Creative director — decides site type, audience, content strategy, emotional positioning |
| 2 | **Designer** | `gpt` | Visual system architect — color psychology, typography, spacing, layout, design tokens |
| 3 | **Developer** | `gpt-5.4-codex` via Codex CLI | Implementation — semantic HTML, responsive CSS, vanilla JS, viewport-locked layout |
| 4 | **QA Engineer** | `gpt` | Browser relay testing — screenshots at 4 viewports, accessibility checks, error detection |
| 5 | **Critic** | `sonnet` | Adversarial reviewer — challenges every design decision, enforces psychological impact |
| 6 | **Publisher** | `gpt-5.4-codex` via Codex CLI | Git operations — commits per phase, pushes to main, verifies deployment |

### Pipeline Phases

1. **Vision & Creative Direction** — Visionary + Designer produce creative brief and design system
2. **Design System & Layout** — Designer + Developer create skeleton with CSS custom properties
3. **Full Implementation** — Developer builds complete site; Designer directs gpt-image-1.5 asset generation
4. **Browser Relay QA Loop** (max 5 iterations) — QA Engineer screenshots 4 viewports, files bugs, Developer fixes
5. **Adversarial Review & Polish** — Critic challenges, Orchestrator gates quality, loop to Phase 3 if needed (max 3 loops)
6. **Production Deploy & Verify** — Publisher pushes final state, browser verifies production URL

### Image Generation

**ALL images are generated via OpenAI gpt-image-1.5.** The Designer agent writes detailed image prompts, and the Developer agent calls the API to generate and embed them. Image types include:
- Hero/banner images
- Background textures and gradients
- Icons and illustrations
- Avatar/portrait images
- Decorative elements

Image prompts must specify: subject, style, mood, color palette (matching design system), aspect ratio, and viewport constraints.

### QA Strategy (Phase 4)

**Primary: Browser Relay** (`profile=chrome`, port 28792)
- Navigate to deployed URL
- Screenshot at: iPhone SE (375×667), iPhone 14 (390×844), iPad (768×1024), Desktop (1440×900)
- Check: viewport overflow, text readability, contrast, touch targets ≥44px, visual hierarchy
- Run `browser errors --clear` for JS errors
- Run `browser snapshot --interactive` for accessibility

**Fallback 1: Playwright** (if relay unavailable)
- Install via `npx playwright install chromium`
- Use Playwright script to capture same viewport screenshots
- Parse console errors programmatically

**Fallback 2: Brave Search** (if both browser methods unavailable)
- Use Brave API to verify the site is indexed and accessible
- Check meta tags, Open Graph data, and page structure via fetch

### Quality Bar (Orchestrator Enforced)

The orchestrator **REFUSES** to advance unless ALL criteria pass:

1. **Viewport Discipline** — Zero scroll on any tested device. Content fits `100dvh` exactly.
2. **Visual Impact** — Core message understood in ≤3 seconds (the "3-second test")
3. **Mobile First** — Mobile viewports look BETTER than desktop, not adapted-from-desktop
4. **Psychological Hooks** — Clear visual hierarchy, deliberate color psychology, strategic whitespace
5. **Technical Quality** — Zero console errors, WCAG AA contrast, semantic HTML, <3s load
6. **Originality** — Doesn't look like a template. Unique, memorable, has a "signature" element
7. **Image Quality** — All gpt-image-1.5 assets are high-fidelity, on-brand, and properly sized
8. **Production Ready** — Live URL accessible via HTTPS, no broken resources

### Git Workflow

- Each phase pushes to `main` after completion
- Commit messages: `[viewport-forge] Phase N: <description>`
- The repo auto-deploys via Vercel (user must connect the repo to Vercel)

### Deployment

This skill **pushes to GitHub only**. The user must connect the GitHub repository to Vercel for automatic deployments. No Vercel token is required — Vercel's Git integration handles deploys on every push to `main`.

## Output

A GitHub repository containing:
- `index.html` — complete single-viewport website
- `assets/` — gpt-image-1.5 generated images (optimized WebP/PNG)
- `styles.css` — design system + responsive layout (if separated from inline)
- `README.md` — project description, live URL, design decisions
- Phase-by-phase commit history on `main`

## Usage

Say any of:
- "viewport forge" — AI decides everything
- "build me a website about [topic]" — topic-directed
- "forge a site for [audience]" — audience-directed
- "create a site about [topic] for [audience]" — fully specified

## Requirements

- `OPENAI_API_KEY` — for gpt-image-1.5 image generation and Codex CLI authentication
- `GITHUB_TOKEN` — for repo creation and pushing
- `BRAVE_API_KEY` — fallback for site verification (optional)
- `codex` CLI installed and configured to use GPT-5.4 Codex for Developer and Publisher tasks
- Browser relay on port 28792 OR Playwright installed
