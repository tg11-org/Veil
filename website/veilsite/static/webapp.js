// The link of a status page. An app on the home screen has no address bar.
"use strict";

// Safari has navigator.standalone, other browsers the media query.
const veilInApp = navigator.standalone === true || matchMedia("(display-mode: standalone)").matches;

{
  const link = location.origin + location.pathname.replace(/\/key$/, ""); // It ends in /key after an error.
  const note = document.getElementById("link-copied");
  const button = document.getElementById("copy-link");
  if (veilInApp) {
    document.getElementById("keep-link").hidden = false;
    document.getElementById("in-app").hidden = false;
  }
  button.hidden = false;
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(link);
      note.textContent = "Copied.";
    } catch (error) {
      note.textContent = link;
      getSelection().selectAllChildren(note);
    }
  });
}
