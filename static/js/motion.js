/* Animations pilotées par le défilement et le pointeur. Styles : static/css/motion.css.
   Ne fait rien si l'utilisateur a demandé de réduire les animations (html sans .motion). */
(() => {
  const root = document.documentElement;
  if (!root.classList.contains("motion")) return;
  root.classList.add("motion-ready");

  const REVEAL_SELECTOR = [
    ".pcard",
    ".home-section-head",
    ".home-steps li",
    ".home-collection",
    ".home-help > *",
    ".shop-page-head",
    ".catalog-filters",
  ].join(",");
  const STAGGER_MS = 90;
  const STAGGER_MAX_MS = 540;

  /* Apparition au défilement. Les éléments qui entrent ensemble apparaissent en cascade,
     dans l'ordre de lecture ; une fois montrés, ils ne sont plus observés. */
  const observer = new IntersectionObserver((entries) => {
    const visible = entries.filter((entry) => entry.isIntersecting).map((entry) => entry.target);
    visible
      .sort((a, b) => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1))
      .forEach((element, index) => {
        element.style.setProperty("--reveal-delay", `${Math.min(index * STAGGER_MS, STAGGER_MAX_MS)}ms`);
        element.classList.add("is-revealed");
        observer.unobserve(element);
      });
  }, { rootMargin: "0px 0px -8% 0px", threshold: 0.12 });

  /* Photos : fondu quand l'image est décodée (immédiat si elle est déjà en cache). */
  const watchImage = (img) => {
    if (img.complete && img.naturalWidth) { img.classList.add("is-loaded"); return; }
    img.addEventListener("load", () => img.classList.add("is-loaded"), { once: true });
    img.addEventListener("error", () => img.classList.add("is-loaded"), { once: true });
  };

  /* Mot en italique des titres de section : une balise par lettre, comme le titre de l'accueil,
     pour qu'il s'écrive à l'apparition de la section. Le texte du titre ne change pas. */
  const splitLetters = (element) => {
    if (element.dataset.letters !== undefined || element.children.length) return;
    const text = element.textContent;
    element.dataset.letters = "";
    element.textContent = "";
    [...text].forEach((letter, index) => {
      const span = document.createElement("span");
      span.textContent = letter;
      span.style.setProperty("--l", index);
      element.append(span);
    });
  };

  const prepare = (scope) => {
    scope.querySelectorAll(".home-section-head h2 em").forEach(splitLetters);
    scope.querySelectorAll(REVEAL_SELECTOR).forEach((element) => {
      if (element.closest(".hero") || element.hasAttribute("data-reveal")) return;
      element.setAttribute("data-reveal", "");
      observer.observe(element);
    });
    scope.querySelectorAll(".pcard-media img").forEach(watchImage);
  };
  prepare(document);
  /* Résultats du catalogue et contenus chargés par htmx. */
  document.addEventListener("htmx:load", (event) => prepare(event.detail.elt.parentElement || document));

  /* Cartes produits : inclinaison vers le pointeur et reflet (souris seulement). */
  const finePointer = window.matchMedia("(hover: hover) and (pointer: fine)");
  const MAX_TILT = 5;
  let frame = 0;
  document.addEventListener("pointermove", (event) => {
    if (!finePointer.matches || event.pointerType !== "mouse") return;
    const card = event.target.closest?.(".pcard");
    if (!card) return;
    const visual = card.querySelector(".pcard-visual");
    const media = card.querySelector(".pcard-media");
    if (!visual || !media) return;
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => {
      const box = media.getBoundingClientRect();
      const x = Math.min(Math.max((event.clientX - box.left) / box.width, 0), 1);
      const y = Math.min(Math.max((event.clientY - box.top) / box.height, 0), 1);
      card.classList.add("is-tilting");
      visual.style.setProperty("--tilt-x", `${((0.5 - y) * MAX_TILT).toFixed(2)}deg`);
      visual.style.setProperty("--tilt-y", `${((x - 0.5) * MAX_TILT).toFixed(2)}deg`);
      media.style.setProperty("--glare-x", `${(x * 100).toFixed(1)}%`);
      media.style.setProperty("--glare-y", `${(y * 100).toFixed(1)}%`);
    });
  }, { passive: true });
  document.addEventListener("pointerout", (event) => {
    const card = event.target.closest?.(".pcard");
    if (!card || card.contains(event.relatedTarget)) return;
    cancelAnimationFrame(frame);
    card.classList.remove("is-tilting");
    card.querySelector(".pcard-visual")?.style.removeProperty("--tilt-x");
    card.querySelector(".pcard-visual")?.style.removeProperty("--tilt-y");
  });

  /* Ajout au panier réussi : coche sur le bouton pendant un instant. */
  document.addEventListener("htmx:afterRequest", (event) => {
    const form = event.detail.elt.closest?.(".pcard-add");
    if (!form || !event.detail.successful) return;
    const button = form.querySelector(".pcard-add-button");
    button?.classList.remove("is-added");
    void button?.offsetWidth;
    button?.classList.add("is-added");
    window.setTimeout(() => button?.classList.remove("is-added"), 1400);
  });

  /* En-tête : ombre dès que la page défile. */
  const masthead = document.querySelector(".masthead");
  if (masthead) {
    const sentinel = document.createElement("div");
    sentinel.setAttribute("aria-hidden", "true");
    sentinel.style.cssText = "position:absolute;top:0;left:0;width:1px;height:8px;pointer-events:none";
    document.body.prepend(sentinel);
    new IntersectionObserver(([entry]) => masthead.classList.toggle("is-scrolled", !entry.isIntersecting)).observe(sentinel);
  }
})();
