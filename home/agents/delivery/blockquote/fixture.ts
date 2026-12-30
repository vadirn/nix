import { readFileSync } from "node:fs";
import { plugin } from "bun";
import { compile } from "svelte/compiler";
import { render } from "svelte/server";
import { markdown } from "./src/lib/markdown.ts";

plugin({
  name: "crux-item-ssr",
  setup(build) {
    build.onLoad({ filter: /\.svelte$/ }, async ({ path }) => {
      if (path.endsWith("/Outline.svelte")) {
        return {
          loader: "js",
          contents: 'export default function unused(){throw Error("Unexpected project outline")}',
        };
      }
      const source = await Bun.file(path).text();
      const component = compile(source, { filename: path, generate: "server", css: "injected" });
      return { loader: "js", contents: component.js.code };
    });
  },
});

const { default: Page } = await import("./src/routes/i/[ref]/+page.svelte");
const body = markdown(
  "This line is the writer’s own.\n\n> This sentence comes from someone else.\n\nThe writer continues here.",
);
const data = {
  view: "item",
  key: "DEMO",
  line: {
    ref: "DEMO-36",
    heading: "A note on quotations",
    kind: "work",
    status: "open",
    risk: null,
    crux: false,
    facet: null,
  },
  trail: [],
  blockers: [],
  doneConditions: [],
  exclusions: [],
  decisions: [],
  body,
  notes: [
    {
      address: "DEMO-4K9J",
      kind: "observation",
      created: "2026-12-30T12:00:00.000Z",
      body,
      url: null,
      safeHref: null,
    },
  ],
};
const rendered = render(Page, { props: { data } });
const css = readFileSync("src/app.css", "utf8").replace(
  /url\("(\/fonts\/[\w/-]+\.woff2)"\)/g,
  (_, path) => 'url("data:font/woff2;base64,' + readFileSync("static" + path, "base64") + '")',
);
await Bun.write("../page.json", JSON.stringify({ head: rendered.head, body: rendered.body, css }));
