// Authenticated fetch for calls that leave the dashboard.
//
// lib/auth.js has an authFetch, but it lives inside the React context and is
// only reachable from a component via the hook. The utils/* modules are plain
// ES modules, which is why they were written with a bare fetch and sent no
// credentials at all. That was invisible while the backends accepted anything;
// with the services now validating the token, every DTM, AD, SQS, SSL, darkweb
// and VSP call would 401 and the dashboard would go blank.
//
// This is the same behaviour as authFetch, usable from anywhere: attach the
// bearer token, and on a 401 refresh once and retry.

const TOKEN_KEY = 'accessToken';
const REFRESH_KEY = 'refreshToken';

function readToken(key) {
  // localStorage throws in a private window and is absent during SSR.
  try {
    return typeof window === 'undefined' ? null : window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeTokens(access, refresh) {
  try {
    if (access) window.localStorage.setItem(TOKEN_KEY, access);
    if (refresh) window.localStorage.setItem(REFRESH_KEY, refresh);
  } catch {
    /* a viewer with storage blocked simply re-authenticates */
  }
}

function clearTokens() {
  try {
    window.localStorage.removeItem(TOKEN_KEY);
    window.localStorage.removeItem(REFRESH_KEY);
  } catch {
    /* nothing to clear */
  }
}

// One refresh in flight at a time. Without this, a dashboard that fans out ten
// requests on load fires ten refreshes the moment the token expires, and
// because the backend ROTATES the refresh token, the nine losers present an
// already-consumed token and get logged out.
let refreshInFlight = null;

async function refreshAccessToken() {
  if (refreshInFlight) return refreshInFlight;

  refreshInFlight = (async () => {
    const refreshToken = readToken(REFRESH_KEY);
    if (!refreshToken) throw new Error('Not authenticated');

    const response = await fetch('/api/v1/auth/refresh', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: refreshToken }),
    });

    if (!response.ok) {
      clearTokens();
      throw new Error('Session expired');
    }

    const data = await response.json();
    writeTokens(data.access_token, data.refresh_token);
    return data.access_token;
  })();

  try {
    return await refreshInFlight;
  } finally {
    refreshInFlight = null;
  }
}

/**
 * fetch() with the dashboard's bearer token attached.
 *
 * Content-Type is set only when there is a body, so a GET does not advertise
 * one, and an explicit header in `options` always wins (FormData uploads must
 * set their own boundary).
 */
export async function apiFetch(url, options = {}) {
  const token = readToken(TOKEN_KEY);

  const buildHeaders = (bearer) => {
    const headers = { ...(options.headers || {}) };
    if (bearer) headers.Authorization = `Bearer ${bearer}`;
    if (options.body && !headers['Content-Type'] && !(options.body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
    }
    return headers;
  };

  let response = await fetch(url, { ...options, headers: buildHeaders(token) });

  if (response.status === 401) {
    const fresh = await refreshAccessToken();
    response = await fetch(url, { ...options, headers: buildHeaders(fresh) });
  }

  return response;
}

/** apiFetch plus JSON parsing, for the many call sites that do exactly that. */
export async function apiFetchJson(url, options = {}) {
  const response = await apiFetch(url, options);
  if (!response.ok) {
    const error = new Error(`Request failed with ${response.status}`);
    error.status = response.status;
    try {
      error.body = await response.json();
    } catch {
      error.body = null;
    }
    throw error;
  }
  return response.json();
}

export default apiFetch;
