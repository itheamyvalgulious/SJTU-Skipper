import { afterEach, beforeEach, expect, test } from "bun:test";
import { mkdir, mkdtemp, rename, rm, symlink, unlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { WorkspaceTool } from "./schemas";
import { Workspace } from "./workspace";

let root: string;
let cwd: string;
let workspace: Workspace;
const selector = "tikz-graphs/*.tex";
const graph = "tikz-graphs/Figure 1.v2.tex";
const other = "tikz-graphs/other.tex";
const local = (name: string) => path.join(cwd, name);
const source = (name: string) => path.join(root, "step", name);
const check = (tool: WorkspaceTool, path: string) => workspace.check(tool, { path }, "replace");
const edit = (patch: string) =>
  workspace.check(
    WorkspaceTool.EDIT,
    { input: `*** Begin Patch\n${patch}\n*** End Patch\n` },
    "apply_patch",
  );

beforeEach(async () => {
  root = await mkdtemp(path.join(tmpdir(), "workspace-"));
  cwd = path.join(root, "isolated");
  await mkdir(cwd);
  await mkdir(source(""));
  workspace = new Workspace(cwd);
});

afterEach(async () => {
  await rm(root, { recursive: true, force: true });
});

test("publishes each file delta once, including empty additions and renames", async () => {
  const files: Record<string, string> = { [selector]: source("tikz-graphs") };
  for (const name of ["source.md", "note_knowledge.md", "note_gossip.md", "note_notice.md"]) {
    files[name] = source(name);
    await writeFile(source(name), name);
  }
  await mkdir(source("tikz-graphs/sub"), { recursive: true });
  await writeFile(source(graph), "old");
  await writeFile(source("tikz-graphs/figure.svg"), "svg");
  await writeFile(source("tikz-graphs/sub/nested.tex"), "nested");
  await workspace.initialize(files, ["source.md"]);
  const note = "note_knowledge.md";
  expect(workspace.entries(false)).toEqual(
    new Map(
      [graph, "source.md", note, "note_gossip.md", "note_notice.md"].map((n) => [n, source(n)]),
    ),
  );
  expect(workspace.entries(true).get(graph)).toBe(local(graph));
  expect(await Bun.file(local("tikz-graphs/figure.svg")).exists()).toBe(false);
  expect(await Bun.file(local("tikz-graphs/sub/nested.tex")).exists()).toBe(false);
  expect(await workspace.changes()).toEqual([]);
  await check(WorkspaceTool.READ, "tikz-graphs");
  await check(WorkspaceTool.READ, `${graph}:1`);
  await check(WorkspaceTool.WRITE, note);
  await writeFile(local(note), "edited");
  expect(await workspace.changes()).toEqual([
    { file: note, path: source(note), previous: note, content: "edited" },
  ]);
  await check(WorkspaceTool.WRITE, graph);
  await writeFile(local(graph), "updated");
  expect(await workspace.changes()).toEqual([
    { file: graph, path: source(graph), previous: "old", content: "updated" },
  ]);
  await check(WorkspaceTool.WRITE, other);
  await writeFile(local(other), "");
  expect(await workspace.changes()).toStrictEqual([
    { file: other, path: source(other), content: "" },
  ]);
  expect(await workspace.changes()).toEqual([]);
  const moved = "tikz-graphs/new.tex";
  await edit(`*** Update File: ${other}\n*** Move to: ${moved}\n@@\n-\n+new`);
  await rename(local(other), local(moved));
  expect(await workspace.changes()).toStrictEqual([
    { file: other, path: source(other), previous: "", deleted: true },
    { file: moved, path: source(moved), content: "" },
  ]);
  await edit(`*** Delete File: ${moved}`);
  await unlink(local(moved));
  expect(await workspace.changes()).toStrictEqual([
    { file: moved, path: source(moved), previous: "", deleted: true },
  ]);
  expect(await workspace.changes()).toEqual([]);
  expect(await Bun.file(source(graph)).text()).toBe("old");
  await unlink(local(note));
  await expect(workspace.changes()).rejects.toThrow();
});

test("denies path aliases, unknown targets, and destructive edits of fixed files", async () => {
  await writeFile(source("source.md"), "source");
  await writeFile(source("note.md"), "note");
  const files = {
    "source.md": source("source.md"),
    "note.md": source("note.md"),
    [selector]: source("missing"),
  };
  await workspace.initialize(files, ["source.md"]);
  expect(workspace.resolve(other)).toEqual({
    path: source("missing/other.tex"),
    readonly: false,
    mutableName: true,
  });
  await writeFile(local(other), "x");
  for (const name of [
    selector,
    "tikz-graphs/a.svg",
    "tikz-graphs/sub/a.tex",
    "tikz-graphs/../note.md",
    "tikz-graphs/./a.tex",
    "tikz-graphs//a.tex",
    "tikz-graphs/a.tex:1",
    "tikz-graphs/\\a.tex",
    "/note.md",
    "../outside.tex",
    "file:///note.md",
  ]) {
    expect(workspace.resolve(name)).toBeUndefined();
    await expect(check(WorkspaceTool.WRITE, name)).rejects.toThrow();
  }
  await expect(check(WorkspaceTool.READ, "internal")).rejects.toThrow();
  await expect(check(WorkspaceTool.WRITE, "source.md")).rejects.toThrow();
  await expect(edit("*** Delete File: note.md")).rejects.toThrow();
  for (const [from, to] of [
    [other, "../outside.tex"],
    [other, "note.md"],
    ["note.md", other],
    ["source.md", other],
  ]) {
    await expect(
      edit(`*** Update File: ${from}\n*** Move to: ${to}\n@@\n-x\n+y`),
    ).rejects.toThrow();
  }
  await symlink(source("source.md"), local(graph));
  await expect(check(WorkspaceTool.WRITE, graph)).rejects.toThrow();
  await expect(workspace.changes()).rejects.toThrow();
  expect(await Bun.file(source("source.md")).text()).toBe("source");
});

test("copies only regular files and rejects ambiguous declarations", async () => {
  await writeFile(source("real.tex"), "original");
  await symlink(source("real.tex"), source("link.tex"));
  await expect(workspace.initialize({ [selector]: source("") }, [])).rejects.toThrow();
  await unlink(source("link.tex"));
  for (const key of ["**/*.tex", "g/*.*", "g/a*.tex", "g/../*.tex", "g/*"]) {
    await expect(workspace.initialize({ [key]: source("") }, [])).rejects.toThrow();
  }
  await expect(
    workspace.initialize({ [graph]: source("real.tex"), [selector]: source("") }, []),
  ).rejects.toThrow();
  await expect(workspace.initialize({ "missing.md": source("absent") }, [])).rejects.toThrow();
});

test("replaces reviewer snapshots without keeping stale files or removing internal files", async () => {
  const first = source("round-one.tex");
  const next = source("round-two.tex");
  await writeFile(first, "one");
  await writeFile(next, "two");
  await workspace.initialize({ [graph]: first, [other]: first }, [graph, other]);
  await writeFile(local("internal"), "keep");
  await workspace.initialize({ [other]: next }, [other]);
  expect(workspace.entries(true)).toEqual(new Map([[other, local(other)]]));
  expect(await Bun.file(local(other)).text()).toBe("two");
  expect(await Bun.file(local(graph)).exists()).toBe(false);
  expect(await Bun.file(local("internal")).text()).toBe("keep");
  await expect(check(WorkspaceTool.READ, graph)).rejects.toThrow();
  await expect(check(WorkspaceTool.WRITE, other)).rejects.toThrow();
  expect(await workspace.changes()).toEqual([]);
});

test("maps chunk documents to their original step paths and respects read-only selectors", async () => {
  await mkdir(source("chunks/0001"), { recursive: true });
  const original = source("chunks/0001/note.md");
  await writeFile(original, "chunk");
  await writeFile(source("example.tex"), "frozen");
  await workspace.initialize({ "note.md": original, [selector]: source("") }, [selector]);
  expect(workspace.resolve("tikz-graphs/example.tex")).toEqual({
    path: source("example.tex"),
    readonly: true,
    mutableName: false,
  });
  await expect(check(WorkspaceTool.WRITE, "tikz-graphs/example.tex")).rejects.toThrow();
  await expect(check(WorkspaceTool.WRITE, other)).rejects.toThrow();
  await writeFile(local("note.md"), "new");
  expect(await workspace.changes()).toEqual([
    { file: "note.md", path: original, previous: "chunk", content: "new" },
  ]);
});
