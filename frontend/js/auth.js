// frontend/js/auth.js - Cookie-Based Session Wrapper (Delegates to Mandatory /login)

var appCurrentUser = null;

function initAuthSession() {
  const savedUser = sessionStorage.getItem('ayush_user');
  if (savedUser) {
    try {
      appCurrentUser = JSON.parse(savedUser);
      updateUserBadge();
      return true;
    } catch (e) {
      sessionStorage.removeItem('ayush_user');
    }
  }
  return false;
}

async function handleManualLogin(e) {
  e.preventDefault();
  const identifier = document.getElementById('login-email').value;
  const password = document.getElementById('login-pwd').value;
  const submitBtn = e.target.querySelector('button[type="submit"]');

  if (!identifier || !password) {
    showToast('Please enter both email/username and password.', 'error');
    return;
  }

  submitBtn.disabled = true;
  submitBtn.innerText = 'Verifying credentials...';

  try {
    const res = await fetch('/api/v1/auth/login', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        username_or_email: identifier,
        password: password,
      }),
    });

    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Authentication failed. Check credentials.', 'error');
      return;
    }

    sessionStorage.setItem('ayush_user', JSON.stringify(data.user));
    appCurrentUser = data.user;
    closeLoginModal();
    enterAppWorkspace();
    showToast(`Welcome back, ${data.user.full_name}!`);
  } catch (err) {
    console.error('Login error:', err);
    showToast('Network error while authenticating.', 'error');
  } finally {
    submitBtn.disabled = false;
    submitBtn.innerText = 'Sign In to Healthcare Portal';
  }
}

async function handleDemoLogin() {
  window.location.replace('/login');
}

function fallbackLocalPersona() {
  window.location.replace('/login');
}

async function handleRegistration(e) {
  e.preventDefault();
  const name = document.getElementById('reg-name').value;
  const email = document.getElementById('reg-email').value;
  const role = document.getElementById('reg-role').value;
  const license = document.getElementById('reg-license').value;
  const hosp = document.getElementById('reg-hospital').value;
  const pwd = document.getElementById('reg-pwd').value;

  if (['admin', 'administrator', 'terminology_expert'].includes(role)) {
    showToast('Security Alert: Privileged roles cannot be self-selected.', 'error');
    return;
  }

  try {
    const res = await fetch('/api/v1/auth/register', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        full_name: name,
        email: email,
        password: pwd,
        role: role,
        hospital_name: hosp,
        registration_id: license,
      }),
    });

    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Registration failed.', 'error');
      return;
    }

    sessionStorage.setItem('ayush_user', JSON.stringify(data.user));
    appCurrentUser = data.user;
    closeRegisterModal();
    enterAppWorkspace();
    showToast(`Account successfully registered! Welcome ${name}.`);
  } catch (err) {
    console.error(err);
    showToast('Registration network error.', 'error');
  }
}

function enterAppWorkspace() {
  sessionStorage.setItem('ayush_launched', 'true');
  const landEl = document.getElementById('landing-page');
  const appEl = document.getElementById('app-layout');
  if (landEl) landEl.classList.add('hidden');
  if (appEl) appEl.classList.remove('hidden');
  if (typeof updateUserBadge === 'function') updateUserBadge();
  if (typeof navigateAppView === 'function') navigateAppView('dashboard');
}

async function logoutUser() {
  try {
    const csrf = typeof getCsrfToken === 'function' ? getCsrfToken() : '';
    await fetch('/api/v1/auth/logout', {
      method: 'POST',
      credentials: 'same-origin',
      headers: csrf ? { 'X-CSRF-Token': csrf } : {},
    });
  } catch (e) {}
  sessionStorage.removeItem('ayush_user');
  appCurrentUser = null;
  window.location.replace('/login');
}

function updateUserBadge() {
  if (!appCurrentUser) return;
  const nameEl = document.getElementById('app-user-name');
  const hospEl = document.getElementById('app-user-hosp');
  const badgeEl = document.getElementById('app-role-badge');
  if (nameEl) nameEl.innerText = appCurrentUser.full_name;
  if (hospEl) hospEl.innerText = appCurrentUser.hospital_name;
  if (badgeEl) {
    badgeEl.innerText = (appCurrentUser.role || '').replace('_', ' ').toUpperCase();
  }
}
