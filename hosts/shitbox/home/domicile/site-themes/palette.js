// Catppuccin's names for the desk's colours, and the CSS variables live.js
// compiles the styles to.
globalThis.ctpPalette = (() => {
  const rgbOf = (hex) => [1, 3, 5].map((at) => Number.parseInt(hex.slice(at, at + 2), 16));
  const hexOf = (rgb) => `#${rgb.map((c) => Math.round(c).toString(16).padStart(2, "0")).join("")}`;
  // `weight` of `b`, in sRGB as color-mix and Less's mix are.
  const mix = (a, b, weight) => {
    const [from, to] = [rgbOf(a), rgbOf(b)];
    return hexOf(from.map((c, i) => c + (to[i] - c) * weight));
  };

  // Less's toHSL, which #lib.hslify printed: degrees and percentages.
  const hslOf = ([r, g, b]) => {
    const [rr, gg, bb] = [r / 255, g / 255, b / 255];
    const max = Math.max(rr, gg, bb);
    const min = Math.min(rr, gg, bb);
    const l = (max + min) / 2;
    const d = max - min;
    if (d === 0) {
      return [0, 0, l * 100];
    }
    const s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
    const h = max === rr ? (gg - bb) / d + (gg < bb ? 6 : 0) : max === gg ? (bb - rr) / d + 2 : (rr - gg) / d + 4;
    return [h * 60, s * 100, l * 100];
  };

  // The styles' filters paint an icon one colour and keep its alpha. An SVG
  // filter does that exactly, where Catppuccin's CSS filter chains were each
  // searched for by a solver.
  const filterOf = (hex) => {
    const svg =
      "<svg xmlns='http://www.w3.org/2000/svg'><filter id='f' color-interpolation-filters='sRGB'>" +
      `<feFlood flood-color='${hex}'/><feComposite in2='SourceGraphic' operator='in'/></filter></svg>`;
    return `url("data:image/svg+xml,${encodeURIComponent(svg)}#f")`;
  };

  const fromHsl = ([h, s, l]) => {
    const [ss, ll] = [s / 100, l / 100];
    const k = (n) => (n + h / 30) % 12;
    const a = ss * Math.min(ll, 1 - ll);
    return [0, 8, 4].map((n) => 255 * (ll - a * Math.max(-1, Math.min(k(n) - 3, 9 - k(n), 1))));
  };
  const clamp = (low, value, high) => Math.min(high, Math.max(low, value));

  // Less's blend modes, per channel in 0..1.
  const multiply = (cb, cs) => cb * cs;
  const screen = (cb, cs) => cb + cs - cb * cs;
  const hardlight = (cb, cs) => (cs <= 0.5 ? multiply(cb, cs * 2) : screen(cb, cs * 2 - 1));
  const BLENDS = {
    multiply,
    screen,
    hardlight,
    overlay: (cb, cs) => hardlight(cs, cb),
    softlight: (cb, cs) => {
      let [d, e] = [1, cb];
      if (cs > 0.5) {
        e = 1;
        d = cb > 0.25 ? Math.sqrt(cb) : ((16 * cb - 12) * cb + 4) * cb;
      }
      return cb - (1 - 2 * cs) * e * (d - cb);
    },
    difference: (cb, cs) => Math.abs(cb - cs),
    exclusion: (cb, cs) => cb + cs - 2 * cb * cs,
    negation: (cb, cs) => 1 - Math.abs(cb + cs - 1),
  };

  // live.js's recipes, as CSS computes the relative colours it prints.
  // Returns [rgb, alpha].
  const evaluate = (recipe, palette) => {
    const [kind, ...args] = recipe;
    switch (kind) {
      case "var":
        return [rgbOf(palette[args[0]]), 1];
      case "color":
        return [args[0], args[1]];
      case "alpha": {
        const [rgb, alpha] = evaluate(args[0], palette);
        return [rgb, clamp(0, args[1] === "=" ? args[2] : alpha + args[2], 1)];
      }
      case "hsl": {
        const [rgb, alpha] = evaluate(args[0], palette);
        const hsl = hslOf(rgb);
        const at = "hsl".indexOf(args[1][0]);
        const changed = args[1][1] === "+" ? hsl[at] + args[2] : hsl[at] * args[2];
        hsl[at] = at === 0 ? (changed + 360) % 360 : clamp(0, changed, 100);
        return [fromHsl(hsl), alpha];
      }
      case "mix": {
        const [[a, alphaA], [b, alphaB], weight] = [evaluate(args[0], palette), evaluate(args[1], palette), args[2]];
        return [a.map((c, i) => c * weight + b[i] * (1 - weight)), alphaA * weight + alphaB * (1 - weight)];
      }
      case "blend": {
        // Less's colorBlend, alpha compositing included.
        const [[b, alphaB], [s, alphaS]] = [evaluate(args[1], palette), evaluate(args[2], palette)];
        const alpha = alphaS + alphaB * (1 - alphaS);
        const mode = BLENDS[args[0]];
        const rgb = b.map((cb255, i) => {
          const [cb, cs] = [cb255 / 255, s[i] / 255];
          let cr = mode(cb, cs);
          if (alpha) {
            cr = (alphaS * cs + alphaB * (cb - alphaS * (cb + cs - cr))) / alpha;
          }
          return cr * 255;
        });
        return [rgb, alpha];
      }
      default:
        throw new Error(`no recipe ${kind}`);
    }
  };

  const channels = (id, rgb) => {
    const [h, s, l] = hslOf(rgb);
    const [r, g, b] = rgb.map(Math.round);
    return [
      `--ctp-live-${id}-rgb: ${r}, ${g}, ${b};`,
      `--ctp-live-${id}-hsl: ${h}, ${s}%, ${l}%;`,
      `--ctp-live-${id}-h: ${h};`,
      `--ctp-live-${id}-s: ${s}%;`,
      `--ctp-live-${id}-l: ${l}%;`,
      `--ctp-live-${id}-r: ${r};`,
      `--ctp-live-${id}-g: ${g};`,
      `--ctp-live-${id}-b: ${b};`,
    ];
  };

  /**
   * The rules that set a palette, by Catppuccin name, for live.js's output:
   * each colour, its channels and its filter, and the channels of the
   * colours derived from it that the styles read, `derived` by id.
   */
  const rules = (palette, derived) => {
    const named = Object.entries(palette).flatMap(([name, hex]) => [
      `--ctp-live-${name}: ${hex};`,
      `--ctp-live-${name}-filter: ${filterOf(hex)};`,
      ...channels(name, rgbOf(hex)),
    ]);
    const read = Object.entries(derived).flatMap(([id, recipe]) => {
      const [rgb, alpha] = evaluate(recipe, palette);
      return [`--ctp-live-${id}: rgb(${rgb.map(Math.round).join(" ")} / ${alpha});`, ...channels(id, rgb)];
    });
    return `:root { ${[...named, ...read].join(" ")} }`;
  };

  /**
   * Catppuccin's palette from the desk's theme: the custom properties the
   * domicile-svelte theme package writes, and the theme's light or dark.
   * Catppuccin names more shades than tinted8 has; the rest are mixes.
   */
  const fromTheme = (properties, variant) => {
    const token = (name) => {
      const value = properties[`--${name}`];
      if (typeof value !== "string" || !/^#[0-9a-f]{6}$/i.test(value)) {
        throw new Error(`the theme has no colour --${name}`);
      }
      return value.toLowerCase();
    };
    const dark = variant === "dark";
    const base = token("ui-global-normal-background");
    const text = token("ui-global-normal-foreground");
    // tinted8's recessed background is brighter in a light theme; Catppuccin's
    // mantle and crust are darker in both.
    const mantle = dark ? token("ui-global-dark-background") : mix(base, text, 0.06);
    const crust = dark ? mix(mantle, "#000000", 0.3) : mix(base, text, 0.12);
    const surface1 = token("ui-border-normal");
    const overlay0 = token("palette-gray");
    const subtext0 = token("ui-global-dark-foreground");
    const redBright = token("palette-red-bright");
    return {
      rosewater: mix(redBright, text, 0.6),
      flamingo: mix(redBright, text, 0.4),
      pink: token("palette-magenta-bright"),
      mauve: token("palette-magenta"),
      red: token("palette-red"),
      maroon: redBright,
      peach: token("palette-orange"),
      yellow: token("palette-yellow"),
      green: token("palette-green"),
      teal: token("palette-cyan"),
      sky: token("palette-cyan-bright"),
      sapphire: mix(token("palette-cyan"), token("palette-blue"), 0.5),
      blue: token("palette-blue"),
      lavender: token("palette-blue-bright"),
      text,
      subtext1: mix(subtext0, text, 0.5),
      subtext0,
      overlay2: mix(overlay0, subtext0, 0.66),
      overlay1: mix(overlay0, subtext0, 0.33),
      overlay0,
      surface2: mix(surface1, overlay0, 0.5),
      surface1,
      surface0: token("ui-global-light-background"),
      base,
      mantle,
      crust,
      accent: token("ui-accent-normal"),
    };
  };

  return { rules, fromTheme };
})();
