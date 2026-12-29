// The officer session. There is no log-in: in demo mode the server opens a session for any visitor.
export async function openSession() {
  const r = await fetch("/api/session", { credentials: "same-origin" }).catch(() => null);
  return !!(r?.ok && (await r.json().catch(() => null))?.signed_in);
}

// fetch() that renews an expired session once (a console left open for more than 12 hours).
export async function officerFetch(path, init = {}) {
  const opts = { credentials: "same-origin", ...init };
  const r = await fetch(path, opts);
  return r.status === 401 && (await openSession()) ? fetch(path, opts) : r;
}
