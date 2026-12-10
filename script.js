// MidasCode.AI site behaviour.
// Every page is complete without this file. It only refreshes the copyright
// year, on document pages from 1280px marks the section being read, and keeps
// the home hero's line drawing to a single run.

document.addEventListener('DOMContentLoaded', function () {
    initializeCopyrightYear();
    initializeContents();
    initializeDrawOnce();
});

// Copyright year — never goes stale (the HTML carries the year as a fallback)
function initializeCopyrightYear() {
    const year = document.getElementById('copyright-year');
    if (year) year.textContent = new Date().getFullYear();
}

// Contents highlighter. From 1280px the contents column is sticky beside the
// text, so the entry for the section crossing the reading band gets
// aria-current="true"; the CSS draws the gold bar from that attribute.
function initializeContents() {
    const links = document.querySelectorAll('.toc a[href^="#"]');
    const sections = document.querySelectorAll('.doc-sec[id]');
    if (!links.length || !sections.length || !('IntersectionObserver' in window)) return;
    // The first entry's section, which need not be the first section: /portfolio/
    // opens with sections the contents leave out (the statement key, At a glance).
    const first = document.getElementById(links[0].hash.slice(1)) || sections[0];

    const wide = window.matchMedia('(min-width: 1280px)');
    const byId = {};
    links.forEach(function (link) { byId[link.hash.slice(1)] = link; });
    let current = null;

    function mark(link) {
        if (link === current) return;
        if (current) current.removeAttribute('aria-current');
        current = link || null;
        if (current) current.setAttribute('aria-current', 'true');
    }

    const observer = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
            if (entry.isIntersecting) mark(byId[entry.target.id]);
        });
        // Above §1 (on load, or back at the top) no entry's section crosses the
        // band yet: mark the first entry so the contents always show where
        // reading starts.
        if (first.getBoundingClientRect().top > window.innerHeight * 0.3) mark(links[0]);
    }, { rootMargin: '-20% 0px -70% 0px' });

    function update() {
        observer.disconnect();
        if (wide.matches) {
            sections.forEach(function (section) { observer.observe(section); });
        } else {
            mark(null);
        }
    }

    update();
    wide.addEventListener('change', update);
}

// Hero drawing: CSS restarts an animation whenever its element is shown again
// (the trace is hidden below 1024px), so drop the animation once it has run.
// It draws once, on load; never again on resize or rotation.
function initializeDrawOnce() {
    const draw = document.querySelector('.trace-h .draw');
    if (!draw) return;
    function stop() { draw.style.animation = 'none'; }
    draw.addEventListener('animationend', stop, { once: true });
    draw.addEventListener('animationcancel', stop, { once: true });
}
