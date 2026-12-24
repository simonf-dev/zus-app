import { adminKey, ApiError } from "../api";
import { h } from "../dom";

/** Přihlášení klíčem správce, po odeslání zavolá `next`. */
export function login(root: HTMLElement, next: () => void, error = "") {
  const input = h("input", { type: "password", name: "key", required: true, autocomplete: "current-password" });
  const form = h(
    "form",
    { class: "card narrow" },
    h("h2", {}, "Přihlášení učitele"),
    h("label", {}, "Klíč správce", input),
    error ? h("p", { class: "error" }, error) : null,
    h("button", { type: "submit", class: "primary" }, "Přihlásit"),
  );
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    adminKey.set(input.value.trim());
    next();
  });
  root.replaceChildren(form);
}

/** Načte data správce; bez platného klíče ukáže přihlášení a vrátí null. */
export async function loadAsAdmin<T>(root: HTMLElement, load: () => Promise<T>, retry: () => void): Promise<T | null> {
  const path = location.pathname;
  if (!adminKey.get()) return login(root, retry), null;
  try {
    const data = await load();
    return location.pathname === path ? data : null;
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) login(root, retry, e.message);
    else root.replaceChildren(h("div", { class: "card error" }, (e as Error).message));
    return null;
  }
}
