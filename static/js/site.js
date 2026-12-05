document.addEventListener("DOMContentLoaded", () => {
  const body = document.body;
  const money = (cents) => new Intl.NumberFormat("fr-FR", { style: "currency", currency: "EUR" }).format(cents / 100);

  /* Toasts: server messages on load, and messages carried by htmx triggers. */
  const stack = () => {
    let element = document.querySelector(".toast-stack");
    if (!element) {
      element = Object.assign(document.createElement("div"), { className: "toast-stack" });
      element.setAttribute("aria-live", "polite");
      body.append(element);
    }
    return element;
  };
  const hideToast = (toast) => {
    toast.classList.add("hide");
    window.setTimeout(() => toast.remove(), 260);
  };
  const toast = (message, level = "success", duration = 4200) => {
    if (!message) return;
    const element = Object.assign(document.createElement("div"), { className: `toast toast-${level}` });
    element.setAttribute("data-toast", "");
    element.append(document.createTextNode(message));
    const close = Object.assign(document.createElement("button"), { type: "button", textContent: "×" });
    close.setAttribute("aria-label", "Fermer");
    close.addEventListener("click", () => hideToast(element));
    element.append(close);
    stack().append(element);
    window.setTimeout(() => hideToast(element), duration);
  };
  document.querySelectorAll("[data-toast]").forEach((element) => {
    element.querySelector("[data-dismiss]")?.addEventListener("click", () => hideToast(element));
    window.setTimeout(() => hideToast(element), 6500);
  });

  /* Mobile menu. */
  const toggle = document.querySelector("[data-menu-toggle]");
  const nav = document.querySelector("[data-main-nav]");
  const setMenu = (open) => {
    toggle?.setAttribute("aria-expanded", String(open));
    toggle?.setAttribute("aria-label", open ? "Fermer le menu" : "Ouvrir le menu");
    nav?.classList.toggle("is-open", open);
    body.classList.toggle("menu-open", open);
  };
  toggle?.addEventListener("click", () => setMenu(toggle.getAttribute("aria-expanded") !== "true"));

  /* Navigation submenus: WAI-ARIA disclosure pattern (button + aria-expanded + aria-controls).
     On a pointer device the menu also opens on hover; keyboard and touch use the button. */
  const disclosures = [...document.querySelectorAll("[data-disclosure]")].map((item) => {
    const button = item.querySelector("[data-disclosure-toggle]");
    const panel = item.querySelector("[data-disclosure-panel]");
    const set = (open) => {
      button.setAttribute("aria-expanded", String(open));
      panel.classList.toggle("is-open", open);
    };
    button.addEventListener("click", () => set(button.getAttribute("aria-expanded") !== "true"));
    const hover = window.matchMedia("(hover: hover) and (min-width: 901px)");
    let timer;
    item.addEventListener("mouseenter", () => { if (hover.matches) { window.clearTimeout(timer); set(true); } });
    item.addEventListener("mouseleave", () => { if (hover.matches) timer = window.setTimeout(() => set(false), 160); });
    item.addEventListener("focusout", (event) => { if (!item.contains(event.relatedTarget)) set(false); });
    return { item, button, set };
  });
  const closeDisclosures = (returnFocus = false) => disclosures.forEach(({ item, button, set }) => {
    if (button.getAttribute("aria-expanded") !== "true") return;
    set(false);
    if (returnFocus && item.contains(document.activeElement)) button.focus();
  });
  document.addEventListener("click", (event) => {
    disclosures.forEach(({ item, set }) => { if (!item.contains(event.target)) set(false); });
  });

  /* Cart drawer: opens after an item is added, closes on Escape, backdrop or close button. */
  const drawer = document.querySelector("[data-cart-drawer]");
  const panel = drawer?.querySelector(".cart-drawer-panel");
  let lastFocus = null;
  const openDrawer = () => {
    if (!drawer) return;
    lastFocus = document.activeElement;
    drawer.hidden = false;
    requestAnimationFrame(() => drawer.classList.add("is-open"));
    body.classList.add("drawer-open");
    panel?.focus();
  };
  const closeDrawer = () => {
    if (!drawer || drawer.hidden) return;
    drawer.classList.remove("is-open");
    body.classList.remove("drawer-open");
    window.setTimeout(() => { drawer.hidden = true; }, 280);
    lastFocus?.focus?.();
  };
  drawer?.addEventListener("click", (event) => {
    if (event.target.closest("[data-drawer-close]")) closeDrawer();
  });
  drawer?.addEventListener("keydown", (event) => {
    if (event.key !== "Tab") return;
    const focusable = [...panel.querySelectorAll("a[href],button:not([disabled])")];
    if (!focusable.length) return;
    const [first, last] = [focusable[0], focusable[focusable.length - 1]];
    if (event.shiftKey && document.activeElement === first) { last.focus(); event.preventDefault(); }
    else if (!event.shiftKey && document.activeElement === last) { first.focus(); event.preventDefault(); }
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    closeDisclosures(true);
    closeDrawer();
    setMenu(false);
  });

  const bump = () => {
    const indicator = document.querySelector("#cart-indicator");
    indicator?.classList.remove("bump");
    void indicator?.offsetWidth;
    indicator?.classList.add("bump");
  };
  body.addEventListener("cartUpdated", (event) => {
    const detail = event.detail || {};
    bump();
    if (drawer) openDrawer();
    else toast(detail.message, detail.level);
  });
  body.addEventListener("cartNotice", (event) => toast(event.detail?.message, event.detail?.level || "warning", 6500));
  body.addEventListener("htmx:afterSwap", (event) => {
    if (event.detail.target?.id === "cart-contents") bump();
  });
  body.addEventListener("htmx:responseError", () => toast("Une erreur est survenue. Réessaie dans un instant.", "error"));
  body.addEventListener("htmx:sendError", () => toast("Connexion impossible. Vérifie ton réseau puis réessaie.", "error"));

  /* Contact: the "Précise ton sujet" field only shows when the subject is "Autre".
     Without JavaScript it stays visible; the server requires it only for "Autre". */
  const subjectSelect = document.querySelector("select[name=subject]");
  const subjectOther = document.querySelector("[data-subject-other-field]");
  if (subjectSelect && subjectOther) {
    const input = subjectOther.querySelector("input");
    const sync = (focus) => {
      const other = subjectSelect.value === "autre";
      subjectOther.hidden = !other;
      input.required = other;
      if (other && focus) input.focus();
    };
    subjectSelect.addEventListener("change", () => sync(true));
    sync(false);
  }

  /* Quantity steppers outside the cart (product page). */
  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-step]");
    if (!button) return;
    const input = button.closest("[data-stepper]")?.querySelector("input[type=number]");
    if (!input) return;
    const min = Number(input.min || 1);
    const max = Number(input.max || 99);
    const next = Math.min(max, Math.max(min, (Number(input.value) || min) + Number(button.dataset.step)));
    input.value = String(next);
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });
  const syncSteppers = () => document.querySelectorAll("[data-stepper]").forEach((stepper) => {
    const input = stepper.querySelector("input[type=number]");
    const value = Number(input.value);
    stepper.querySelector('[data-step="-1"]')?.toggleAttribute("disabled", value <= Number(input.min || 1));
    stepper.querySelector('[data-step="1"]')?.toggleAttribute("disabled", value >= Number(input.max || 99));
  });
  document.addEventListener("change", (event) => { if (event.target.closest("[data-stepper]")) syncSteppers(); });
  syncSteppers();

  /* Product gallery. */
  document.querySelectorAll("[data-gallery-src]").forEach((button) => {
    button.addEventListener("click", () => {
      const mainImage = document.querySelector("#product-main-image");
      if (!mainImage) return;
      mainImage.src = button.dataset.gallerySrc;
      mainImage.alt = button.dataset.galleryAlt || "Visuel du produit";
      document.querySelectorAll("[data-gallery-src]").forEach((thumb) => thumb.classList.toggle("is-active", thumb === button));
    });
  });
  document.querySelector("[data-print]")?.addEventListener("click", () => window.print());

  /* Point of sale total. */
  const updatePosTotal = () => {
    const target = document.querySelector("#pos-total");
    if (!target) return;
    const total = [...document.querySelectorAll("[data-pos-price]")].reduce((sum, input) => {
      const quantity = Math.max(0, Number.parseInt(input.value || "0", 10) || 0);
      return sum + (Number.parseInt(input.dataset.posPrice || "0", 10) * quantity);
    }, 0);
    target.textContent = money(total);
  };

  /* Checkout: delivery fields and live total. */
  const updateCheckout = () => {
    const fulfillment = document.querySelector('input[name="fulfillment"]:checked')?.value;
    const zone = document.querySelector("#id_delivery_zone");
    const option = zone?.options[zone.selectedIndex];
    const delivery = fulfillment === "DELIVERY";
    const fee = delivery ? Number.parseInt(option?.dataset.fee || "0", 10) : 0;
    const totalElement = document.querySelector("[data-subtotal]");
    const subtotal = Number.parseInt(totalElement?.dataset.subtotal || "0", 10);
    const deliveryFields = document.querySelector(".delivery-fields");
    if (deliveryFields) {
      deliveryFields.hidden = !delivery;
      deliveryFields.querySelectorAll("input,select").forEach((field) => { field.required = delivery; });
    }
    document.querySelectorAll("[data-checkout-shipping]").forEach((element) => {
      element.textContent = !delivery ? "Gratuit" : (zone?.value ? money(fee) : "Selon la zone");
    });
    document.querySelectorAll("[data-checkout-total]").forEach((element) => { element.textContent = money(subtotal + fee); });
  };
  document.addEventListener("input", (event) => {
    if (event.target.matches("[data-pos-price]")) updatePosTotal();
  });
  document.addEventListener("change", (event) => {
    if (event.target.matches('input[name="fulfillment"], #id_delivery_zone')) updateCheckout();
  });
  // Customer area on a phone: the account menu scrolls sideways, so bring the current section into view.
  const accountCurrent = document.querySelector(".account-nav [aria-current=page]");
  if (accountCurrent && accountCurrent.parentElement.scrollWidth > accountCurrent.parentElement.clientWidth) {
    accountCurrent.parentElement.scrollLeft = accountCurrent.offsetLeft - 16;
  }
  // Irreversible actions (delete an address, delete the account) ask once before submitting.
  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (!window.confirm(form.dataset.confirm)) { event.preventDefault(); event.stopImmediatePropagation(); }
    });
  });
  document.querySelectorAll("form[data-submit-once]").forEach((form) => {
    form.addEventListener("submit", () => {
      const button = form.querySelector("button[type=submit]");
      if (!button) return;
      window.setTimeout(() => { button.disabled = true; button.classList.add("is-loading"); }, 0);
    });
  });
  updatePosTotal();
  updateCheckout();
});
