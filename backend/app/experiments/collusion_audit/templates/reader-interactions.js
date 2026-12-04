(() => {
  const chapterLinks = [...document.querySelectorAll(".report-nav a")];
  const chapters = chapterLinks.map(link => document.getElementById(link.hash.slice(1))).filter(Boolean);
  const rail = document.querySelector(".report-nav");
  const narrow = matchMedia("(max-width: 850px)");
  let current;
  let pending = false;

  function updateChapter() {
    pending = false;
    if (!rail || !chapters.length) return;
    const anchor = narrow.matches ? rail.getBoundingClientRect().bottom + 40 : 80;
    let visible = chapters[0];
    for (const chapter of chapters) {
      if (chapter.getBoundingClientRect().top > anchor) break;
      visible = chapter;
    }
    const bottom = document.documentElement.scrollHeight - innerHeight;
    if (bottom > 0 && scrollY >= bottom - 2) visible = chapters[chapters.length - 1];
    if (visible === current) return;
    current = visible;
    for (const link of chapterLinks) {
      if (link.hash === "#" + current.id) {
        link.setAttribute("aria-current", "location");
        if (narrow.matches) {
          const viewport = rail.getBoundingClientRect();
          const box = link.getBoundingClientRect();
          if (box.left < viewport.left) rail.scrollLeft -= viewport.left - box.left;
          if (box.right > viewport.right) rail.scrollLeft += box.right - viewport.right;
        }
      } else {
        link.removeAttribute("aria-current");
      }
    }
  }

  function scheduleChapterUpdate() {
    if (pending) return;
    pending = true;
    requestAnimationFrame(updateChapter);
  }

  function revealFragment(hash) {
    let id;
    try { id = decodeURIComponent(hash.slice(1)); }
    catch { return null; }
    const target = document.getElementById(id);
    for (let node = target; node; node = node.parentElement) {
      if (node instanceof HTMLDetailsElement) node.open = true;
    }
    return target;
  }

  function navigateToCurrentFragment() {
    const target = revealFragment(location.hash);
    if (target) {
      requestAnimationFrame(() => {
        target.scrollIntoView({ block: "start" });
        scheduleChapterUpdate();
      });
    }
  }

  document.addEventListener("click", event => {
    const link = event.target.closest("a[href^='#']");
    if (!link || event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    revealFragment(link.hash);
  });
  addEventListener("hashchange", navigateToCurrentFragment);
  addEventListener("scroll", scheduleChapterUpdate, { passive: true });
  addEventListener("resize", scheduleChapterUpdate);
  document.addEventListener("toggle", scheduleChapterUpdate, true);

  let printDetails;
  addEventListener("beforeprint", () => {
    if (printDetails) return;
    printDetails = [...document.querySelectorAll("details:not([open])")];
    for (const details of printDetails) details.open = true;
  });
  addEventListener("afterprint", () => {
    for (const details of printDetails ?? []) details.open = false;
    printDetails = undefined;
  });

  navigateToCurrentFragment();
  scheduleChapterUpdate();
})();
