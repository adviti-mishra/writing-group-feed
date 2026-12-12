// Cloudflare Worker: relays feed fetches that GitHub Actions can't make
// directly (Substack blocks requests from GitHub's Azure IP ranges with a
// 403). Cloudflare's own edge isn't blocked, so this just forwards the
// request and hands back whatever Substack returned.
//
// Deploy: dash.cloudflare.com -> Workers & Pages -> Create -> paste this in.
// Then Settings -> Variables and Secrets -> add a secret named RELAY_KEY
// (same value you put in the GitHub repo secret of the same name).
//
// Usage: GET <worker-url>/?url=<encoded target>  with header
// X-Relay-Key: <RELAY_KEY>

export default {
  async fetch(request, env) {
    if (request.method !== "GET") {
      return new Response("method not allowed", { status: 405 });
    }
    if (!env.RELAY_KEY || request.headers.get("X-Relay-Key") !== env.RELAY_KEY) {
      return new Response("forbidden", { status: 403 });
    }

    const target = new URL(request.url).searchParams.get("url");
    if (!target) {
      return new Response("missing url param", { status: 400 });
    }

    let upstream;
    try {
      upstream = await fetch(target, {
        headers: { "User-Agent": "Mozilla/5.0 (writing-group-feed relay; +https://github.com)" },
      });
    } catch (e) {
      return new Response(`upstream fetch failed: ${e}`, { status: 502 });
    }

    return new Response(upstream.body, {
      status: upstream.status,
      headers: { "content-type": upstream.headers.get("content-type") || "application/xml; charset=utf-8" },
    });
  },
};
