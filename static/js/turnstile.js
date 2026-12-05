// Cloudflare Turnstile on the public forms. Rendered explicitly so that:
//  - the box is always shown, or only when Cloudflare needs an interaction (TURNSTILE_APPEARANCE);
//  - the widget picks its compact size on narrow phones;
//  - a submit made before the token is ready waits for it, then goes through on its own.
(() => {
  if (window.weskaTurnstileLoaded) return;
  window.weskaTurnstileLoaded = true;

  const API = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit&onload=weskaTurnstileReady";
  const widgets = new Map();

  const partsOf = (slot) => {
    const field = slot.closest("[data-turnstile-field]") || slot.parentElement;
    return {
      form: slot.closest("form"),
      field,
      input: field.querySelector("[data-turnstile-input]"),
      status: field.querySelector("[data-turnstile-status]"),
    };
  };

  const guard = (slot) => {
    const { form, input, status } = partsOf(slot);
    if (!form || form.dataset.turnstileGuard) return;
    form.dataset.turnstileGuard = "1";
    // Capture phase: runs before the "submit once" handler that disables the button.
    form.addEventListener("submit", (event) => {
      if (input.value) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      form.dataset.turnstilePending = "1";
      if (status) status.hidden = false;
    }, true);
  };

  const render = (slot) => {
    if (slot.dataset.rendered) return;
    slot.dataset.rendered = "1";
    const { form, field, input, status } = partsOf(slot);
    const narrow = (slot.clientWidth || field.clientWidth) < 300;
    const id = window.turnstile.render(slot, {
      sitekey: slot.dataset.sitekey,
      action: slot.dataset.action,
      language: "fr",
      theme: "light",
      appearance: slot.dataset.appearance || "always",
      size: narrow ? "compact" : "flexible",
      "response-field": false,
      callback: (token) => {
        input.value = token;
        if (status) status.hidden = true;
        if (form && form.dataset.turnstilePending) {
          delete form.dataset.turnstilePending;
          form.requestSubmit();
        }
      },
      "expired-callback": () => { input.value = ""; window.turnstile.reset(id); },
      "timeout-callback": () => { input.value = ""; window.turnstile.reset(id); },
      "error-callback": () => { input.value = ""; },
      "before-interactive-callback": () => field.classList.add("is-interactive"),
      "after-interactive-callback": () => field.classList.remove("is-interactive"),
    });
    widgets.set(slot, id);
  };

  window.weskaTurnstileReady = () => document.querySelectorAll("[data-turnstile]").forEach(render);

  const start = () => {
    document.querySelectorAll("[data-turnstile]").forEach(guard);
    if (window.turnstile) { window.weskaTurnstileReady(); return; }
    const script = document.createElement("script");
    script.src = API;
    script.async = true;
    document.head.appendChild(script);
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();

  // Coming back with the browser's back button: the old token was already used.
  window.addEventListener("pageshow", (event) => {
    if (!event.persisted || !window.turnstile) return;
    widgets.forEach((id, slot) => { partsOf(slot).input.value = ""; window.turnstile.reset(id); });
  });
})();
