# `data-novum`

Data maintained with the Novum site that does not come from the Codex vault.

- `ephesians-bsb.json` contains the six BSB chapters rendered in **Book of Ephesians II**.
- `novum-globe-data.js` contains the globe's curated discovery records, journey locations, routes, and map labels.

The site builder reads these files from this folder. It copies `novum-globe-data.js` into the generated site's `scripts/` folder so the existing browser script URL stays stable.
