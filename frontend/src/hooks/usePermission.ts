import { useSelector } from 'react-redux';
import type { RootState } from '../store';

export const usePermission = () => {
  const { user, permissions } = useSelector((state: RootState) => state.auth);

  const hasPermission = (perm?: string): boolean => {


    // console.log("Permission checked:", perm);
    // console.trace("Permission checked:", perm);

    if (!perm) return true;
    const roleName = (user?.role as any)?.role_name?.toLowerCase() || (user?.role as string)?.toLowerCase();
    if (user?.is_superuser || roleName === 'administrator') return true;
    const normalized = perm.toLowerCase();
    return permissions.some(
      (p) => p.toLowerCase() === normalized || p.toLowerCase().endsWith('.' + normalized)
    );
  };

  // Like hasPermission, but only super admins pass automatically
  // (the Administrator role must be given the permission explicitly).
  const hasStrictPermission = (perm: string): boolean => {
    if (user?.is_superuser) return true;
    const normalized = perm.toLowerCase();
    return permissions.some(
      (p) => p.toLowerCase() === normalized || p.toLowerCase().endsWith('.' + normalized)
    );
  };

  return { hasPermission, hasStrictPermission };
};
