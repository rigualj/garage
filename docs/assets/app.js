(() => {
  // Copy link buttons
  document.querySelectorAll("[data-copy-link]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const url = window.location.href.split("#")[0];
      const orig = btn.textContent;
      try {
        await navigator.clipboard.writeText(url);
        btn.textContent = "Link copied!";
      } catch {
        window.prompt("Copy this link:", url);
      }
      setTimeout(() => {
        btn.textContent = orig;
      }, 1800);
    });
  });

  // Modifications category filter
  const filterPills = document.querySelectorAll("[data-mod-filter]");
  const modRows = document.querySelectorAll("[data-mod-cat]");
  if (filterPills.length && modRows.length) {
    filterPills.forEach((pill) => {
      pill.addEventListener("click", () => {
        const target = pill.getAttribute("data-mod-filter");
        filterPills.forEach((p) => p.classList.toggle("is-active", p === pill));
        modRows.forEach((row) => {
          const cat = row.getAttribute("data-mod-cat");
          row.hidden = target !== "all" && cat !== target;
        });
      });
    });
  }

  // Parts category filter
  const partPills = document.querySelectorAll("[data-part-filter]");
  const partCards = document.querySelectorAll("[data-part-cat]");
  if (partPills.length && partCards.length) {
    partPills.forEach((pill) => {
      pill.addEventListener("click", () => {
        const target = pill.getAttribute("data-part-filter");
        partPills.forEach((p) => p.classList.toggle("is-active", p === pill));
        partCards.forEach((card) => {
          const cat = card.getAttribute("data-part-cat");
          card.hidden = target !== "all" && cat !== target;
        });
      });
    });
  }

  // Lightbox
  const dataEl = document.getElementById("gallery-data");
  const lightbox = document.getElementById("lightbox");
  if (!dataEl || !lightbox) return;

  let photos = [];
  try {
    photos = JSON.parse(dataEl.textContent || "[]");
  } catch {
    return;
  }
  if (!photos.length) return;

  const img = document.getElementById("lb-img");
  const caption = document.getElementById("lb-caption");
  const counter = document.getElementById("lb-counter");
  const btnClose = document.getElementById("lb-close");
  const btnPrev = document.getElementById("lb-prev");
  const btnNext = document.getElementById("lb-next");

  let current = 0;
  let touchStartX = null;

  function show(index) {
    current = (index + photos.length) % photos.length;
    const item = photos[current];
    img.src = item.src;
    img.alt = item.alt || "";
    caption.textContent = item.caption || "";
    counter.textContent = `${current + 1} / ${photos.length}`;
    const multi = photos.length > 1;
    btnPrev.hidden = !multi;
    btnNext.hidden = !multi;
  }

  function open(index) {
    show(index);
    lightbox.hidden = false;
    document.body.style.overflow = "hidden";
    btnClose.focus();
  }

  function close() {
    lightbox.hidden = true;
    document.body.style.overflow = "";
  }

  document.querySelectorAll("[data-lightbox-index]").forEach((el) => {
    el.addEventListener("click", () => {
      const idx = parseInt(el.getAttribute("data-lightbox-index") || "0", 10);
      if (!Number.isNaN(idx)) open(idx);
    });
  });

  btnClose.addEventListener("click", close);
  btnPrev.addEventListener("click", () => show(current - 1));
  btnNext.addEventListener("click", () => show(current + 1));

  lightbox.addEventListener("click", (ev) => {
    if (ev.target === lightbox) close();
  });

  document.addEventListener("keydown", (ev) => {
    if (lightbox.hidden) return;
    if (ev.key === "Escape") close();
    else if (ev.key === "ArrowLeft") show(current - 1);
    else if (ev.key === "ArrowRight") show(current + 1);
  });

  lightbox.addEventListener(
    "touchstart",
    (ev) => {
      if (ev.touches.length === 1) touchStartX = ev.touches[0].clientX;
    },
    { passive: true }
  );

  lightbox.addEventListener(
    "touchend",
    (ev) => {
      if (touchStartX === null || ev.changedTouches.length !== 1) return;
      const dx = ev.changedTouches[0].clientX - touchStartX;
      touchStartX = null;
      if (Math.abs(dx) > 45) {
        show(dx > 0 ? current - 1 : current + 1);
      }
    },
    { passive: true }
  );
})();
