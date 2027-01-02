// Sets up a device on the settings link. The browser makes the WireGuard key
// pair and sends only the public key. The private key stays in this tab
// (sessionStorage), so that it survives the form and a reload, and is gone
// when the tab is closed.
"use strict";

(function () {
  // After an error, the address of this page ends in /key. Without removing
  // that, a second try would make a new key and then not find it.
  const slot = "veil-key:" + location.pathname.replace(/\/key$/, "");
  const byId = (id) => document.getElementById(id);
  const encode = (bytes) => btoa(String.fromCharCode(...bytes));
  const decode = (text) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));
  const publicKey = (secret) => encode(nacl.box.keyPair.fromSecretKey(decode(secret)).publicKey);

  function newSecret() {
    const secret = nacl.randomBytes(32);
    // The same bits that "wg genkey" sets.
    secret[0] &= 248;
    secret[31] = (secret[31] & 127) | 64;
    return encode(secret);
  }

  function startSetup(form) {
    // The key lives as long as this page. A phone may end a home screen app
    // when the person switches to WireGuard, and the link works only once.
    if (veilInApp) {
      byId("setup-in-app").hidden = false;
      return;
    }
    form.hidden = false;
    form.addEventListener("submit", (event) => {
      try {
        // A second try after an error uses the same key.
        const secret = sessionStorage.getItem(slot) || newSecret();
        sessionStorage.setItem(slot, secret);
        form.elements.public_key.value = publicKey(secret);
        form.querySelector("button").disabled = true;
      } catch (error) {
        event.preventDefault();
        byId("setup-failed").hidden = false;
      }
    });
    // The back button can bring this page back with the button switched off.
    window.addEventListener("pageshow", () => { form.querySelector("button").disabled = false; });
  }

  function drawQr(canvas, text) {
    const qr = qrcode(0, "M");
    qr.addData(text, "Byte");
    qr.make();
    const count = qr.getModuleCount(), quiet = 4, scale = 8;
    canvas.width = canvas.height = (count + 2 * quiet) * scale;
    const context = canvas.getContext("2d");
    context.fillStyle = "#fff";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.fillStyle = "#000";
    for (let row = 0; row < count; row++) {
      for (let column = 0; column < count; column++) {
        if (qr.isDark(row, column)) {
          context.fillRect((column + quiet) * scale, (row + quiet) * scale, scale, scale);
        }
      }
    }
  }

  function showSettings(config) {
    let secret = null;
    try {
      secret = sessionStorage.getItem(slot);
      if (!secret || publicKey(secret) !== config.dataset.publicKey) return;
    } catch (error) {
      return;
    }
    byId("private-key").textContent = secret;
    const text = config.textContent.trim() + "\n";
    drawQr(byId("qr"), text);
    byId("without-key").hidden = true;
    byId("with-key").hidden = false;
    byId("forget-row").hidden = false;
    byId("settings").open = false;

    byId("copy").addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(text);
        byId("copied").textContent = "Copied.";
      } catch (error) {
        byId("settings").open = true;
        getSelection().selectAllChildren(config);
        byId("copied").textContent = "Selected. Copy it with your keyboard or menu.";
      }
    });
    byId("download").addEventListener("click", () => {
      // Not text/plain: some phones would add .txt to the name.
      const url = URL.createObjectURL(new Blob([text], { type: "application/octet-stream" }));
      const link = document.createElement("a");
      link.href = url;
      link.download = "veil.conf"; // The app names the tunnel after the file.
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    });
    byId("forget").addEventListener("click", () => {
      sessionStorage.removeItem(slot);
      location.reload();
    });
  }

  if (byId("setup")) startSetup(byId("setup"));
  if (byId("config")) showSettings(byId("config"));
})();
