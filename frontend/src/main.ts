import "./style.css";
import { api, ApiError } from "./api";
import { h } from "./dom";
import { accountPage, loginPage } from "./pages/account";
import { adminPage, studentAdminPage } from "./pages/admin";
import { lessonPage } from "./pages/lesson";
import { piecePage } from "./pages/piece";
import { pupilPage } from "./pages/pupil";
import { studentPage } from "./pages/student";
import { recordingPage, teacherPage } from "./pages/teacher";
import type { Me } from "./types";

const root = document.getElementById("app")!;
const nav = document.querySelector<HTMLElement>(".top nav")!;
let me: Me | null = null;

const NAV = {
  teacher: [["/", "Přehled"], ["/ucet", "Účet"]],
  student: [["/", "Moje úkoly"], ["/ucet", "Účet"]],
};

function showNav(path: string) {
  nav.replaceChildren(...(me ? NAV[me.role] : []).map(([href, label]) => h("a", { href, "data-link": true, "aria-current": href === path && "page" }, label)));
}

function askLogin() {
  me = null;
  showNav("");
  loginPage(root, (m) => {
    me = m;
    void route();
  });
}

async function route() {
  document.body.classList.remove("score-full", "score-dock", "practice", "recording"); // kdyby se odešlo z velkých not
  if (!me) return askLogin();
  const p = location.pathname.replace(/\/+$/, "") || "/";
  showNav(p);
  try {
    await page(p, me);
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) return askLogin();
    root.replaceChildren(h("div", { class: "card error" }, (e as Error).message));
  }
}

function page(p: string, me: Me): Promise<void> | void {
  let m: RegExpMatchArray | null;
  if (p === "/ucet") return accountPage(root, me, askLogin);
  if ((m = p.match(/^\/zak\/([^/]+)$/))) return studentPage(root, decodeURIComponent(m[1]));
  if (me.role === "student") return pupilPage(root);
  if ((m = p.match(/^\/ucitel\/([^/]+)\/nahravka\/([0-9a-f]+)$/))) return recordingPage(root, decodeURIComponent(m[1]), m[2]);
  if ((m = p.match(/^\/ucitel\/([^/]+)$/))) return teacherPage(root, decodeURIComponent(m[1]));
  if ((m = p.match(/^\/admin\/zak\/([0-9a-f]+)$/))) return studentAdminPage(root, m[1]);
  if ((m = p.match(/^\/admin\/zak\/([0-9a-f]+)\/hodina$/))) return lessonPage(root, m[1]);
  if ((m = p.match(/^\/skladba\/([\w-]+)$/))) return piecePage(root, m[1]);
  return adminPage(root, me);
}

// odkazy v rámci appky bez načtení stránky
document.addEventListener("click", (e) => {
  const a = (e.target as HTMLElement).closest("a[data-link]") as HTMLAnchorElement | null;
  if (!a || e.metaKey || e.ctrlKey || e.button !== 0) return;
  e.preventDefault();
  history.pushState(null, "", a.href);
  void route();
  window.scrollTo(0, 0);
});
window.addEventListener("popstate", () => void route());

api.me().then(
  (m) => {
    me = m;
    void route();
  },
  (e) => (e instanceof ApiError && e.status === 401 ? askLogin() : root.replaceChildren(h("div", { class: "card error" }, "Appka teď neodpovídá. Zkuste stránku načíst za chvíli znovu."))),
);
