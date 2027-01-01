"use strict";
const meshFlight = (() => {
  const cl = (v, a, b) => Math.max(a, Math.min(v, b));
  const ease = (v) => {
    v = cl(v, 0, 1);
    return v * v * (3 - 2 * v);
  };
  function craft() {
    return (
      '<g class="glider">' +
      '<g class="mail"><path d="M-13 -8H13V8H-13Z" fill="#9aaad8"/><path class="lid" d="M-13 -8 L0 1 13 -8Z" fill="url(#fold)" stroke="#94add8" stroke-width=".6"/>' +
      '<g class="letter"><rect x="-10" y="-8" width="20" height="15" rx="1.5" fill="#fff"/><path d="M-7 -4H7M-7 -1H3" stroke="#93abdf" stroke-linecap="round"/></g>' +
      '<path d="M-13 -8L0 1 13 -8V8H-13Z" fill="url(#fold)" stroke="#dfeaff" stroke-width=".7"/><path d="M-13 8L-3 -1M13 8L3 -1" stroke="#94a6cd" stroke-width=".9"/><path class="flap" d="M-13 -8L0 1 13 -8" fill="#f6faff" stroke="#8294c0" stroke-width=".7"/></g>' +
      '<g class="plane"><path d="M18 0L-14 -12 -8 -1 -13 11Z" fill="#f9fcff" stroke="#f6fbff" stroke-width="1" stroke-linejoin="round"/>' +
      '<path d="M18 0L-8 -1 -13 11Z" fill="#c7daff"/><path d="M18 0L-7 2 -11 6 -8 -1Z" fill="#7796d3"/><path d="M18 0L-5 3 -13 11Z" fill="url(#fold)"/></g></g>'
    );
  }
  function animateFlight(f, t) {
    const p = cl((t - 0.17) / 0.64, 0, 1),
      progress = p * 0.64 + ease(p) * 0.36;
    const len = progress * f.length,
      at = (n) => f.curve.getPointAtLength(cl(n, 0, f.length));
    const pos = at(len),
      v1 = at(len - 1),
      v2 = at(len + 1);
    const angle = (Math.atan2(v2.y - v1.y, v2.x - v1.x) * 180) / Math.PI;
    const fold = ease((t - 0.112) / 0.07) * (1 - ease((t - 0.804) / 0.06));
    const flyScale = cl(innerHeight / 530, 0.54, 1);
    const shown = ease(t / 0.045) * (1 - ease((t - 0.948) / 0.05));
    f.glider.setAttribute("transform", "translate(" + pos.x + " " + pos.y + ") scale(" + flyScale + ")");
    f.glider.setAttribute("opacity", shown);
    f.plane.setAttribute("opacity", fold);
    f.plane.setAttribute(
      "transform",
      "rotate(" + angle + ") scale(" + (0.65 + 0.35 * fold) + " " + (0.04 + 0.96 * fold) + ")",
    );
    f.mail.setAttribute("opacity", 1 - fold);
    f.mail.setAttribute("transform", "scale(1 " + (1 - 0.85 * fold) + ")");
    const closed = ease((t - 0.065) / 0.06) * (1 - ease((t - 0.85) / 0.065));
    f.lid.setAttribute("transform", "translate(0 -8) scale(1 " + (closed * 2 - 1) + ") translate(0 8)");
    f.flap.setAttribute("opacity", closed);
    f.letter.setAttribute("opacity", 1 - closed);
    const delivery = 1 - ease(t / 0.07) + ease((t - 0.915) / 0.07);
    f.letter.setAttribute(
      "transform",
      "translate(" + -f.side * delivery * 19 + " " + (-7 * (1 - closed) - 3 * delivery) + ")",
    );
    const tailOpacity = (1 - ease((t - 0.805) / 0.136)) * 1;
    const step = cl(f.length / 22, 6, 11);
    f.tails.forEach((path, i) => {
      const head = len - 15 - i * step;
      if (head < 0 || tailOpacity === 0) {
        path.setAttribute("opacity", 0);
        return;
      }
      const end = at(head),
        start = at(head - step * 0.37);
      path.setAttribute("d", "M" + start.x + " " + start.y + " L" + end.x + " " + end.y);
      path.setAttribute("opacity", tailOpacity * (0.99 - i * 0.038));
    });
    const pop = Math.sin(Math.PI * cl((t - 0.895) / 0.105, 0, 1));
    f.target.style.setProperty("--bump", 1 + 0.23 * pop);
    f.target.style.setProperty("--jump", -3 * pop + "px");
  }
  // The native panel covers only the outer edge of the screen. Everything
  // outside the visible controls, including this canvas, stays click-through.
  function start(event, source, target, rail, left, tint, finished) {
    const sky = document.querySelector("#trails");
    const group = document.createElementNS("http://www.w3.org/2000/svg", "g");
    group.dataset.action = event.kind;
    group.dataset.from = event.from;
    group.dataset.to = event.to;
    group.innerHTML =
      '<path class="curve" fill="none"/><g class="fog" stroke-width="2.4">' +
      "<path/>".repeat(28) +
      "</g>" +
      craft();
    group.querySelector(".fog").setAttribute("stroke", event.kind === "handoff" ? "#ffdc96" : tint);
    sky.append(group);
    const f = { group, target, side: left ? 1 : -1, tails: [...group.querySelectorAll(".fog path")] };
    for (const part of ["plane", "mail", "lid", "letter", "flap", "glider", "curve"])
      f[part] = group.querySelector("." + part);
    const born = event.kind === "create";
    const duration = born ? 1760 : 1010;
    const startTime = performance.now();
    let frame = 0;
    function stop() {
      cancelAnimationFrame(frame);
      target.style.removeProperty("--bump");
      target.style.removeProperty("--jump");
      group.remove();
    }
    function draw(now) {
      if (!source.isConnected || !target.isConnected) {
        stop();
        finished();
        return;
      }
      const s = source.getBoundingClientRect(),
        d = target.getBoundingClientRect(),
        b = rail.getBoundingClientRect();
      const anchor = left ? b.right : b.left,
        dir = left ? 1 : -1;
      const sy = s.top + s.height / 2,
        ey = d.top + d.height / 2,
        mid = (sy + ey) / 2;
      const reach = Math.min(born ? 360 : 153, (left ? innerWidth - anchor : anchor) - 26);
      const x = (k) => anchor + dir * k;
      const up = ey >= sy ? 1 : -1;
      const y = (v) => cl(v, 23, innerHeight - 23);
      const height = born ? Math.min(121, innerHeight * 0.18) : 32;
      const path =
        "M" +
        x(14) +
        " " +
        sy +
        " C" +
        x(reach * 0.55) +
        " " +
        y(sy - up * height) +
        " " +
        x(reach) +
        " " +
        y(sy - up * height * 0.93) +
        " " +
        x(reach) +
        " " +
        mid +
        " C" +
        x(reach) +
        " " +
        y(ey + up * height * 0.93) +
        " " +
        x(reach * 0.55) +
        " " +
        y(ey + up * height) +
        " " +
        x(14) +
        " " +
        ey;
      if (path !== f.path) {
        f.path = path;
        f.curve.setAttribute("d", path);
        f.length = f.curve.getTotalLength();
      }
      const t = cl((now - startTime) / duration, 0, 1);
      animateFlight(f, t);
      if (t > 0.83 && born && target.classList.contains("appearing")) {
        event.landed = true;
        target.classList.remove("appearing");
        target.classList.add("landed");
      }
      if (t < 1) frame = requestAnimationFrame(draw);
      else {
        stop();
        finished();
      }
    }
    draw(startTime);
    return stop;
  }
  return start;
})();
