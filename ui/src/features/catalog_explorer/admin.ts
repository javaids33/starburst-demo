import { createContext, useContext } from 'react';

/** Admin-only actions are shown until the API answers 403; then they are hidden. */
export const AdminCtx = createContext<{ admin: boolean; forbid: () => void }>({ admin: true, forbid: () => {} });
export const useAdmin = () => useContext(AdminCtx);
