// A Less plugin that keeps Catppuccin's palette live: each colour prints as a
// CSS variable the extension sets from the desk's theme, and Less's colour
// functions print CSS relative colours of it.
//
// A live colour is a Color whose rgb is the compiled flavour's, so whatever
// Less computes from it statically (contrast, a guard, arithmetic) still sees
// real numbers. It also carries a recipe, which palette.js evaluates at run
// time for a colour whose channels a style reads: `hue(darken(@base, 5%))`
// prints `var(--ctp-live-<id>-h)`, and stderr says `derived <id> <recipe>`.
//
// What still prints a static value from a live colour says `static <what>`
// on stderr, and build.py counts it.

const { createHash } = require("node:crypto");

module.exports = {
  install(less) {
    const { Color, Dimension, Anonymous, Quoted } = less.tree;
    const registry = less.functions.functionRegistry;
    // Captured first: add() replaces the built-ins in this same registry.
    const builtin = { ...registry.getLocalFunctions() };
    const add = (name, fn) => registry.add(name, fn);
    const report = (what) => process.stderr.write(`static ${what}\n`);

    class Live extends Color {
      constructor(rgb, alpha, live, recipe) {
        super(rgb, alpha);
        this.live = live;
        this.recipe = recipe;
      }
      toCSS() {
        return this.live;
      }
      operate(...args) {
        report("operation");
        return super.operate(...args);
      }
    }

    const isLive = (node) => node instanceof Live;

    // A literal colour in a flavour's scope prints as that flavour's nearest
    // palette colour, by OKLab distance: a site's own grey or white follows
    // the theme too. build.py names the palettes in CTP_PALETTES.
    const palettes = JSON.parse(process.env.CTP_PALETTES ?? "{}");
    const linear = (c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
    const oklab = (rgb) => {
      const [r, g, b] = rgb.map((c) => linear(c / 255));
      const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
      const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
      const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
      return [
        0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
        1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
        0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
      ];
    };
    const labs = Object.fromEntries(
      Object.entries(palettes).map(([flavor, palette]) => [
        flavor,
        Object.entries(palette)
          .filter(([name]) => name !== "accent")
          .map(([name, hex]) => [name, oklab([1, 3, 5].map((at) => Number.parseInt(hex.slice(at, at + 2), 16)))]),
      ]),
    );
    const flavorOf = (context) => {
      for (const frame of context?.frames ?? []) {
        // A mixin's frame holds its evaluated arguments: @flavor is a keyword
        // there. Anything else is not evaluated yet, and must stay so.
        const found = frame.variable?.("@flavor");
        if (found !== undefined) {
          const value = found.value?.value;
          return typeof value === "string" ? value : undefined;
        }
      }
      return undefined;
    };
    const nearest = (color, context) => {
      if (color instanceof Live || !(color instanceof Color) || color.alpha === 0) {
        return color;
      }
      // Mixin definitions evaluate outside any flavour too; only a call's
      // output, inside #catppuccin(@flavor), prints.
      const flavor = flavorOf(context);
      if (labs[flavor] === undefined) {
        return color;
      }
      const [live, recipe] = closest(flavor, color.rgb, color.alpha);
      const mapped = new Live(color.rgb, color.alpha, live, recipe);
      // A keyword such as `red` also names a palette entry: `@@option`
      // reads its value.
      mapped.value = color.value;
      return mapped;
    };
    // The nearest palette colour's CSS and recipe, `alpha` kept.
    const closest = (flavor, rgb, alpha) => {
      const lab = oklab(rgb);
      const [name] = labs[flavor]
        .map(([each, at]) => [each, (at[0] - lab[0]) ** 2 + (at[1] - lab[1]) ** 2 + (at[2] - lab[2]) ** 2])
        .reduce((best, each) => (each[1] < best[1] ? each : best));
      const live = `var(--ctp-live-${name})`;
      return alpha < 1
        ? [`rgb(from ${live} r g b / ${alpha})`, ["alpha", ["var", name], "=", alpha]]
        : [live, ["var", name]];
    };
    const colorEval = Color.prototype.eval;
    Color.prototype.eval = function (context) {
      return nearest(colorEval.call(this, context), context);
    };
    const callEval = less.tree.Call.prototype.eval;
    less.tree.Call.prototype.eval = function (context) {
      return nearest(callEval.call(this, context), context);
    };
    // A custom property's value stays text, colours in it included.
    const literal = /#([0-9a-f]{8}|[0-9a-f]{6}|[0-9a-f]{3,4})\b|rgba?\(\s*(\d+),\s*(\d+),\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)/gi;
    const anonymousEval = Anonymous.prototype.eval;
    Anonymous.prototype.eval = function (context) {
      const result = anonymousEval.call(this, context);
      const flavor = flavorOf(context);
      if (labs[flavor] === undefined || typeof result.value !== "string" || !literal.test(result.value)) {
        return result;
      }
      literal.lastIndex = 0;
      const value = result.value.replace(literal, (text, hex, r, g, b, a) => {
        let rgb;
        let alpha = 1;
        if (hex !== undefined) {
          const full = hex.length <= 4 ? [...hex].map((c) => c + c).join("") : hex;
          rgb = [0, 2, 4].map((at) => Number.parseInt(full.slice(at, at + 2), 16));
          alpha = full.length === 8 ? Number.parseInt(full.slice(6), 16) / 255 : 1;
        } else {
          rgb = [r, g, b].map(Number);
          alpha = a === undefined ? 1 : Number(a);
        }
        return alpha === 0 ? text : closest(flavor, rgb, alpha)[0];
      });
      return new Anonymous(value, result.index, result.currentFileInfo, result.mapLines, result.rulesetLike, result.visibilityInfo);
    };
    const css = (node) => node.toCSS({});
    const recipeOf = (node) =>
      isLive(node) ? node.recipe : ["color", node.rgb.map(Math.round), node.alpha];
    const relive = (result, live, recipe) =>
      result instanceof Color ? new Live(result.rgb, result.alpha, live, recipe) : result;
    const number = (amount) => amount.value;

    // The name palette.js gives a live colour's channels.
    const idOf = (node) => {
      if (node.recipe[0] === "var") {
        return node.recipe[1];
      }
      const json = JSON.stringify(node.recipe);
      const id = `x${createHash("sha256").update(json).digest("hex").slice(0, 10)}`;
      process.stderr.write(`derived ${id} ${json}\n`);
      return id;
    };
    const channel = (node, name) => `var(--ctp-live-${idOf(node)}-${name})`;

    // Variable names keep the style's own `--ctp-*` free: its .css-variables()
    // mixin prints `--ctp-base: <@base>`, and a property defined from itself
    // is invalid.
    add("ctp", (name, color) => new Live(color.rgb, color.alpha, `var(--ctp-live-${name.value})`, ["var", name.value]));

    // #lib.rgbify and #lib.hslify: channel lists for rgb(@rgb / a) and the like.
    const lists = {
      rgb: (color) => color.rgb.map(Math.round).join(", "),
      hsl: (color) => {
        const { h, s, l } = color.toHSL();
        return `${h}, ${s * 100}%, ${l * 100}%`;
      },
    };
    for (const [kind, list] of Object.entries(lists)) {
      add(`ctp-${kind}`, (color) => new Anonymous(isLive(color) ? channel(color, kind) : list(color)));
    }

    // A channel of a live colour: its static number, printed as a variable.
    class Channel extends Dimension {
      constructor(static_, variable) {
        super(static_.value, static_.unit);
        this.variable = variable;
      }
      toCSS() {
        return this.variable;
      }
      // A custom property's value prints through genCSS.
      genCSS(context, output) {
        output.add(this.variable);
      }
    }
    // Arithmetic with a channel, either side: calc() of its variable.
    const operate = Dimension.prototype.operate;
    Dimension.prototype.operate = function (context, op, other) {
      const result = operate.call(
        this instanceof Channel ? new Dimension(this.value, this.unit) : this,
        context,
        op,
        other instanceof Channel ? new Dimension(other.value, other.unit) : other,
      );
      if (!(this instanceof Channel) && !(other instanceof Channel)) {
        return result;
      }
      if (!["+", "-", "*", "/"].includes(op)) {
        report(`channel ${op}`);
        return result;
      }
      return new Channel(result, `calc(${css(this)} ${op} ${css(other)})`);
    };
    const channels = { hue: "h", saturation: "s", lightness: "l", red: "r", green: "g", blue: "b" };
    for (const [name, short] of Object.entries(channels)) {
      const original = builtin[name];
      add(name, function (color) {
        const result = original.call(this, color);
        return isLive(color) ? new Channel(result, channel(color, short)) : result;
      });
    }

    // `%("%s %s% …", hue(c), saturation(c), …)`: Less doubles the `%` after a
    // percentage and folds `%%` into one. A variable holds its own `%`.
    const format = builtin["%"];
    add("%", function (...args) {
      const result = format.apply(this, args);
      if (!args.some((each) => each instanceof Channel)) {
        return result;
      }
      return new Quoted(result.quote, result.value.replace(/(var\(--ctp-live-[\w-]+-[sl]\))%/g, "$1"), result.escaped);
    });

    // hsl(hue(@base), saturation(@base), 90%) and the like.
    for (const name of ["hsl", "hsla", "rgb", "rgba"]) {
      const original = builtin[name];
      add(name, function (...args) {
        const result = original.apply(this, args);
        if (args.some((each) => each instanceof Channel)) {
          return relive(result, `${name}(${args.map(css).join(", ")})`, ["color", result.rgb, result.alpha]);
        }
        return result;
      });
    }

    const clamped = (expression) => `clamp(0, ${expression}, 100)`;
    const hsl = (color, h, s, l) => `hsl(from ${css(color)} ${h} ${s} ${l})`;
    const rgbAlpha = (color, alpha) => `rgb(from ${css(color)} r g b / ${alpha})`;

    // Each takes the live argument and the rest, and returns its CSS and the
    // recipe palette.js evaluates.
    const rules = {
      fade: (c, amount) => [rgbAlpha(c, number(amount) / 100), ["alpha", c.recipe, "=", number(amount) / 100]],
      fadein: (c, amount) => [
        rgbAlpha(c, `clamp(0, alpha + ${number(amount) / 100}, 1)`),
        ["alpha", c.recipe, "+", number(amount) / 100],
      ],
      fadeout: (c, amount) => [
        rgbAlpha(c, `clamp(0, alpha - ${number(amount) / 100}, 1)`),
        ["alpha", c.recipe, "+", -number(amount) / 100],
      ],
      darken: (c, amount, method) =>
        method?.value === "relative"
          ? [hsl(c, "h", "s", `calc(l * ${1 - number(amount) / 100})`), ["hsl", c.recipe, "l*", 1 - number(amount) / 100]]
          : [hsl(c, "h", "s", clamped(`l - ${number(amount)}`)), ["hsl", c.recipe, "l+", -number(amount)]],
      lighten: (c, amount, method) =>
        method?.value === "relative"
          ? [
              hsl(c, "h", "s", clamped(`l * ${1 + number(amount) / 100}`)),
              ["hsl", c.recipe, "l*", 1 + number(amount) / 100],
            ]
          : [hsl(c, "h", "s", clamped(`l + ${number(amount)}`)), ["hsl", c.recipe, "l+", number(amount)]],
      saturate: (c, amount) => [hsl(c, "h", clamped(`s + ${number(amount)}`), "l"), ["hsl", c.recipe, "s+", number(amount)]],
      desaturate: (c, amount) => [
        hsl(c, "h", clamped(`s - ${number(amount)}`), "l"),
        ["hsl", c.recipe, "s+", -number(amount)],
      ],
      greyscale: (c) => [hsl(c, "h", "0", "l"), ["hsl", c.recipe, "s*", 0]],
      spin: (c, amount) => [hsl(c, `calc(h + ${number(amount)})`, "s", "l"), ["hsl", c.recipe, "h+", number(amount)]],
    };
    for (const [name, rule] of Object.entries(rules)) {
      const original = builtin[name];
      add(name, function (color, ...rest) {
        const result = original.call(this, color, ...rest);
        return isLive(color) ? relive(result, ...rule(color, ...rest)) : result;
      });
    }

    // Less mixes by the first colour's weight; color-mix takes it the same way.
    const mixers = {
      mix: (a, b, weight) => [a, b, weight === undefined ? 50 : number(weight)],
      average: (a, b) => [a, b, 50],
      tint: (c, weight) => [new Color([255, 255, 255]), c, weight === undefined ? 50 : number(weight)],
      shade: (c, weight) => [new Color([0, 0, 0]), c, weight === undefined ? 50 : number(weight)],
    };
    for (const [name, operands] of Object.entries(mixers)) {
      const original = builtin[name];
      add(name, function (...args) {
        const result = original.apply(this, args);
        // tint() and shade()'s white and black are literals too.
        const [a, b, weight] = operands(...args).map((each) => nearest(each, this.context));
        if (!isLive(a) && !isLive(b)) {
          return result;
        }
        return relive(result, `color-mix(in srgb, ${css(a)} ${weight}%, ${css(b)})`, [
          "mix",
          recipeOf(a),
          recipeOf(b),
          weight / 100,
        ]);
      });
    }

    // rgba(@color, a) and hsla(@color, a) set the alpha.
    for (const name of ["rgba", "hsla"]) {
      const original = registry.get(name);
      add(name, function (...args) {
        if (args.length === 2 && isLive(args[0])) {
          const result = builtin[name].apply(this, args);
          const alpha = args[1].unit?.numerator?.[0] === "%" ? args[1].value / 100 : args[1].value;
          return relive(result, rgbAlpha(args[0], alpha), ["alpha", args[0].recipe, "=", alpha]);
        }
        return original.apply(this, args);
      });
    }

    // Blends have no CSS form: palette.js computes them as derived colours.
    for (const name of ["multiply", "screen", "overlay", "softlight", "hardlight", "difference", "exclusion", "negation"]) {
      const original = builtin[name];
      add(name, function (a, b) {
        const result = original.call(this, a, b);
        if (!isLive(a) && !isLive(b)) {
          return result;
        }
        const blended = new Live(result.rgb, result.alpha, "", ["blend", name, recipeOf(a), recipeOf(b)]);
        blended.live = `var(--ctp-live-${idOf(blended)})`;
        return blended;
      });
    }

    // contrast() is not here: it picks one of its arguments by the flavour,
    // which the desk's light or dark matches.
    for (const name of ["hsvhue", "hsvsaturation", "hsvvalue", "alpha"]) {
      const original = builtin[name];
      add(name, function (...args) {
        if (args.some(isLive)) {
          report(name);
        }
        return original.apply(this, args);
      });
    }
  },
};
