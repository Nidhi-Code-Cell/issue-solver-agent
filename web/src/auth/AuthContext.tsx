import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { ApiError, getMe, onUnauthorized, signOut as signOutRequest } from "../api/client";
import type { Me, MeUser } from "../api/types";

/**
 * What the app knows about who is using it.
 *
 * - ``loading``: the first answer from the server has not arrived yet.
 * - ``unreachable``: the server could not be asked. This is not "signed out": showing a login
 *   screen would send people to a sign-in that cannot work either.
 * - ``local``: the server runs without sign-in (one operator); nothing to show or ask.
 * - ``signed_out`` / ``signed_in``: the server needs sign-in, and this browser has a session or not.
 */
export type AuthState =
  | { status: "loading" }
  | { status: "unreachable"; message: string }
  | { status: "local" }
  | { status: "signed_out" }
  | { status: "signed_in"; user: MeUser };

export interface Auth {
  state: AuthState;
  /** Ask the server again who is signed in. */
  refresh: () => void;
  /** End the session. Rejects with an ``ApiError`` if the server could not be reached. */
  signOut: () => Promise<void>;
}

/** Outside a provider (a component on its own in a test) the app behaves as a local one. */
const AuthContext = createContext<Auth>({
  state: { status: "local" },
  refresh: () => undefined,
  signOut: () => Promise.resolve(),
});

function stateFrom(me: Me | null): AuthState {
  if (!me || typeof me !== "object" || (me.mode !== "local" && me.mode !== "github")) {
    return { status: "unreachable", message: "The server gave an answer this page does not understand." };
  }
  if (me.mode === "local") return { status: "local" };
  if (me.authenticated && me.user) return { status: "signed_in", user: me.user };
  return { status: "signed_out" };
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>({ status: "loading" });
  const [ticket, setTicket] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    getMe(controller.signal).then(
      (me) => {
        if (!controller.signal.aborted) setState(stateFrom(me));
      },
      (caught: unknown) => {
        if (controller.signal.aborted) return;
        const message = caught instanceof ApiError ? caught.message : "Something went wrong. Try again.";
        setState({ status: "unreachable", message });
      },
    );
    return () => controller.abort();
  }, [ticket]);

  const refresh = useCallback(() => {
    // Keep what is on screen while asking again, except after a failure, where "Checking…" shows
    // that the retry is under way.
    setState((current) => (current.status === "unreachable" ? { status: "loading" } : current));
    setTicket((current) => current + 1);
  }, []);

  // A session that ends while a page is open shows up as a "not signed in" answer from any call.
  // Asking who is signed in turns that into the login screen instead of a stack of error banners.
  useEffect(() => onUnauthorized(refresh), [refresh]);

  const signOut = useCallback(async () => {
    await signOutRequest();
    setState({ status: "signed_out" });
  }, []);

  const value = useMemo<Auth>(() => ({ state, refresh, signOut }), [state, refresh, signOut]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): Auth {
  return useContext(AuthContext);
}
