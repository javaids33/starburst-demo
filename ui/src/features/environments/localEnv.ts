import { ENV_KEY } from '../../shell/trino';

/** Read the persisted env choice; storage can throw in private windows, so every access is guarded. */
export function readStoredEnv(): string | null {
  try {
    return localStorage.getItem(ENV_KEY);
  } catch {
    return null;
  }
}

/** Persist the env choice. Choosing the local environment clears the key so queries use the default path. */
export function writeStoredEnv(name: string | null): void {
  try {
    if (name) localStorage.setItem(ENV_KEY, name);
    else localStorage.removeItem(ENV_KEY);
  } catch {
    /* storage unavailable: the switch lasts for this page only */
  }
}
