// The top bar shows where you are: the link for the section in view is marked, and the address bar's
// #section follows it (without adding to Back), so a refresh returns to the same place.
const links = new Map([...document.querySelectorAll('.bar nav a[href^="#"]')].map((a) => [a.getAttribute('href').slice(1), a]));
const sections = [...links.keys()].map((id) => document.getElementById(id)).filter(Boolean);

function mark(id) {
  for (const [key, a] of links) {
    if (key === id) a.setAttribute('aria-current', 'location');
    else a.removeAttribute('aria-current');
  }
  const hash = id ? `#${id}` : '';
  if (location.hash !== hash && (id || location.hash)) {
    history.replaceState(history.state, '', `${location.pathname}${location.search}${hash}`);
  }
}

if ('IntersectionObserver' in window && sections.length) {
  const visible = new Map();
  const io = new IntersectionObserver((entries) => {
    for (const e of entries) visible.set(e.target.id, e.isIntersecting);
    const current = sections.find((s) => visible.get(s.id));
    mark(current ? current.id : null);
  }, { rootMargin: '-35% 0px -60% 0px' });  // the section crossing the upper middle of the screen
  sections.forEach((s) => io.observe(s));
}
