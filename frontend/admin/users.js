// frontend/admin/users.js - Admin User Management Action Helpers
window.adminUserPage = window.adminUserPage || 1;

async function toggleUserActivation(userId, newStatus) {
  const actionText = newStatus ? 'activate' : 'suspend';
  if (!confirm(`Are you sure you want to ${actionText} this user account?`)) return;

  try {
    await apiPut(`/api/v1/admin/users/${userId}/status`, { is_active: newStatus });
    showToast(`Account successfully ${newStatus ? 'activated' : 'suspended'}.`);
    if (typeof loadAdminUsers === 'function') {
      await loadAdminUsers(window.adminUserPage || 1);
    }
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function changeUserRole(userId, newRole) {
  try {
    await apiPut(`/api/v1/admin/users/${userId}/role`, { role: newRole });
    showToast(`User role updated to ${newRole}.`);
  } catch (err) {
    showToast(err.message, 'error');
    if (typeof loadAdminUsers === 'function') {
      await loadAdminUsers(window.adminUserPage || 1);
    }
  }
}
