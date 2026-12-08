// frontend/shared/auth.js - Cookie-Based Session & Access Guard (Zero Token Storage)

function getStoredUser() {
  const u = sessionStorage.getItem('ayush_user');
  if (!u) return null;
  try {
    return JSON.parse(u);
  } catch (e) {
    return null;
  }
}

function getStoredToken() {
  // Authentication relies strictly on HttpOnly session cookies set by backend.
  return null;
}

function setSession(_token, user) {
  // Never store sensitive JWTs in sessionStorage or localStorage.
  if (user) {
    const safeProfile = {
      id: user.id,
      username: user.username,
      email: user.email,
      full_name: user.full_name,
      role: user.role,
      hospital_name: user.hospital_name,
      tenant_id: user.tenant_id,
    };
    sessionStorage.setItem('ayush_user', JSON.stringify(safeProfile));
  }
}

function clearSession() {
  sessionStorage.removeItem('ayush_user');
}

async function loginUser(identifier, password, rememberMe = false) {
  const res = await fetch(`${window.API_BASE || ''}/api/v1/auth/login`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      username_or_email: identifier.trim(),
      password: password,
      remember_me: Boolean(rememberMe),
    }),
  });

  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || 'Authentication failed. Please verify credentials.');
  }

  setSession(null, data.user);
  return data;
}

async function registerUser(payload) {
  const res = await fetch(`${window.API_BASE || ''}/api/v1/auth/register`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });

  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || 'Registration failed. Please check inputs.');
  }

  setSession(null, data.user);
  return data;
}

async function logoutUser() {
  try {
    const csrf = typeof getCsrfToken === 'function' ? getCsrfToken() : '';
    const headers = {};
    if (csrf) headers['X-CSRF-Token'] = csrf;
    await fetch(`${window.API_BASE || ''}/api/v1/auth/logout`, {
      method: 'POST',
      credentials: 'same-origin',
      headers,
    });
  } catch (e) {
    // ignore network failure on logout
  }
  clearSession();
  window.location.replace(`${window.API_BASE || ''}/login`);
}

async function verifySessionWithServer(requiredRole = null) {
  try {
    const res = await fetch(`${window.API_BASE || ''}/api/v1/auth/me`, {
      method: 'GET',
      credentials: 'same-origin',
      cache: 'no-store',
    });

    if (!res.ok) {
      clearSession();
      const nextPath = window.location.pathname || '/user';
      window.location.replace(`${window.API_BASE || ''}/login?next=${encodeURIComponent(nextPath)}`);
      return null;
    }

    const data = await res.json();
    if (!data || !data.user) {
      clearSession();
      window.location.replace(`${window.API_BASE || ''}/login`);
      return null;
    }

    setSession(null, data.user);
    if (requiredRole && data.user.role !== requiredRole) {
      window.location.replace(`${window.API_BASE || ''}/user`);
      return null;
    }
    return data.user;
  } catch (err) {
    clearSession();
    window.location.replace(`${window.API_BASE || ''}/login`);
    return null;
  }
}

window.addEventListener('pageshow', (event) => {
  if (event.persisted && window.location.pathname !== '/login') {
    verifySessionWithServer();
  }
});

async function requestPasswordReset(email) {
  const res = await fetch(`${window.API_BASE || ''}/api/v1/auth/forgot-password`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email: email.trim() }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || 'Unable to process reset request.');
  }
  return data;
}

async function submitPasswordReset(token, newPassword) {
  const res = await fetch(`${window.API_BASE || ''}/api/v1/auth/reset-password`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token: token.trim(), new_password: newPassword }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || 'Failed to reset password.');
  }
  return data;
}

function checkPortalAccess(portalType) {
  const user = getStoredUser();
  if (portalType === 'admin') {
    if (!user) return false;
    if (user.role !== 'admin') {
      window.location.href = '/user';
      return false;
    }
    return true;
  }
  return true;
}
