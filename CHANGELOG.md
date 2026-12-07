# Changelog

## Unreleased

- `test/export-parity.sh` is fully offline: all HTTP goes to a closed local proxy port and the saved `public/` is reused, so it never contacts the site the workspace came from.

## 0.1.0 (early)

- First release: the php_wp2cf 0.1.3 pipeline (with its unreleased fixes up to 2026-12-06: WordPress check with
  exit 3, relative asset references, `fullBody` pages, path-traversal-safe paths, JSONC `wrangler.jsonc`, write-error
  checks, `--strict-links`, compare always writes `report.json`) rewritten in Python 3.11+.
- Same CLI (`wp2cf`), environment variables (`WP2CF_*`), config file (`~/.config/wp2cf/env`) and workspace format
  (`content/pages/*.html` with frontmatter, `content/_data/shells.json`, `fragments.json`, `public/` assets).
- HTML: selectolax (Lexbor, the same parser as PHP's `Dom\HTMLDocument`) with an own serializer that matches PHP
  byte for byte. JSON is written like PHP (`[]` for empty maps, `100` for integral floats).
- Visual compare: Pillow when installed, else a standard-library PNG codec; same numbers as PHP's GD diff; same
  sample pages as PHP (a port of `mt_srand`/`mt_rand`). `scripts/serve.py` replaces `php -S`.
- Tests: `build-parity.sh`, `export-parity.sh`, `pipeline-parity.sh`, `full-smoke.sh`.
