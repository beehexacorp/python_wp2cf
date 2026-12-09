# python_wp2cf

**wp2cf** = **WP** (WordPress) to **CF** (Cloudflare). It migrates a public WordPress site to a **static site on Cloudflare Workers**. This edition has the whole pipeline written in **Python 3.11+** (standard-library HTTP, one required package), with no Astro and no web framework.

Give it a URL. It keeps **every old URL**, downloads all media and theme assets, rebuilds each page as plain HTML that the original theme CSS still styles, checks URL coverage, compares the result with the live site pixel by pixel, and deploys a **noindex preview**. Going live is always a separate, deliberate step.

> **Status: early (0.1.0).** A port of [php_wp2cf](https://github.com/beehexacorp/php_wp2cf) 0.1.3. On the same input it writes the same files as the PHP edition, byte for byte (see [Tests](#tests)). Checked on a local fixture and on one real Bricks site (sample mode). It has not yet run a full migration of a real site. Other themes may need fixes. Issues and pull requests are welcome.

## Names

| What | Name |
| :-- | :-- |
| Command line | `wp2cf` |
| Python package | none yet (run from the repository) |
| Claude Code skill | `python_wp2cf` (type `/python_wp2cf <url>`) |
| Repository | `beehexacorp/python_wp2cf` |

The skill is called `python_wp2cf` so it does not clash with the other editions (`wp2cf`, `php_wp2cf`, `nodejs_wp2cf`). All of them read the same config file and environment variables (`~/.config/wp2cf/env`, `WP2CF_*`).

## How it differs from the other editions

| | wp2cf | php_wp2cf | nodejs_wp2cf | python_wp2cf |
| :-- | :-- | :-- | :-- | :-- |
| Language | Node + Astro | PHP 8.4+ | Node.js 22+ | Python 3.11+ |
| Static generator | Astro | own | own, same output as PHP | own (`build.py`), same output as PHP |
| HTML parser | Astro/Node | `Dom\HTMLDocument` (Lexbor) | parse5 | selectolax (Lexbor, the same engine as PHP) |
| HTTP | Node | curl | `fetch` | `urllib` + threads |
| Pixel diff | Node | GD | pngjs | Pillow, or a pure-Python PNG codec |
| Local server for the compare | Astro preview | `php -S` | `serve.mjs` | `serve.py` |
| Workspace format | Astro project | `content/`, `public/`, `dist/` | same as PHP | same as PHP |

python_wp2cf is a line-by-line port of php_wp2cf (by way of nodejs_wp2cf), not of the Astro wp2cf. A workspace made by one plain edition can be continued by another. Use it when your team works in Python or you want the PHP edition's behaviour without PHP.

## Why

- WordPress hosting is a recurring cost and a security chore for sites that rarely change.
- A static site on Cloudflare is fast and cheap, and has no PHP or database to patch.
- Rebuilding a theme by hand is slow and changes the look. wp2cf keeps the original HTML and CSS.

## Requirements

- Python 3.11+
- `bash` and `curl`
- Node with `npx`, for `wrangler` (the Cloudflare deploy tool) and, optionally, Playwright for screenshots. Without Playwright the compare falls back to a Chrome/Chromium binary, which cannot scroll, so expect false diffs on lazy-loaded pages.
- A Cloudflare account, only to deploy

## Dependencies

| Package | Needed | Why |
| :-- | :-- | :-- |
| `selectolax` | yes | The standard library has no HTML5 parser (`html.parser` does not build a spec DOM). selectolax wraps Lexbor, the same parser PHP's `Dom\HTMLDocument` uses, so pages parse exactly as in the PHP edition, with CSS selectors built in. |
| `Pillow` | optional | Fast pixel diff for the visual compare. Without it a small standard-library PNG codec (`lib/png.py`) gives the same numbers: about 40% slower on the small test pages, much slower on long pages with many differences. |

The HTML serializer is our own (`lib/dom.py`), so attribute and text escaping match PHP's output exactly.

## Install

```bash
git clone https://github.com/beehexacorp/python_wp2cf.git
cd python_wp2cf
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./bin/wp2cf help
ln -s "$PWD/bin/wp2cf" ~/.local/bin/wp2cf   # optional: `wp2cf` on your PATH (only one edition can own that name)

# optional, for trustworthy screenshots
npm i -g playwright && npx playwright install chromium
```

`bin/wp2cf` and the shell scripts use the repository's `.venv` when it exists. Otherwise they use `python3`, or `WP2CF_PYTHON` if you set it.

### As a Claude Code skill

```bash
ln -s "$PWD/skills/python_wp2cf" ~/.claude/skills/python_wp2cf
```

Run this in the repository root after the install above. The scripts resolve the symlink and find the repository's `.venv`. Then type `/python_wp2cf <url>` in Claude Code. The agent instructions are in [`skills/python_wp2cf/SKILL.md`](skills/python_wp2cf/SKILL.md).

## Quick start

```bash
wp2cf migrate https://example.com ./example          # sample: 3 pages, preview deploy
wp2cf migrate https://example.com ./example --full   # the whole site
```

A run is a **sample of 3 pages** by default, so you can look at the result before migrating everything.

## Commands

| Command | Result |
| :-- | :-- |
| `wp2cf migrate <url> [workspace] [--full]` | the whole pipeline below |
| `wp2cf survey <url> --out <ws>` | WordPress check (exit 3 and a report if the site is not WordPress), REST availability, counts, theme, plugins, sitemaps, risks |
| `wp2cf export --out <ws>` | REST API + full crawl, assets downloaded to the same paths |
| `wp2cf scaffold --out <ws>` | `wrangler.jsonc`, `_redirects`, `_headers` |
| `wp2cf build --out <ws> [--preview]` | `dist/` with pages, `sitemap.xml`, `feed.xml`, `404.html` |
| `wp2cf verify --out <ws> [--strict-links]` | URL coverage, broken links, empty files, 25 MB limit |
| `wp2cf compare --out <ws> --target <url>` | old / new / diff PNGs and a ranked report |
| `wp2cf deploy <ws> preview\|production` | deploy with wrangler |
| `wp2cf summary <ws>` | JSON summary of a run |
| `wp2cf --version` | version |

## Configuration

Optional file `~/.config/wp2cf/env` (or set the variables in your shell):

| Variable | Meaning |
| :-- | :-- |
| `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID` | deploy credentials (or run `npx wrangler login`) |
| `WP2CF_PREVIEW_ZONE` | preview at `https://<site-slug>.<zone>` |
| `WP2CF_WORKSPACE` | workspace folder (default `$PWD/wp2cf-sites`) |
| `WP2CF_NO_DEPLOY=1`, `WP2CF_NO_COMPARE=1` | skip the deploy or the visual compare |
| `WP2CF_NO_PLAYWRIGHT=1`, `WP2CF_CHROME` | force the Chrome fallback, or pick the binary |
| `WP2CF_CONFIG` | use another config file (`/dev/null` for none) |
| `WP2CF_PYTHON` | Python interpreter to run the steps with |

## How it works

Everything stays in the workspace as plain files:

- `content/`: one HTML file per URL with JSON frontmatter. Edit `content/pages/*.html`, then run `wp2cf build` again.
- `public/`: downloaded assets at their original paths, so `/wp-content/uploads/...` still resolves.
- `dist/`: the build the Worker serves.
- `migration/`: survey, crawl, verify and compare results.

Design choices:

- **HTML, not Markdown.** The original theme CSS still applies, so the site looks the same without theming.
- **Shells** (header, sidebar, footer) are found by diffing pages of one template and stored once.
- **Fragments** (stylesheets, inline styles, scripts) are deduplicated. Comment, form, captcha and stats scripts are dropped.
- **Large files** over 25 MB (the Workers limit) stay on the origin and are listed.
- **Query-string pagination** (`?paged=2`, `?query-9-page=2`) is crawled and exported as static pages.

## Tests

The tests run this edition and php_wp2cf (expected at `../php_wp2cf`, or set `PHP_WP2CF_REPO`) on the same input and diff the results byte for byte. They need PHP 8.4+, and `python3` for the local fixture site. Nothing is deployed.

```bash
bash test/build-parity.sh [workspace]   # both static generators on one exported workspace: dist/ must match
bash test/export-parity.sh <workspace>  # export (from saved raw HTML) + scaffold + build on copies of a real
                                        # workspace: content/, public/, dist/ must match (no live-site drift);
                                        # fully offline: HTTP goes to a closed local proxy port, saved public/ reused
bash test/pipeline-parity.sh            # whole pipeline, full + sample, on a local WordPress-shaped fixture:
                                        # content/, public/, dist/ must match; prints coverage + visual diff
bash test/full-smoke.sh                 # query aliases, recursive CSS assets, non-WordPress site → exit 3
```

Results on 2026-12-06:

| Input | Edition | URL coverage | Average visual diff | Output vs PHP |
| :-- | :-- | --: | --: | :-- |
| Local fixture, sample | Python | 100% (3/3) | 0.00% (6 shots) | identical (full and sample) |
| Local fixture, sample | PHP | 100% (3/3) | 0.00% (6 shots) | |
| Real Bricks site, sample | Python | 100% (3/3) | 0.00% (6 shots) | identical from the same crawl (`export-parity.sh`: 7 + 163 + 169 files) |
| Real Bricks site, sample | PHP | 100% (3/3) | 0.00% (6 shots) | |

The pixel diff gives the same numbers as PHP's GD version (checked on a deliberately different page: 5.76% mobile, 1.67% desktop in both editions, with and without Pillow).

## Limits

A static site cannot do everything WordPress did. The tool flags these instead of hiding them:

- Forms, site search and new comments need a replacement (a Worker endpoint, a form service, client-side search).
- WooCommerce cart and checkout, memberships and logins cannot be migrated.
- Listing pages (blog, category, tag, pagination) are snapshots.
- Pages reachable only through JavaScript (infinite scroll, `admin-ajax`), or with no link, sitemap entry or REST record, are missed.
- Without the REST API only the crawl is used, so dates and categories are missing.

100% URL coverage only covers URLs the crawler found. Compare REST counts, listings and sitemaps with the live site before calling a full run done.

## Known issues

- Not yet tested on a full migration of a real site; the PHP edition's known issues apply as well.
- A crawl is single-threaded Python plus a thread pool for HTTP; on very large sites it is slower than the PHP and Node editions (not measured yet).
- PHP behaviour is copied on purpose, including its edge cases. A fix in one edition should go to the other, or the parity tests will fail.

## Responsible use

Only migrate sites you own or are authorised to migrate. Be gentle with small hosts (`--concurrency 2`).

## Contributing

Issues and pull requests are welcome. Run the tests before opening a pull request. Say which site type you tested on (theme, page builder, plugins) and attach the relevant part of `migration/verify.json` or `migration/compare/report.json`. Do not include private site data.

## Credits and licence

Built by [Beehexa](https://www.beehexa.com/). Sibling editions: wp2cf (Node + Astro), php_wp2cf (PHP) and nodejs_wp2cf (Node.js). Questions: hello@beehexa.com.

[MIT](LICENSE)

## Read more on beehexa.com

- [We Moved a 216-Page WordPress Site to Static: Full Results](https://www.beehexa.com/blog/wordpress-to-static-benchmark/), the benchmark behind the numbers
- [Convert WordPress to a Static Site: 4 Methods Compared](https://www.beehexa.com/blog/wordpress-to-static-site/)
- [How to Migrate a WordPress Site to a New Host, or to a Static Site](https://www.beehexa.com/blog/migrate-wordpress-site/)
- [About this edition and the other wp2cf editions](https://www.beehexa.com/resources/open-source/python_wp2cf/)
