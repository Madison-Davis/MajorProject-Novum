# `data-novum`

Data maintained with the Novum site that does not come from the Codex vault.

- `ephesians-bsb.json` contains the six BSB chapters rendered in the custom **Book of Ephesians** reader.
- `ephesians-1-analysis.json` contains the researched etymology, doctrine, historical context, and cross-reference notes displayed beside Ephesians 1:1–2 in that reader.
- `ephesians-2-6-analysis.json` contains concise chapter-specific analysis notes across the same four categories for chapters 2–6.
- `novum-globe-data.js` contains the globe's curated discovery records, journey locations, routes, and map labels.

The site builder reads these files from this folder. It copies `novum-globe-data.js` into the generated site's `scripts/` folder so the existing browser script URL stays stable.
