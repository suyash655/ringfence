// RingFence motion helpers (classic script, load in <head>). Exposes window.RF.
// - Scroll reveals: add class "rv" (optionally data-stagger on a parent) and the element rises in when seen.
// - Count-ups: RF.setText(el, "12 / 340") tweens every number from the old text to the new one.
// - Honours prefers-reduced-motion: with it set, nothing hides and every value is written at once.
// Motion is decoration only: the final text is always exactly the value the API returned.
(function () {
  const RM = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!RM) document.documentElement.classList.add("motion");

  const NUM = /(\d[\d,]*(?:\.\d+)?)/;
  const parts = (s) => String(s).split(NUM);
  const val = (t) => parseFloat(t.replace(/,/g, ""));
  const fmt = (x, like) => {
    const dec = (like.split(".")[1] || "").length;
    const s = x.toFixed(dec);
    return like.includes(",") ? Number(s).toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec }) : s;
  };
  const ease = (t) => 1 - Math.pow(1 - t, 3);

  // Tween the numbers inside a text from its current value (or 0) to `text`. Returns true if it changed.
  function setText(el, text, opts = {}) {
    if (!el) return false;
    text = String(text);
    const old = el.dataset.rfFinal ?? el.textContent;
    if (old === text) return false;
    el.dataset.rfFinal = text;
    const to = parts(text);
    if (RM || to.length < 2) { el.textContent = text; return true; }
    const from = parts(old);
    const sameShape = from.length === to.length && from.every((p, i) => i % 2 === 1 || p === to[i]);
    const dur = opts.duration || 900;
    const t0 = performance.now();
    const id = (el._rfTween = (el._rfTween || 0) + 1);
    const step = (now) => {
      if (el._rfTween !== id) return; // a newer value took over
      const k = Math.min(1, (now - t0) / dur);
      el.textContent = to.map((p, i) => {
        if (i % 2 === 0) return p;
        const a = sameShape ? val(from[i]) : 0, b = val(p);
        return k >= 1 ? p : fmt(a + (b - a) * ease(k), p);
      }).join("");
      if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
    return true;
  }

  // Restart a CSS animation class on an element.
  function replay(el, cls) {
    if (!el || RM) return;
    el.classList.remove(cls);
    void el.offsetWidth; // reflow so the animation starts again
    el.classList.add(cls);
  }

  // Wrap each word of an element in <span class="w"> (keeps child elements such as <em>).
  function splitWords(root) {
    let i = 0;
    const walk = (node) => {
      for (const n of [...node.childNodes]) {
        if (n.nodeType === 3) {
          const frag = document.createDocumentFragment();
          for (const tok of n.textContent.split(/(\s+)/)) {
            if (!tok) continue;
            if (/^\s+$/.test(tok)) { frag.appendChild(document.createTextNode(tok)); continue; }
            const s = document.createElement("span");
            s.className = "w";
            s.style.setProperty("--i", i++);
            s.textContent = tok;
            frag.appendChild(s);
          }
          n.replaceWith(frag);
        } else if (n.nodeType === 1) walk(n);
      }
    };
    walk(root);
    root.classList.add("split");
  }

  function onSeen(el, fn, threshold = 0.18) {
    if (RM || !("IntersectionObserver" in window)) return fn(el);
    const io = new IntersectionObserver((es) => {
      for (const e of es) if (e.isIntersecting) { io.unobserve(e.target); fn(e.target); }
    }, { threshold, rootMargin: "0px 0px -6% 0px" });
    io.observe(el);
  }

  // Reveal every .rv / .split / [data-count] under root when it scrolls into view.
  function reveal(root = document) {
    root.querySelectorAll("[data-stagger]").forEach((p) => {
      const gap = +p.dataset.stagger || 90;
      [...p.children].forEach((c, i) => { c.classList.add("rv"); c.style.setProperty("--d", `${i * gap}ms`); });
    });
    root.querySelectorAll(".rv, .split").forEach((el) => onSeen(el, (n) => n.classList.add("in")));
    root.querySelectorAll("[data-count]").forEach((el) => {
      const final = el.textContent;
      if (!RM) el.textContent = final.replace(/\d/g, "0").replace(/0[0,]*/g, "0");
      el.dataset.rfFinal = el.textContent;
      onSeen(el, (n) => setTimeout(() => setText(n, final, { duration: 1400 }), +n.dataset.count || 0), 0.6);
    });
  }

  // Thin progress line at the top of long pages.
  function scrollMeter() {
    if (RM) return;
    const m = document.createElement("div");
    m.className = "scroll-meter";
    document.body.appendChild(m);
    const upd = () => {
      const h = document.documentElement.scrollHeight - innerHeight;
      m.style.setProperty("--p", h > 0 ? Math.min(1, scrollY / h).toFixed(4) : 0);
    };
    addEventListener("scroll", upd, { passive: true });
    upd();
  }

  window.RF = { reduced: RM, setText, replay, splitWords, reveal, onSeen, scrollMeter };
})();
