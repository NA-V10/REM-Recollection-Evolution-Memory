/**
 * Forwards dashboard requests to the REM API and adds the API key on the server, so the browser never sees it.
 *
 * Whoever can open the dashboard acts with that key. Keep it on localhost or behind your own sign-in.
 */
const API = process.env.REM_API_URL ?? "http://127.0.0.1:8000";
const HOSTS = (process.env.REM_DASHBOARD_HOSTS ?? "localhost:3000,127.0.0.1:3000").split(",");

function refuse(message: string, status: number) {
  return Response.json({ error: { code: "dashboard_proxy", message } }, { status });
}

async function forward(request: Request, context: { params: Promise<{ path: string[] }> }) {
  // The host check stops DNS rebinding. The site check stops other web pages from sending requests.
  if (!HOSTS.includes(request.headers.get("host") ?? "")) return refuse("Unknown host", 403);
  const site = request.headers.get("sec-fetch-site");
  if (site && site !== "same-origin" && site !== "none") return refuse("Cross-site request", 403);
  if (!process.env.REM_API_KEY) return refuse("REM_API_KEY is not set for the dashboard", 500);

  const { path } = await context.params;
  if (path.some((part) => part === "." || part === "..")) return refuse("Invalid path", 400);
  const url = new URL(`/api/v1/${path.map(encodeURIComponent).join("/")}`, API);
  url.search = new URL(request.url).search;
  const hasBody = request.method !== "GET" && request.method !== "DELETE";
  try {
    const response = await fetch(url, {
      method: request.method,
      headers: {
        Authorization: `Bearer ${process.env.REM_API_KEY}`,
        ...(hasBody ? { "Content-Type": "application/json" } : {}),
      },
      body: hasBody ? await request.text() : undefined,
      cache: "no-store",
    });
    const headers = new Headers();
    for (const name of ["content-type", "content-disposition", "x-request-id"]) {
      const value = response.headers.get(name);
      if (value) headers.set(name, value);
    }
    return new Response(response.status === 204 ? null : response.body, { status: response.status, headers });
  } catch {
    return refuse("The REM API cannot be reached", 502);
  }
}

export { forward as GET, forward as POST, forward as PATCH, forward as DELETE };
