// WESKA INK · espace de gestion. Amélioration progressive : chaque écran fonctionne sans JavaScript.
(() => {
  const shell = document.querySelector("[data-bo-shell]");

  // Menu latéral sur mobile.
  const menuButton = document.querySelector("[data-bo-menu]");
  const sidebar = document.getElementById("bo-sidebar");
  const setNav = (open) => {
    if (!shell) return;
    shell.classList.toggle("is-nav-open", open);
    menuButton?.setAttribute("aria-expanded", String(open));
    if (open) sidebar.querySelector("a")?.focus();
  };
  menuButton?.addEventListener("click", () => setNav(!shell?.classList.contains("is-nav-open")));
  shell?.addEventListener("click", (event) => {
    if (shell.classList.contains("is-nav-open") && !sidebar.contains(event.target) && !menuButton.contains(event.target)) setNav(false);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    if (shell?.classList.contains("is-nav-open")) { setNav(false); menuButton.focus(); }
    document.querySelectorAll("details[data-bo-dismiss][open]").forEach((details) => { details.open = false; details.querySelector("summary").focus(); });
  });
  // Menu du compte : se referme quand on clique ailleurs.
  document.addEventListener("click", (event) => {
    document.querySelectorAll("details[data-bo-dismiss][open]").forEach((details) => { if (!details.contains(event.target)) details.open = false; });
  });

  // Filtres : un changement de liste déroulante relance la recherche.
  document.querySelectorAll("form[data-bo-autosubmit]").forEach((form) => {
    form.querySelectorAll("select, input[type=date]").forEach((field) => field.addEventListener("change", () => form.requestSubmit()));
  });

  // Champ image : affiche le nom du fichier choisi.
  document.querySelectorAll(".bo-file input[type=file]").forEach((input) => {
    input.addEventListener("change", () => {
      const label = input.closest(".bo-file").querySelector("[data-file-name]");
      if (label) label.textContent = input.files.length > 1 ? `${input.files.length} fichiers choisis` : input.files[0]?.name || "Aucun fichier choisi";
    });
  });

  // Confirmation avant une action irréversible : <form data-bo-confirm="Texte">.
  const dialog = document.querySelector("[data-bo-confirm-dialog]");
  document.addEventListener("submit", (event) => {
    const form = event.target;
    const submitter = event.submitter;
    const message = submitter?.dataset.boConfirm || form.dataset.boConfirm;
    if (!message || form.dataset.boConfirmed === "1" || !dialog?.showModal) return;
    event.preventDefault();
    dialog.querySelector("[data-bo-confirm-text]").textContent = message;
    const ok = dialog.querySelector("[data-bo-confirm-ok]");
    const danger = (submitter?.dataset.boConfirmTone || form.dataset.boConfirmTone) === "danger";
    ok.className = `bo-btn ${danger ? "bo-btn-danger" : "bo-btn-primary"}`;
    ok.textContent = submitter?.dataset.boConfirmLabel || form.dataset.boConfirmLabel || "Confirmer";
    dialog.returnValue = "";
    dialog.showModal();
    dialog.addEventListener("close", () => {
      if (dialog.returnValue !== "confirm") return;
      form.dataset.boConfirmed = "1";
      form.requestSubmit(submitter || undefined);
      delete form.dataset.boConfirmed;
    }, { once: true });
  });

  // Sélection multiple et barre d'actions groupées.
  document.querySelectorAll("[data-bo-bulk]").forEach((scope) => {
    const all = scope.querySelector("[data-bo-select-all]");
    const boxes = [...scope.querySelectorAll("[data-bo-select]")];
    const bar = scope.querySelector("[data-bo-bulkbar]");
    const count = scope.querySelector("[data-bo-selected-count]");
    const refresh = () => {
      const selected = boxes.filter((box) => box.checked).length;
      boxes.forEach((box) => box.closest("tr")?.classList.toggle("is-selected", box.checked));
      if (all) { all.checked = selected > 0 && selected === boxes.length; all.indeterminate = selected > 0 && selected < boxes.length; }
      if (bar) bar.hidden = selected === 0;
      // data-bo-bulk="f" accorde au féminin (commandes, factures).
      if (count) count.textContent = `${selected} sélectionné${scope.dataset.boBulk === "f" ? "e" : ""}${selected > 1 ? "s" : ""}`;
    };
    all?.addEventListener("change", () => { boxes.forEach((box) => { box.checked = all.checked; }); refresh(); });
    boxes.forEach((box) => box.addEventListener("change", refresh));
    refresh();
  });

  // Bouton d'impression (bon de préparation, justificatif).
  document.querySelectorAll("[data-bo-print]").forEach((button) => button.addEventListener("click", () => window.print()));

  // Caisse : boutons − / + et total en direct.
  const posForm = document.querySelector("[data-bo-pos]");
  if (posForm) {
    const total = posForm.querySelector("[data-bo-pos-total]");
    const items = posForm.querySelector("[data-bo-pos-items]");
    const euros = new Intl.NumberFormat("fr-FR", { style: "currency", currency: "EUR" });
    const inputs = [...posForm.querySelectorAll("input[data-price]")];
    const update = () => {
      let cents = 0; let quantity = 0;
      inputs.forEach((input) => {
        const value = Math.max(0, Math.min(Number(input.max || Infinity), parseInt(input.value, 10) || 0));
        cents += value * Number(input.dataset.price); quantity += value;
      });
      total.textContent = euros.format(cents / 100);
      if (items) items.textContent = `${quantity} article${quantity > 1 ? "s" : ""}`;
    };
    posForm.addEventListener("click", (event) => {
      const button = event.target.closest("[data-step]");
      if (!button) return;
      const input = button.parentElement.querySelector("input");
      const next = (parseInt(input.value, 10) || 0) + Number(button.dataset.step);
      input.value = Math.max(0, Math.min(Number(input.max || Infinity), next));
      update();
    });
    posForm.addEventListener("input", update);
    update();

    // Filtre instantané des articles, sans recharger la page ni perdre le panier.
    const filter = posForm.querySelector("[data-bo-pos-filter]");
    const none = posForm.querySelector("[data-bo-pos-none]");
    filter?.addEventListener("keydown", (event) => { if (event.key === "Enter") event.preventDefault(); });
    filter?.addEventListener("input", () => {
      const term = filter.value.trim().toLowerCase();
      let shown = 0;
      posForm.querySelectorAll("[data-bo-pos-row]").forEach((row) => {
        const match = !term || row.dataset.search.includes(term);
        row.hidden = !match;
        if (match) shown += 1;
      });
      if (none) none.hidden = shown > 0;
    });
  }

  // Déconnexion après inactivité : le serveur tient l'échéance (core/idle.py), cette partie
  // prévient une minute avant et permet de rester connecté. Plusieurs onglets restent
  // cohérents, car chacun redemande au serveur le temps restant avant d'avertir.
  const idle = document.querySelector("[data-bo-idle]");
  if (idle && typeof idle.showModal === "function") {
    const WARN_SECONDS = 60;
    const timeout = Number(idle.dataset.timeout);
    const count = idle.querySelector("[data-bo-idle-count]");
    const logoutForm = document.querySelector("[data-bo-idle-logout-form]");
    const csrf = logoutForm?.querySelector("[name=csrfmiddlewaretoken]")?.value || "";
    let checkTimer = null;
    let tickTimer = null;
    let deadline = 0;

    const expire = () => {
      const next = encodeURIComponent(window.location.pathname + window.location.search);
      window.location.assign(`${idle.dataset.loginUrl}&next=${next}`);
    };
    const stopWarning = () => {
      clearInterval(tickTimer);
      tickTimer = null;
      if (idle.open) idle.close("");
    };
    const schedule = (secondsLeft) => {
      clearTimeout(checkTimer);
      checkTimer = setTimeout(check, Math.max(0, secondsLeft - WARN_SECONDS) * 1000);
    };
    const handle = async (response) => {
      const data = response.status === 401 ? { seconds_left: 0 } : await response.json();
      if (data.seconds_left <= 0) return expire();
      if (data.seconds_left > WARN_SECONDS) { stopWarning(); return schedule(data.seconds_left); }
      return warn(data.seconds_left);
    };
    async function check() {
      try {
        await handle(await fetch(idle.dataset.sessionUrl, { headers: { Accept: "application/json" }, cache: "no-store" }));
      } catch {
        clearTimeout(checkTimer);
        checkTimer = setTimeout(check, 30000); // réseau coupé : on réessaie sans déconnecter
      }
    }
    const tick = () => {
      const left = Math.max(0, Math.round((deadline - Date.now()) / 1000));
      count.textContent = String(left);
      if (left === 0) { clearInterval(tickTimer); tickTimer = null; check(); }
    };
    const warn = (secondsLeft) => {
      deadline = Date.now() + secondsLeft * 1000;
      if (!idle.open) { idle.returnValue = ""; idle.showModal(); }
      tick();
      if (!tickTimer) tickTimer = setInterval(tick, 1000);
    };
    const stay = async () => {
      stopWarning();
      try {
        await handle(await fetch(idle.dataset.sessionUrl, { method: "POST", headers: { Accept: "application/json", "X-CSRFToken": csrf }, cache: "no-store" }));
      } catch {
        schedule(timeout);
      }
    };

    idle.addEventListener("close", () => { if (idle.returnValue === "stay") stay(); });
    idle.addEventListener("cancel", (event) => { event.preventDefault(); idle.close("stay"); });
    idle.querySelector("[data-bo-idle-logout]").addEventListener("click", () => logoutForm.submit());
    // Toute requête HTMX vers le serveur compte comme une activité.
    document.body.addEventListener("htmx:afterRequest", () => { if (!idle.open) schedule(timeout); });
    schedule(timeout);
  }
})();
