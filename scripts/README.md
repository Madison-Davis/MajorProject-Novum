# Scripts and data

This directory contains the build tools and browser code used by the Novum site. Data is kept in separate folders according to where it comes from.

## Data folders

- [`data-novum/`](data-novum/README.md) contains Novum-owned data that is not imported from the Codex vault. This includes the BSB text used by the Ephesians II reader and the globe's curated discovery and journey dataset.
- [`data-codex/`](data-codex/README.md) contains small, site-specific extracts and mappings based on Codex notes. The full Markdown notes and Univer sheets remain in the Obsidian vault and are read at build time; they are not copied into this repository.

## Build scripts

- `build-local.py` finds the Codex vault by default, accepts `--source` to select another vault path, then runs the site builder into `site/`.
- `build-novum.py` converts the vault's Markdown notes and `.univer` workbooks into HTML pages and the category index. It also copies the site's runtime assets and renders the custom Ephesians reader, combining its BSB text and chapter 1 analysis from `data-novum/` with its roadmap from `data-codex/`.

## Browser scripts

- `chapter-viewer.js` handles the shared Markdown note page's chapter and section sidebar.
- `globe.js` creates the Three.js globe, camera, point layers, routes, markers, and location overlays.
- `globe-explorer.js` builds the full-screen atlas controls, journey timelines, chapter-like details, and map panels.

## Generated test file

- `test_build_novum.py` checks that a small sample vault builds into the expected page structure. It is source code for the build test, not website content.
