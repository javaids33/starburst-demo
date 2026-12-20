# Demo site

The public feature-proposal page, "What Starburst Enterprise could look like": one static page (`index.html`) with a
clip and a poster per chapter in `videos/` (chapters 1 to 6 are clips A, B, C, E, F and D of
[docs/demo/trino-console-demo.mp4](../docs/demo/README.md)). It is hosted as an assets-only Cloudflare Worker named
`trino-console-demo` at https://trino-console-demo.s-java457.workers.dev/.

## Deploy

The Cloudflare login lives in the Docker volume `cf-home`. Make a project folder (`cfproj/`) next to a copy of this
folder, with a `package.json` that names the Worker:

```json
{ "name": "trino-console-demo", "private": true }
```

Then, from Git Bash (Windows paths for the mounts):

```bash
MSYS_NO_PATHCONV=1 docker run --rm -v cf-home:/root \
  -v "<path to cfproj>:/proj" -v "<path to this site folder>:/proj/public" \
  -w /proj node:22-alpine sh -c 'npx -y cf@latest deploy ./public'
```

Copy only `index.html` and `videos/` into the mounted folder (not this README). Afterwards check that the page loads
and that every `videos/ch_*.mp4` returns 200 with `video/mp4`.
