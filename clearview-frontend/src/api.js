
const API_BASE = '/api';
const TOKEN_KEY = 'clearview_token';

// -----------------------------
// Token management
// -----------------------------

export function getToken() {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token) {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  }
}

export function clearToken() {
  localStorage.removeItem(TOKEN_KEY);
}

// -----------------------------
// Error handling
// -----------------------------

function extractFastApiMessage(data, fallback) {
  if (!data) return fallback;

  if (typeof data.detail === 'string') {
    return data.detail;
  }

  if (Array.isArray(data.detail)) {
    return data.detail.map((item) => {
      const field = Array.isArray(item.loc)
        ? item.loc[item.loc.length - 1]
        : '';

      return field
        ? `${field}: ${item.msg}`
        : item.msg;
    }).join('; ');
  }

  if (data.detail && typeof data.detail === 'object') {
    return JSON.stringify(data.detail);
  }

  return fallback;
}

// -----------------------------
// Core API client
// -----------------------------

export async function apiFetch(path, options = {}) {
  const url = path.startsWith('/api')
    ? path
    : `${API_BASE}${path.startsWith('/') ? path : `/${path}`}`;

  const token = getToken();
  const isFormData = options.body instanceof FormData;

  const headers = new Headers(options.headers || {});

  if (!isFormData && options.body !== undefined) {
    headers.set('Content-Type', 'application/json');
  }

  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }

  let response;

  try {
    response = await fetch(url, {
      ...options,
      headers,
    });
  } catch (networkErr) {
    throw Object.assign(
      new Error('Cannot reach ClearView backend on port 8000'),
      {
        status: 0,
        message: networkErr.message || 'Network error',
      }
    );
  }

  const rawText = await response.text();

  let data = null;

  if (rawText) {
    try {
      data = JSON.parse(rawText);
    } catch {
      data = rawText;
    }
  }

  if (!response.ok) {
    const message = extractFastApiMessage(
      data,
      typeof data === 'string'
        ? data
        : response.statusText || 'Request failed'
    );

    throw Object.assign(new Error(message), {
      status: response.status,
      message,
    });
  }

  return data;
}

// -----------------------------
// HTTP helpers
// -----------------------------

export const get = (path) =>
  apiFetch(path);

export const post = (path, body) =>
  apiFetch(path, {
    method: 'POST',
    body: JSON.stringify(body),
  });

export const put = (path, body) =>
  apiFetch(path, {
    method: 'PUT',
    body: JSON.stringify(body),
  });

export const patch = (path, body) =>
  apiFetch(path, {
    method: 'PATCH',
    body: JSON.stringify(body),
  });

export const del = (path) =>
  apiFetch(path, {
    method: 'DELETE',
  });

export const upload = (path, formData) =>
  apiFetch(path, {
    method: 'POST',
    body: formData,
  });

// -----------------------------
// Workspace & Session
// -----------------------------

function saveWorkspaceToken(data) {
  const token = data?.token ?? data?.access_token;

  if (!token) {
    throw new Error(
      'Backend did not return an authentication token'
    );
  }

  setToken(token);
}

export async function createWorkspace(payload) {
  const data = await post('/workspaces', payload);

  saveWorkspaceToken(data);

  return data;
}

export async function signInWorkspace(email) {
  const data = await post('/workspaces/signin', {
    email,
  });

  saveWorkspaceToken(data);

  return data;
}

export function getCurrentWorkspace() {
  return get('/workspaces/me');
}
