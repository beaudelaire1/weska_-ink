/*
 * Page de paiement WESKA INK : Payment Element de Stripe (Checkout Sessions, ui_mode « custom »,
 * API 2025-10-29.clover, Stripe.js /clover/). Les données de carte restent dans les iframes Stripe ;
 * le montant vient de la session créée côté serveur. Après confirmation, Stripe renvoie vers la page
 * de confirmation (return_url), où le webhook fait foi.
 */
(() => {
  "use strict";

  const form = document.querySelector("[data-stripe-payment]");
  const configNode = document.getElementById("stripe-payment-config");
  if (!form || !configNode) return;

  const config = JSON.parse(configNode.textContent);
  const mountPoint = form.querySelector("[data-payment-element]");
  const submit = form.querySelector("[data-payment-submit]");
  const message = form.querySelector("[data-payment-message]");

  const showMessage = (text) => {
    message.textContent = text;
    message.hidden = !text;
  };
  const setLoading = (loading) => {
    submit.disabled = loading;
    submit.classList.toggle("is-loading", loading);
    form.setAttribute("aria-busy", String(loading));
  };

  if (typeof window.Stripe !== "function") {
    mountPoint.setAttribute("aria-busy", "false");
    showMessage("Le module de paiement Stripe n'a pas pu se charger. Vérifie ta connexion, désactive un éventuel bloqueur de contenu, puis recharge la page.");
    return;
  }

  // Couleurs et rayons lus dans tokens.css : la charte reste la seule source des couleurs.
  const tokens = getComputedStyle(document.documentElement);
  const token = (name, fallback) => (tokens.getPropertyValue(name).trim() || fallback);
  const appearance = {
    theme: "flat",
    labels: "above",
    variables: {
      fontFamily: '"Inter Variable", system-ui, -apple-system, "Segoe UI", sans-serif',
      fontSizeBase: "15px",
      spacingUnit: "4px",
      borderRadius: "12px",
      colorPrimary: token("--noir", "#171312"),
      colorBackground: token("--creme-clair", "#faf8f4"),
      colorText: token("--noir", "#171312"),
      colorTextSecondary: token("--noir-attenue", "#5a5552"),
      colorTextPlaceholder: token("--noir-attenue", "#5a5552"),
      colorDanger: token("--erreur", "#9b3a2a"),
      colorIcon: token("--brun", "#765344"),
    },
    rules: {
      ".Input": { border: `1px solid ${token("--filet", "#e0cebc")}`, boxShadow: "none", padding: "13px 14px" },
      ".Input:focus": { border: `1px solid ${token("--cuivre", "#b77b61")}`, boxShadow: token("--focus", "0 0 0 3px rgb(183 123 97 / .4)") },
      ".Input--invalid": { border: `1px solid ${token("--erreur", "#9b3a2a")}`, boxShadow: "none" },
      ".Label": { fontWeight: "500", color: token("--noir-doux", "#383432"), marginBottom: "6px" },
      ".Tab": { border: `1px solid ${token("--filet", "#e0cebc")}`, boxShadow: "none" },
      ".Tab--selected": { border: `1px solid ${token("--noir", "#171312")}` },
      ".Error": { color: token("--erreur", "#9b3a2a") },
    },
  };

  const stripe = window.Stripe(config.publishableKey, { locale: "fr" });
  const checkout = stripe.initCheckout({
    clientSecret: config.clientSecret,
    elementsOptions: { appearance, fonts: config.fonts || [] },
  });

  const paymentElement = checkout.createPaymentElement({ layout: "tabs" });
  paymentElement.on("ready", () => {
    mountPoint.setAttribute("aria-busy", "false");
    mountPoint.classList.add("is-ready");
    submit.disabled = false;
  });
  paymentElement.on("loaderror", () => {
    mountPoint.setAttribute("aria-busy", "false");
    showMessage("Le formulaire de paiement n'a pas pu s'afficher. Recharge la page ; si le problème continue, reviens à ta commande pour relancer le paiement.");
  });
  paymentElement.on("change", () => showMessage(""));
  paymentElement.mount(mountPoint);

  const actionsPromise = checkout.loadActions();

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    showMessage("");
    setLoading(true);
    try {
      const loaded = await actionsPromise;
      if (loaded.type !== "success") throw new Error(loaded.error && loaded.error.message);
      const result = await loaded.actions.confirm();
      // En cas de succès, Stripe redirige vers la page de confirmation : rien d'autre à faire ici.
      if (result && result.type === "error") {
        showMessage(result.error.message || "Le paiement n'a pas abouti. Vérifie les informations de ta carte.");
        setLoading(false);
      }
    } catch (error) {
      showMessage("La confirmation du paiement n'a pas pu aboutir. Si ta banque a validé le paiement, ta commande sera confirmée automatiquement ; sinon, réessaie dans un instant.");
      setLoading(false);
    }
  });
})();
