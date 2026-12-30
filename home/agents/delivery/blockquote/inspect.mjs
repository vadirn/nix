import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
for (const [name, version] of Object.entries(require("./package.json").dependencies)) {
  if (require("./node_modules/" + name + "/package.json").version !== version)
    throw Error(
      "Run bun install --frozen-lockfile --ignore-scripts in home/agents/delivery/blockquote",
    );
}
const { chromium } = require("./node_modules/playwright-core");
const { PNG } = require("./node_modules/pngjs");

const fixture = JSON.parse(readFileSync(0, "utf8"));
const contexts = { body: ".body.markdown", log: "article.entry > .markdown" };
const viewport = { width: 700, height: 450 };

function luminance(png, x, y) {
  if (x < 0 || y < 0 || x >= png.width || y >= png.height)
    throw Error("Pixel outside captured viewport");
  const start = 4 * (png.width * y + x);
  const [r, g, b] = [...png.data.subarray(start, start + 3)]
    .map((n) => n / 255)
    .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function contrast(a, b) {
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

function textIsVisible(pixels, withoutText, rect) {
  if (rect.left < 0 || rect.top < 0 || rect.right > pixels.width || rect.bottom > pixels.height)
    return false;
  let columns = 0;
  for (let x = Math.ceil(rect.left); x < Math.floor(rect.right); x++) {
    for (let y = Math.ceil(rect.top); y < Math.floor(rect.bottom); y++) {
      if (contrast(luminance(pixels, x, y), luminance(withoutText, x, y)) >= 3) {
        columns++;
        break;
      }
    }
  }
  return columns >= rect.width / 5 && columns > 0;
}

function evaluateMark(png, withoutText, box) {
  const x = Math.round(box.x);
  const top = Math.ceil(box.y) + 2;
  const end = Math.floor(box.bottom) - 2;
  if (x < 4 || top < 0 || end > png.height || x >= png.width || end <= top)
    throw Error("Quotation outside the captured area");
  const [plain, quote, follow] = box.text;
  const indent = quote.left - plain.left;
  const inside = Math.min(png.width, Math.floor(quote.left)) - 1;
  let ratio = 1;
  for (let px = x; px < Math.min(x + 5, inside); px++) {
    const measures = [];
    for (let y = top; y < end; y++) {
      const fg = luminance(png, px, y);
      const outside = luminance(png, x - 4, y);
      const fill = luminance(png, inside, y);
      measures.push(Math.min(contrast(outside, fg), contrast(fill, fg)));
    }
    measures.sort((a, b) => a - b);
    if (measures.length) ratio = Math.max(ratio, measures[Math.floor(0.1 * measures.length)]);
  }

  const dark = luminance(png, x - 4, top) < 0.5;
  if ((box.scheme === "dark") !== dark) throw Error("Wrong background for this theme");
  return {
    indent,
    contrast: ratio,
    aligned: plain.left === follow.left && plain.left === box.x,
    fits: box.fits,
    visible:
      box.visible &&
      end - top >= 12 &&
      box.text.every((rect) => textIsVisible(png, withoutText, rect)),
  };
}

async function inspect(context, scheme) {
  let requested = false;
  await context.route("**/*", (route) => {
    requested = true;
    return route.abort();
  });
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
  await page.setContent(`<!doctype html><html lang="en"><head>
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; font-src data:; base-uri 'none'; form-action 'none'">
    </head><body><div class="content scroll-region" style="padding-block:var(--page-gap)"></div></body></html>`);
  await page.evaluate(async ({ head, body, css }) => {
    const style = document.createElement("style");
    style.textContent = css;
    document.head.append(style);
    function append(target, html, tags) {
      const template = document.createElement("template");
      template.innerHTML = html;
      for (const el of template.content.querySelectorAll("*")) {
        if (
          !tags.includes(el.localName) ||
          el.getAttributeNames().some((name) => name.startsWith("on"))
        )
          throw Error("Unexpected markup in the static page");
        el.removeAttribute("href");
        el.removeAttribute("xlink:href");
      }
      target.append(template.content);
    }
    append(document.head, head, ["title", "style"]);
    append(document.querySelector(".content"), body, [
      "main",
      "nav",
      "a",
      "header",
      "span",
      "h1",
      "h2",
      "div",
      "p",
      "blockquote",
      "article",
      "button",
      "svg",
      "title",
      "circle",
      "path",
      "rect",
    ]);
    document.body.getBoundingClientRect();
    await document.fonts.ready;
    if (![...document.fonts].some((f) => f.family.includes("Literata") && f.status === "loaded"))
      throw Error("Literata did not load");
  }, fixture);
  if (
    (await page.evaluate(() => matchMedia("(prefers-color-scheme: dark)").matches)) !==
    (scheme === "dark")
  )
    throw Error("Wrong theme");
  const image = await page.screenshot({ animations: "disabled" });
  const withoutText = PNG.sync.read(
    await page.screenshot({
      animations: "disabled",
      style: `.markdown p, .markdown p * {
        -webkit-text-fill-color: transparent !important;
        -webkit-text-stroke-color: transparent !important;
        text-shadow: none !important;
      }`,
    }),
  );
  if (requested) throw Error("Unexpected browser request");
  writeFileSync(scheme + ".png", image, { flag: "wx", mode: 0o600 });
  const pixels = PNG.sync.read(image);
  const results = {};
  for (const [surface, selector] of Object.entries(contexts)) {
    const box = await page.locator(selector).evaluate((el) => {
      const [plain, quote, follow] = el.children;
      if (
        el.children.length !== 3 ||
        plain.tagName !== "P" ||
        quote.tagName !== "BLOCKQUOTE" ||
        follow.tagName !== "P" ||
        quote.children.length !== 1 ||
        quote.firstElementChild.tagName !== "P" ||
        plain.textContent !== "This line is the writer’s own." ||
        quote.firstElementChild.textContent !== "This sentence comes from someone else." ||
        follow.textContent !== "The writer continues here."
      )
        throw Error("Missing quotation or neighboring paragraphs");
      const inner = quote.firstElementChild;
      const rect = quote.getBoundingClientRect();
      const ink = inner.getBoundingClientRect();
      const paragraphs = [plain, inner, follow];
      const text = paragraphs.map((p) => {
        const range = document.createRange();
        range.selectNodeContents(p);
        return range.getBoundingClientRect().toJSON();
      });
      const visible = paragraphs.every(
        (p) =>
          p.checkVisibility({ opacityProperty: true, visibilityProperty: true }) &&
          p.getBoundingClientRect().height > 0 &&
          getComputedStyle(p).color !== "rgba(0, 0, 0, 0)",
      );
      return {
        x: rect.left,
        y: rect.top,
        bottom: rect.bottom,
        text,
        fits:
          inner.scrollWidth <= inner.clientWidth &&
          rect.right <= innerWidth &&
          rect.bottom <= innerHeight &&
          ink.bottom <= rect.bottom &&
          ink.top >= rect.top,
        visible,
      };
    });
    results[surface + "/" + scheme] = evaluateMark(pixels, withoutText, { ...box, scheme });
  }
  return results;
}

const browser = await chromium.launch({ headless: true, chromiumSandbox: true });
try {
  const results = {};
  for (const scheme of ["light", "dark"]) {
    const context = await browser.newContext({
      viewport,
      deviceScaleFactor: 1,
      colorScheme: scheme,
      javaScriptEnabled: false,
      offline: true,
      serviceWorkers: "block",
    });
    Object.assign(results, await inspect(context, scheme));
    await context.close();
  }
  process.stdout.write(JSON.stringify({ version: browser.version(), results }));
} finally {
  await browser.close();
}
