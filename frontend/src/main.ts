import "./style.css";
import { adminPage, studentAdminPage } from "./pages/admin";
import { createPage } from "./pages/create";
import { pupilPage } from "./pages/pupil";
import { studentPage } from "./pages/student";
import { teacherPage } from "./pages/teacher";

const root = document.getElementById("app")!;

function route() {
  const p = location.pathname.replace(/\/+$/, "");
  for (const l of document.querySelectorAll<HTMLAnchorElement>(".top nav a")) {
    if (l.pathname.replace(/\/+$/, "") === p) l.setAttribute("aria-current", "page");
    else l.removeAttribute("aria-current");
  }
  // žák v hlavičce učitelské odkazy nepotřebuje
  document.querySelector<HTMLElement>(".top nav")!.hidden = /^\/(zak|moje)\//.test(p);
  let m: RegExpMatchArray | null;
  if ((m = p.match(/^\/zak\/([^/]+)$/))) return studentPage(root, decodeURIComponent(m[1]));
  if ((m = p.match(/^\/ucitel\/([^/]+)\/nahravka\/([0-9a-f]+)$/))) return teacherPage(root, decodeURIComponent(m[1]), m[2]);
  if ((m = p.match(/^\/ucitel\/([^/]+)$/))) return teacherPage(root, decodeURIComponent(m[1]));
  if ((m = p.match(/^\/moje\/([^/]+)$/))) return pupilPage(root, decodeURIComponent(m[1]));
  if ((m = p.match(/^\/admin\/zak\/([0-9a-f]+)$/))) return studentAdminPage(root, m[1]);
  if (p === "/admin") return adminPage(root);
  return createPage(root);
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
void route();
