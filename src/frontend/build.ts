import { copyFile, cp, mkdir, rm } from "node:fs/promises";
import { resolve } from "node:path";
import { compileScript, compileStyle, compileTemplate, parse } from "@vue/compiler-sfc";
import type { BunPlugin } from "bun";

const root = resolve(import.meta.dir, "../..");
const outdir = resolve(import.meta.dir, "dist");
const styles = new Map<string, string>();
let styleIndex = 0;

function compileVue(source: string, filename: string): string {
  const { descriptor, errors } = parse(source, { filename });
  if (errors.length > 0) throw errors[0];
  const id = `data-v-${Bun.hash(filename).toString(16)}`;
  const scoped = descriptor.styles.some((style) => style.scoped);
  const imports: string[] = [];
  for (const style of descriptor.styles) {
    const result = compileStyle({
      source: style.content,
      filename,
      id,
      scoped: style.scoped ?? false,
    });
    if (result.errors.length > 0) throw result.errors[0];
    const path = `${filename}?style=${styleIndex++}`;
    styles.set(path, result.code);
    imports.push(`import ${JSON.stringify(path)};`);
  }

  let output = "";
  if (descriptor.script || descriptor.scriptSetup) {
    const script = compileScript(descriptor, {
      id,
      inlineTemplate: true,
    });
    output = `${script.content.replace("export default ", "const __sfc__ = ")}\n`;
  } else {
    const template = compileTemplate({
      source: descriptor.template?.content ?? "",
      filename,
      id,
      scoped,
    });
    if (template.errors.length > 0) throw template.errors[0];
    output = `${template.code}\nconst __sfc__ = { render };\n`;
  }
  const scopeLine = scoped ? `__sfc__.__scopeId = ${JSON.stringify(id)};\n` : "";
  return `${output}${imports.join("\n")}\n${scopeLine}export default __sfc__;`;
}

const vuePlugin: BunPlugin = {
  name: "vue-sfc",
  setup(build) {
    build.onLoad({ filter: /\.vue$/ }, async (args) => ({
      contents: compileVue(await Bun.file(args.path).text(), args.path),
      loader: "ts",
    }));
    build.onResolve({ filter: /\.vue\?style=\d+$/ }, (args) => ({
      path: args.path,
      namespace: "vue-style",
    }));
    build.onLoad({ filter: /.*/, namespace: "vue-style" }, (args) => ({
      contents: styles.get(args.path) ?? "",
      loader: "css",
    }));
  },
};

await mkdir(outdir, { recursive: true });
await rm(resolve(outdir, "chunks"), { recursive: true, force: true });
const result = await Bun.build({
  entrypoints: [resolve(import.meta.dir, "src/main.ts")],
  outdir,
  naming: { entry: "main.[ext]", chunk: "chunks/[name]-[hash].[ext]", asset: "[name].[ext]" },
  target: "browser",
  format: "esm",
  splitting: true,
  plugins: [vuePlugin],
});
if (!result.success) {
  for (const log of result.logs) console.error(log);
  process.exit(1);
}
await Bun.write(resolve(outdir, "index.html"), Bun.file(resolve(import.meta.dir, "index.html")));
await cp(resolve(import.meta.dir, "public"), outdir, { recursive: true });
await copyFile(
  resolve(root, "node_modules/hls.js/dist/hls.worker.js"),
  resolve(outdir, "hls.worker.js"),
);
await mkdir(resolve(outdir, "katex"), { recursive: true });
await copyFile(
  resolve(root, "node_modules/katex/dist/katex.min.css"),
  resolve(outdir, "katex/katex.min.css"),
);
await cp(
  resolve(root, "node_modules/katex/dist/fonts"),
  resolve(outdir, "katex/fonts"),
  { recursive: true },
);
