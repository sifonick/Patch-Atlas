# Map gateway (pa-map-session-gateway)

`worker.js` is the Cloudflare Worker behind **nasdara.patch-atlas.com**. It hands the private team
imagery (Nasdara, and the satellite of map packs installed from the website) only to signed-in
team members, and only while the owner dashboard's Content compliance policy allows it.

The Worker is not deployed from this repo automatically: this file is its source of record.

## Deploy

Cloudflare dashboard → **Workers & Pages** → **pa-map-session-gateway** → **Edit code** → replace
the whole of `worker.js` with this file → **Deploy**. The bindings and secrets stay as they are:

| Binding | What |
| --- | --- |
| `MAP` | R2 bucket `patch-atlas-team-nasdara` (imagery, registry) |
| `GRANTS` | R2 bucket for the compliance policy and used sign-in grants |
| `PA_HANDOFF_KEY`, `PA_SIGN_KEY` | secrets shared with the website |

## Errors

Whatever goes wrong while serving a request, the browser gets `503` with `retry-after: 10` and no
details. The details go to the Worker's log, starting `[gateway]`: Workers & Pages →
pa-map-session-gateway → **Logs** (turn on Workers Logs under Settings → Observability if it's off).

## Readiness check

`GET /_health/imagery/<map key>` (no sign-in) answers `200 {"key","version","maxZoom","ready":true,"tiles"}`
when the map's current satellite version can be served: the registry entry, the index and every data
file are there, and each data file is big enough for the tiles the index points into. Otherwise
`503 {"ready":false}` (the reason is in the log), or `404` for a map with no private satellite. It
never returns imagery, file names or who may see it. The map pack install waits on it.

## Testing a change

There is no Node on the build PC; the Worker can be tested in any browser page served from
127.0.0.1: `import()` it from a blob URL and call `default.fetch(req, env)` with an `env` whose `MAP`
and `GRANTS` are small objects with `get`/`head`/`put` (see the pull request that added this file).
Pass requests as `{method, url, headers: new Headers({cookie})}`: a browser `Request` drops cookies.
