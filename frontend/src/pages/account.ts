import { api } from "../api";
import { h } from "../dom";
import type { Me } from "../types";

export function loginPage(root: HTMLElement, done: (me: Me) => void) {
  document.title = "Přihlášení – Cvičení ZUŠ";
  const name = h("input", { name: "username", required: true, autocomplete: "username", autocapitalize: "none", spellcheck: "false" });
  const pass = h("input", { type: "password", name: "password", required: true, autocomplete: "current-password" });
  const err = h("p", { class: "error", role: "alert", hidden: true });
  const submit = h("button", { type: "submit", class: "primary" }, "Přihlásit");
  const form = h("form", { class: "card narrow" }, h("h2", {}, "Přihlášení"), h("label", {}, "Uživatelské jméno", name), h("label", {}, "Heslo", pass), err, submit);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    submit.disabled = true;
    try {
      done(await api.login(name.value, pass.value));
    } catch (ex) {
      err.textContent = (ex as Error).message;
      err.hidden = false;
      submit.disabled = false;
    }
  });
  root.replaceChildren(form);
}

export function accountPage(root: HTMLElement, me: Me, loggedOut: () => void) {
  document.title = "Účet – Cvičení ZUŠ";
  const old = h("input", { type: "password", required: true, autocomplete: "current-password" });
  const next = h("input", { type: "password", required: true, minlength: 6, autocomplete: "new-password" });
  const msg = h("p", { role: "status", class: "small" });
  // skryté jméno, ať správce hesel ví, ke kterému účtu nové heslo patří
  const user = h("input", { name: "username", autocomplete: "username", value: me.username, hidden: true });
  const form = h(
    "form",
    { class: "card" },
    h("h2", {}, "Změna hesla"),
    user,
    h("label", {}, "Současné heslo", old),
    h("label", {}, "Nové heslo (aspoň 6 znaků)", next),
    msg,
    h("button", { type: "submit", class: "primary" }, "Změnit heslo"),
  );
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api.changePassword(old.value, next.value);
      me.default_password = false;
      old.value = next.value = "";
      msg.className = "small";
      msg.textContent = "Heslo je změněné. Ostatní zařízení jsou odhlášená.";
    } catch (ex) {
      msg.className = "error small";
      msg.textContent = (ex as Error).message;
    }
  });
  const logout = h("button", { type: "button" }, "Odhlásit");
  logout.addEventListener("click", async () => {
    await api.logout();
    history.replaceState(null, "", "/");
    loggedOut();
  });
  root.replaceChildren(h("div", { class: "head" }, h("h1", {}, me.name || "Učitel"), logout), h("p", { class: "muted" }, `Uživatelské jméno: ${me.username}`), form);
}
