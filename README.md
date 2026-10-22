# makanak-maps

Offline map files for [Makanak (مكانك)](https://makanak.onrender.com), one per Sudanese state.

A GitHub Actions workflow cuts each state out of the daily [Protomaps](https://protomaps.com)
build (OpenStreetMap data) and publishes the files on GitHub Pages. The Makanak app downloads the
state a person chooses and keeps it on the phone, so the map keeps working without internet.

- `data/states.json`: the 18 states, their code letter and bounding box
- `.github/workflows/build-maps.yml`: builds and publishes the files, monthly and on demand
- Published: `index.json` (list and sizes) and `states/<letter>.pmtiles`

Map data © OpenStreetMap contributors, available under the
[Open Database License](https://www.openstreetmap.org/copyright).
