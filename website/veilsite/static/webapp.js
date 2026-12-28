// Status pages opened from the home screen, where there is no address bar.
"use strict";

// Safari has navigator.standalone, other browsers the media query.
const veilInApp = navigator.standalone === true || matchMedia("(display-mode: standalone)").matches;

if (veilInApp) {
  const link = location.origin + location.pathname.replace(/\/key$/, ""); // It ends in /key after an error.
  const note = document.getElementById("link-copied");
  document.getElementById("in-app").hidden = false;
  document.getElementById("copy-link").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(link);
      note.textContent = "Copied.";
    } catch (error) {
      note.textContent = link;
      getSelection().selectAllChildren(note);
    }
  });
}
