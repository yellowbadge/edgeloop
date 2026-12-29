import { useCallback, useEffect, useState, useSyncExternalStore, type ReactNode } from "react";

export const rupees = (paise: number) =>
  new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" }).format(paise / 100);
export const percent = (fraction: number | null) =>
  fraction === null ? "—" : `${(fraction * 100).toFixed(2)}%`;

export type Tone = "neutral" | "positive" | "warning" | "danger";

export function Badge({ children, tone }: { children: ReactNode; tone?: Tone }) {
  return (
    <span className="label" data-tone={tone && tone !== "neutral" ? tone : undefined}>
      {children}
    </span>
  );
}

/** A bordered, raised content block -- the shell's basic unit of grouping. */
export function Panel({
  children,
  labelledBy,
  className,
}: {
  children: ReactNode;
  labelledBy?: string;
  className?: string;
}) {
  return (
    <section className={["panel", className].filter(Boolean).join(" ")} aria-labelledby={labelledBy}>
      {children}
    </section>
  );
}

export function StatGrid({ children }: { children: ReactNode }) {
  return <div className="stat-grid">{children}</div>;
}

export function Stat({ label, value, tone }: { label: string; value: ReactNode; tone?: Tone }) {
  return (
    <div className="stat-tile">
      <span className="k">{label}</span>
      <span className="v" data-tone={tone && tone !== "neutral" ? tone : undefined}>
        {value}
      </span>
    </div>
  );
}

const THEME_KEY = "edgeloop-theme";
export type Theme = "system" | "light" | "dark";

// Storage can be unavailable (private browsing, a disabled setting, or -- as in this project's
// own jsdom test environment -- no real origin for the browser to key it by): the theme choice
// then just doesn't persist across a reload, rather than crashing every view that renders it.
function readStoredTheme(): Theme {
  try {
    return (localStorage.getItem(THEME_KEY) as Theme) || "system";
  } catch {
    return "system";
  }
}

// Module-level store, not per-component useState: the topbar's ThemeToggle and the Settings
// page's selector each call useTheme(), and a theme choice made in one must be visible in the
// other immediately, not only after that component next remounts and re-reads localStorage.
let themeState: Theme = readStoredTheme();
const themeListeners = new Set<() => void>();

function applyTheme(theme: Theme): void {
  // Guarded like readStoredTheme above: a pure-function unit test can import this module in a
  // plain Node environment, with no jsdom `document` at all.
  if (typeof document !== "undefined") {
    if (theme === "system") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.setAttribute("data-theme", theme);
  }
  try {
    localStorage.setItem(THEME_KEY, theme);
  } catch {
    // see readStoredTheme above
  }
}
applyTheme(themeState);

function setGlobalTheme(theme: Theme): void {
  themeState = theme;
  applyTheme(theme);
  themeListeners.forEach((listener) => listener());
}

/** Persists the user's theme choice and reflects it as `document.documentElement`'s
 * `data-theme`, which styles.css's tokens key off. "system" removes the attribute so the
 * `prefers-color-scheme` media query in styles.css takes over again. */
export function useTheme(): [Theme, (t: Theme) => void] {
  const theme = useSyncExternalStore(
    (listener) => {
      themeListeners.add(listener);
      return () => themeListeners.delete(listener);
    },
    () => themeState,
  );
  return [theme, setGlobalTheme];
}

type Loaded<T> = { data?: T; error?: string };

/** Loads on mount and whenever `key` changes. Old data stays visible while reloading. */
export function useLoad<T>(load: () => Promise<T>, key: string): Loaded<T> {
  const [state, setState] = useState<Loaded<T> & { key?: string }>({});
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const stable = useCallback(load, [key]);
  useEffect(() => {
    let current = true;
    stable().then(
      (data) => current && setState({ data, key }),
      (error: Error) => current && setState({ error: error.message, key }),
    );
    return () => {
      current = false;
    };
  }, [stable, key]);
  return state;
}

export function Loading<T>({ state, children }: { state: Loaded<T>; children: (data: T) => ReactNode }) {
  if (state.error) return <p role="alert">Could not load data: {state.error}</p>;
  if (state.data === undefined) return <p role="status">Loading…</p>;
  return <>{children(state.data)}</>;
}

export function Table({ head, children, caption }: { head: string[]; children: ReactNode; caption?: string }) {
  return (
    // tabIndex so a table wide enough to scroll horizontally is still reachable by keyboard,
    // not only by a mouse drag or trackpad gesture (WCAG 2.1.1).
    <div className="scroll" tabIndex={0}>
      <table>
        {caption && <caption>{caption}</caption>}
        <thead>
          <tr>
            {head.map((title) => (
              <th key={title}>{title}</th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

export type Act = (action: () => Promise<unknown>) => Promise<void>;
