// Session state — Step 2.
// App khulte hi SecureStore me token hai to /me se session check hota
// hai; access token expire ho to client chupke se refresh kar leta hai
// (15 din tak login bana rehta hai, Prakash ka faisla 27 Dec 2026).
// Token invalid/revoked aaye to login screen, crash kabhi nahi.
// Net band ho to session rakha jata hai — net aane par data taza hoga,
// bina wajah logout nahi hoga.
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';

import {
  api,
  ApiError,
  hasSession,
  login as apiLogin,
  logout as apiLogout,
  signup as apiSignup,
  setAuthLostHandler,
  type BusinessInfo,
  type UserInfo,
  type UserRole,
} from '../api/client';
import AsyncStorage from '@react-native-async-storage/async-storage';

import { queryClient } from '../cache/queryClient';
import {
  clearHelpBotChat,
  registerHelpBotSessionExpired,
} from '../helpBotState';
import { useI18n } from '../i18n';
import { unregisterPushToken } from '../push';

// Backend contract fields business par merge karo — chahe /me ke
// top level par aaye ya business ke andar, app ek hi jagah padhe.
function mergeMeta(payload: { business: BusinessInfo | null } & Record<string, unknown>): BusinessInfo | null {
  const b = payload.business;
  if (!b) return null;
  return {
    ...b,
    business_type: (payload.business_type as string) ?? b.business_type ?? b.type,
    timezone: (payload.timezone as string) ?? b.timezone,
    ui_language: (payload.ui_language as string) ?? b.ui_language,
    whatsapp_connected:
      (payload.whatsapp_connected as boolean) ?? b.whatsapp_connected,
    ai_active: (payload.ai_active as boolean) ?? b.ai_active,
  };
}
// Role ek hi jagah pakka karo: jawab ke top level `role` pehle,
// phir `user.role`. Dono na milein (purana owner session/backend)
// to owner — purana login bina role ke bhi chalta rahega. Sirf
// saaf 'staff' aane par team mana jayega.
function roleOf(payload: Record<string, unknown>): UserRole {
  const user = payload.user as UserInfo | null | undefined;
  return payload.role === 'staff' || user?.role === 'staff'
    ? 'staff'
    : 'owner';
}
function userWithRole(
  payload: Record<string, unknown>,
): UserInfo | null {
  const user = payload.user as UserInfo | null | undefined;
  if (!user) return null;
  return { ...user, role: roleOf(payload) };
}

async function clearSetupDrafts(): Promise<void> {
  try {
    const keys = await AsyncStorage.getAllKeys();
    const mine = keys.filter((k) => k.startsWith('m7.setup-draft'));
    if (mine.length) await AsyncStorage.multiRemove(mine);
  } catch {
    // Draft saaf fail ho to bhi logout nahi rukega.
  }
}

export type SessionState =
  | { status: 'checking' }
  | { status: 'signedOut'; notice?: string }
  | {
      status: 'signedIn';
      user: UserInfo | null;
      // Pakka role — user khali (net dikkat) ho tab bhi screens
      // yahi padhein. Role na mile to owner (purana session).
      role: UserRole;
      business: BusinessInfo | null;
      // Sirf abhi-abhi signup karke aaye hon to true — Shell pehli
      // baar seedha Review setup kholta hai. Login/app-restart par
      // ye kabhi nahi hota.
      justSignedUp?: boolean;
    };

interface SessionApi {
  state: SessionState;
  signIn: (
    username: string,
    password: string,
    onAuthenticated?: () => void,
  ) => Promise<void>;
  signUp: (
    businessName: string,
    username: string,
    password: string,
    password2: string,
    onAuthenticated?: () => void,
  ) => Promise<void>;
  signOut: () => Promise<void>;
  // Logo/naam badalne ke baad topbar turant taza ho (bina logout).
  // Upload ka jawab logo_url de to wo turant lag jata hai, /me uske
  // baad poori jaankari taza karta hai.
  refreshBusiness: (logoUrl?: string) => Promise<void>;
}

const SessionContext = createContext<SessionApi | null>(null);

export function useSession(): SessionApi {
  const ctx = useContext(SessionContext);
  if (!ctx) throw new Error('useSession SessionProvider ke andar hi chalega');
  return ctx;
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const { applyBackendLang } = useI18n();
  const [state, setState] = useState<SessionState>({ status: 'checking' });
  const stateRef = useRef(state);
  stateRef.current = state;

  const toSignedOut = useCallback((notice?: string) => {
    // Purane business ka cache/chat/draft naye login ko kabhi na
    // dikhe (audit Critical 2).
    queryClient.clear();
    clearHelpBotChat();
    void clearSetupDrafts();
    setState({ status: 'signedOut', notice });
  }, []);

  useEffect(() => {
    // Kisi bhi API call par token_invalid aaye to seedha login screen.
    setAuthLostHandler(() => {
      if (stateRef.current.status === 'signedIn') {
        toSignedOut('Your session has ended. Please log in again.');
      }
    });
    // Help Bot ko 401 mile to wahi login raasta (H14).
    registerHelpBotSessionExpired(() => {
      toSignedOut('Your session has ended. Please log in again.');
    });
    return () => {
      setAuthLostHandler(null);
      registerHelpBotSessionExpired(null);
    };
  }, [toSignedOut]);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        if (!(await hasSession())) {
          if (alive) setState({ status: 'signedOut' });
          return;
        }
        // /me ek baar fail ho jaye (server jag raha ho, net jhatka)
        // to user/business khali reh jata tha aur dobara try kabhi
        // nahi hota tha — topbar par fallback naam/logo aur Settings
        // me galat staff-login message dikhta tha (30 Dec screenshot).
        // Isliye kuch baar ruk-ruk kar dobara try karo.
        let lastError: unknown = null;
        for (let attempt = 0; attempt < 4; attempt++) {
          try {
            const me = await api.me();
            if (alive) {
              applyBackendLang(me.ui_language ?? me.user?.ui_language ?? me.business?.ui_language);
              setState({ status: 'signedIn', user: userWithRole(me as unknown as Record<string, unknown>), role: roleOf(me as unknown as Record<string, unknown>), business: mergeMeta(me as unknown as { business: BusinessInfo | null } & Record<string, unknown>) });
            }
            return;
          } catch (e) {
            lastError = e;
            if (e instanceof ApiError && e.code === 'token_invalid') break;
            if (attempt < 3) {
              await new Promise((r) => setTimeout(r, 2000 * (attempt + 1)));
              if (!alive) return;
            }
          }
        }
        throw lastError;
      } catch (e) {
        if (!alive) return;
        if (e instanceof ApiError && e.code === 'token_invalid') {
          toSignedOut('Your session has ended. Please log in again.');
        } else {
          // Net/server ki dikkat — token abhi bhi phone par hai, login
          // bana rakho. Naam baad me taza ho jayega.
          setState({ status: 'signedIn', user: null, role: 'owner', business: null });
        }
      }
    })();
    return () => {
      alive = false;
    };
  }, [toSignedOut, applyBackendLang]);

  const signIn = useCallback(
    async (username: string, password: string, onAuthenticated?: () => void) => {
      // Password sirf is call me rehta hai — log/cache/storage me kabhi nahi.
      const pair = await apiLogin(username.trim(), password, 'Android app');
      // Login asal me safal ho chuka hai — button ka tick wala success
      // badlav dikhne ke liye screen badalne se pehle chhota sa rukna.
      onAuthenticated?.();
      await new Promise((resolve) => setTimeout(resolve, 650));
      queryClient.clear();
      clearHelpBotChat();
      applyBackendLang(pair.ui_language ?? pair.user?.ui_language ?? pair.business?.ui_language);
      setState({ status: 'signedIn', user: userWithRole(pair as unknown as Record<string, unknown>), role: roleOf(pair as unknown as Record<string, unknown>), business: mergeMeta(pair as unknown as { business: BusinessInfo | null } & Record<string, unknown>) });
    },
    [],
  );

  const signUp = useCallback(
    async (
      businessName: string,
      username: string,
      password: string,
      password2: string,
      onAuthenticated?: () => void,
    ) => {
      // Password sirf is call me rehta hai — log/cache/storage me kabhi nahi.
      const pair = await apiSignup(
        businessName.trim(),
        username.trim(),
        password,
        password2,
        'Android app',
      );
      // Signup asal me safal ho chuka hai — button ka tick wala
      // success badlav dikhne ke liye screen badalne se pehle
      // chhota sa rukna (signIn jaisa hi).
      onAuthenticated?.();
      await new Promise((resolve) => setTimeout(resolve, 650));
      // Purane business ka cache/chat naye business ko kabhi na dikhe.
      queryClient.clear();
      clearHelpBotChat();
      applyBackendLang(pair.ui_language ?? pair.user?.ui_language ?? pair.business?.ui_language);
      setState({
        status: 'signedIn',
        user: userWithRole(pair as unknown as Record<string, unknown>),
        role: roleOf(pair as unknown as Record<string, unknown>),
        business: mergeMeta(pair as unknown as { business: BusinessInfo | null } & Record<string, unknown>),
        justSignedUp: true,
      });
    },
    [],
  );

  const refreshBusiness = useCallback(async (logoUrl?: string) => {
    if (logoUrl !== undefined) {
      setState((prev) =>
        prev.status === 'signedIn' && prev.business
          ? {
              ...prev,
              business: {
                ...prev.business,
                logo_url: logoUrl,
                has_logo: !!logoUrl,
              },
            }
          : prev,
      );
    }
    try {
      const me = await api.me();
      applyBackendLang(me.ui_language ?? me.user?.ui_language ?? me.business?.ui_language);
      setState((prev) =>
        prev.status === 'signedIn'
          ? { ...prev, user: userWithRole(me as unknown as Record<string, unknown>), role: roleOf(me as unknown as Record<string, unknown>), business: mergeMeta(me as unknown as { business: BusinessInfo | null } & Record<string, unknown>) }
          : prev,
      );
    } catch {
      // Net ki dikkat par purana naam/logo hi dikhta rahega.
    }
  }, []);

  // User/business khali reh gaya ho to har 15 second me /me se
  // taza karo, taaki topbar naam/logo aur owner role khud theek
  // ho jayein, app band karke kholna na pade.
  useEffect(() => {
    if (state.status !== 'signedIn' || (state.user && state.business)) return;
    const id = setInterval(() => { void refreshBusiness(); }, 15000);
    return () => clearInterval(id);
  }, [state, refreshBusiness]);

  const signOut = useCallback(async () => {
    // Step 5: logout se pehle push token backend se saaf, taaki
    // band account par is phone par push na aaye.
    await unregisterPushToken();
    try {
      await apiLogout();
    } catch {
      // Server tak baat na pahunche tab bhi phone se token saaf hota hai
      // (client.logout ka finally) — logout kabhi atakta nahi.
    }
    toSignedOut();
  }, [toSignedOut]);

  return (
    <SessionContext.Provider value={{ state, signIn, signUp, signOut, refreshBusiness }}>
      {children}
    </SessionContext.Provider>
  );
}
