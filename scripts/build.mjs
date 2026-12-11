import { build } from "esbuild";
import fs from "node:fs";
import path from "node:path";
const { metafile } = await build({
  entryPoints: ["ui/app.jsx"],
  outfile: "web/app.js",
  assetNames: "fonts/[name]",
  loader: { ".woff2": "file" },
  plugins: [{
    name: "katex-woff2",
    setup(builder) {
      // The supported browsers need only WOFF2. Serve the unmodified fonts
      // from the packaged app; no data URLs, CDN or changes to font-src.
      builder.onLoad({ filter: /[\\/]katex[\\/]dist[\\/]katex\.min\.css$/ }, ({ path }) => ({
        loader: "css",
        contents: fs.readFileSync(path, "utf8").replace(/,\s*url\([^()]+\.(?:woff|ttf)\)\s*format\("(?:woff|truetype)"\)/g, ""),
      }));
    },
  }],
  bundle: true,
  minify: true,
  metafile: true,
  format: "esm",
  target: ["chrome111", "edge111", "firefox115"],
  jsx: "automatic",
  define: { "process.env.NODE_ENV": '"production"' },
  legalComments: "eof",
  logLevel: "info",
});
const expectedFonts = fs.readFileSync("PUBLISH_FILES.txt", "utf8").split(/\r?\n/)
  .filter((p) => p.startsWith("web/fonts/")).sort();
const builtFonts = Object.keys(metafile.outputs).filter((p) => p.startsWith("web/fonts/")).sort();
if (!builtFonts.length || JSON.stringify(builtFonts) !== JSON.stringify(expectedFonts)) {
  throw new Error("Built fonts differ from the publication allowlist");
}
const packages = new Set();
for (const key of new Set(
  Object.values(metafile.outputs).flatMap((o) =>
    Object.entries(o.inputs)
      .filter(([, v]) => v.bytesInOutput > 0)
      .map(([k]) => k),
  ),
)) {
  if (!key.includes("node_modules/")) continue;
  let d = path.dirname(path.resolve(key));
  while (d !== path.dirname(d)) {
    if (fs.existsSync(path.join(d, "package.json"))) {
      const m = JSON.parse(fs.readFileSync(path.join(d, "package.json")));
      if (m.name && m.version) {
        packages.add(d);
        break;
      }
    }
    d = path.dirname(d);
  }
}
const out = [
  "CC Frontstage — third-party notices",
  "The upstream projects below remain under their respective licenses. The Claude Code CLI is installed separately and is not distributed in this product.",
];
for (const dir of [...packages].sort()) {
  const meta = JSON.parse(fs.readFileSync(path.join(dir, "package.json")));
  let names = fs
    .readdirSync(dir)
    .filter(
      (n) =>
        /^(licen[sc]e|copying|notice)([.-]|$)/i.test(n) &&
        fs.statSync(path.join(dir, n)).isFile(),
    );
  out.push(
    "\n==== " + meta.name + " " + meta.version + " (" + meta.license + ") ====",
  );
  if (!names.length) {
    const alt =
      "packaging/notices/npm-" + meta.name.replace(/\W/g, "-") + ".txt";
    if (!fs.existsSync(alt)) {
      console.error("MISSING", meta.name, meta.version, meta.repository);
      process.exitCode = 1;
    }
  }
  for (const f of names) out.push(fs.readFileSync(path.join(dir, f), "utf8"));
}
if (fs.existsSync("packaging/notices"))
  for (const f of fs.readdirSync("packaging/notices").sort())
    out.push(
      "\n==== " +
        f +
        " ====\n" +
        fs.readFileSync(path.join("packaging/notices", f), "utf8"),
    );
fs.writeFileSync("web/notices.txt", out.join("\n").replace(/\r+\n/g, "\n"), "utf8");
console.log("Bundled license notices:", packages.size);
