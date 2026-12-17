# makanak-maps

Offline map files for [Makanak (مكانك)](https://makanak.onrender.com), one per Sudanese state.

A GitHub Actions workflow cuts each state out of the daily [Protomaps](https://protomaps.com)
build (OpenStreetMap data), builds a compact road graph from the
[Geofabrik](https://download.geofabrik.de/africa/sudan.html) Sudan extract, and publishes
the files on GitHub Pages. The Makanak app downloads the state a person chooses and keeps
it on the phone, so the map and directions keep working without internet.

- `data/states.json`: the 18 states, their code letter and bounding box
- `scripts/build_graph.py`: builds one state's road graph (`.mkg`, then gzipped);
  the binary format is documented at the top of the file
- `scripts/validate_site.py`: checks the built site before it is published
- `.github/workflows/build-maps.yml`: builds and publishes the files, monthly and on demand
- `.github/workflows/ci.yml`: runs the tests on every push and pull request
- Published: `index.json`, `states/<letter>.pmtiles`, and `states/<letter>.mkg.gz`

`index.json` records when it was generated (`generated_at`), the Protomaps build
(`source`), the Geofabrik file date (`graph_source`), and for every state the file
sizes and SHA-256 hashes of both files, plus a building count. The app can use the
hashes to verify downloads and the dates to decide when to refresh.

Note that states are cut by bounding box, not by their administrative polygons.
Neighbouring boxes overlap, so a state's files also cover some area outside the
state, and the building count is the count inside the box. This keeps routing
working near state borders at the cost of larger downloads.

Run the tests with:

```sh
python3 -m unittest discover -s tests -v
```

Map data © OpenStreetMap contributors, available under the
[Open Database License](https://www.openstreetmap.org/copyright).
