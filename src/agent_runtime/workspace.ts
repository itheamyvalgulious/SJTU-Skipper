import { lstatSync, readdirSync, realpathSync } from "node:fs";
import { copyFile, lstat, mkdir, readdir, realpath, unlink } from "node:fs/promises";
import path from "node:path";
import {
  expandPath,
  splitDelimitedPathEntry,
  splitPathAndSelPreferringLiteralSync,
} from "@oh-my-pi/pi-coding-agent/tools/path-utils";
import { editInspect } from "@oh-my-pi/pi-natives";
import { WorkspaceTool } from "./schemas";

type EditMode = Parameters<typeof editInspect>[0];

type Mapping = { path: string; readonly: boolean; mutableName: boolean };
type Change = { file: string; path: string; content?: string; previous?: string; deleted?: true };

function validName(name: string) {
  return (
    name === name.trim() &&
    !name.startsWith("~") &&
    !name.startsWith("@") &&
    !/[\\\0:;?[\]]/.test(name) &&
    name.split("/").every((part) => part !== "" && part !== "." && part !== "..")
  );
}

function selector(name: string) {
  const dot = name.lastIndexOf(".");
  const start = name.lastIndexOf("/") + 1;
  return dot < start ? "" : `${name.slice(0, start)}*${name.slice(dot)}`;
}

// Check the existing prefix too: a missing child can still escape through a link.
function inspect(target: string) {
  const stat = lstatSync(target, { throwIfNoEntry: false });
  if (stat) {
    if (stat.isSymbolicLink() || realpathSync(target) !== target)
      throw new Error(`Invalid workspace path: ${target}`);
  } else {
    const parent = path.dirname(target);
    if (parent !== target) inspect(parent);
  }
  return stat;
}

export class Workspace {
  private declarations = new Map<string, Mapping>();
  private published = new Map<string, string>();
  constructor(readonly cwd: string) {}

  private pending = Promise.resolve();

  exclusive<T>(action: () => Promise<T>): Promise<T> {
    const result = this.pending.then(action);
    this.pending = result.then(
      () => undefined,
      () => undefined,
    );
    return result;
  }

  resolve(logical: string): Mapping | undefined {
    if (!validName(logical) || logical.includes("*")) return;
    return this.lookupValidated(logical);
  }

  private lookupValidated(logical: string): Mapping | undefined {
    const exact = this.declarations.get(logical);
    if (exact) return exact;
    const rule = this.declarations.get(selector(logical));
    if (rule) return { ...rule, path: path.join(rule.path, path.basename(logical)) };
  }

  entries(local: boolean): Map<string, string> {
    const result = new Map<string, string>();
    for (const [name, rule] of this.declarations) {
      const star = name.indexOf("*");
      if (star === -1) {
        const file = local ? path.join(this.cwd, name) : rule.path;
        const stat = inspect(file);
        if (stat?.isFile()) result.set(name, file);
        else if (!local || stat) throw new Error(`Expected a regular file: ${file}`);
        continue;
      }
      const prefix = name.slice(0, star);
      const directory = local ? path.resolve(this.cwd, prefix) : rule.path;
      if (!inspect(directory)) continue;
      const suffix = name.slice(star + 1);
      for (const entry of readdirSync(directory, { withFileTypes: true })) {
        if (!entry.name.endsWith(suffix)) continue;
        const logical = prefix + entry.name;
        if (!this.resolve(logical)) continue;
        if (entry.isSymbolicLink()) throw new Error(`Invalid workspace link: ${logical}`);
        if (entry.isFile()) result.set(logical, path.join(directory, entry.name));
      }
    }
    return result;
  }

  async initialize(files: Record<string, string>, readonly: string[]) {
    const declarations = new Map<string, Mapping>();
    for (const [name, source] of Object.entries(files)) {
      const dynamic = name.includes("*");
      if (!validName(name) || (dynamic && !/^(?:[^*/]+\/)*\*\.[^*/.]+$/.test(name)))
        throw new Error(`Invalid workspace path: ${name}`);
      if (!dynamic && Object.hasOwn(files, selector(name)))
        throw new Error(`Overlapping workspace file: ${name}`);
      const readOnly = readonly.includes(name);
      declarations.set(name, {
        path: path.resolve(source),
        readonly: readOnly,
        mutableName: dynamic && !readOnly,
      });
    }
    for (const name of readonly) {
      if (!declarations.has(name)) throw new Error(`Unknown read-only file: ${name}`);
    }
    const old = this.entries(true);
    this.declarations = declarations;
    const sources = this.entries(false);
    for (const [name, file] of old) {
      if (!sources.has(name)) await unlink(file);
    }
    this.published.clear();
    for (const name of declarations.keys()) {
      if (!name.includes("*")) continue;
      const directory = path.dirname(path.join(this.cwd, name));
      inspect(directory);
      await mkdir(directory, { recursive: true });
    }
    for (const [name, source] of sources) {
      const destination = path.join(this.cwd, name);
      inspect(destination);
      await mkdir(path.dirname(destination), { recursive: true });
      const original = await realpath(source);
      if (original !== destination) await copyFile(original, destination);
      this.published.set(name, await Bun.file(destination).text());
    }
  }

  async check(name: WorkspaceTool, args: Record<string, unknown>, mode: EditMode) {
    const paths: string[] = [];
    const writing = name === WorkspaceTool.EDIT || name === WorkspaceTool.WRITE;
    if (name === WorkspaceTool.EDIT) {
      const inspection = editInspect(mode, JSON.stringify(args));
      paths.push(...inspection.paths);
      for (const operation of inspection.fileOps) {
        if (!this.resolve(operation.path)?.mutableName)
          throw new Error(`Cannot remove file: ${operation.path}`);
        if (operation.kind === "move" && operation.to) {
          if (!this.resolve(operation.to)?.mutableName)
            throw new Error(`Cannot move to: ${operation.to}`);
          paths.push(operation.to);
        }
      }
      if (!paths.length) throw new Error("Edit contains no authorized target");
    } else paths.push(String(args.path ?? "."));
    for (const raw of paths) {
      if (writing) {
        const mapping = this.resolve(raw);
        if (!mapping || mapping.readonly) throw new Error(`Read-only or unknown target: ${raw}`);
        const stat = inspect(path.join(this.cwd, raw));
        if (stat ? !stat.isFile() : !mapping.mutableName)
          throw new Error(`Invalid write target: ${raw}`);
        continue;
      }
      const entries = await splitDelimitedPathEntry(raw, this.cwd);
      for (const entry of entries ?? [raw]) {
        const selected = entry.trim();
        if (selected.includes("://") || path.isAbsolute(selected))
          throw new Error(`Unauthorized path: ${selected}`);
        const target = splitPathAndSelPreferringLiteralSync(selected, this.cwd).path;
        if (target === ".") continue;
        if (
          target.split("/").includes("..") ||
          target.includes("\\") ||
          expandPath(target) !== target
        )
          throw new Error(`Invalid workspace path: ${raw}`);
        if (name === WorkspaceTool.READ) {
          const logical = target.replace(/\/$/, "");
          if (!validName(logical) || logical.includes("*")) throw new Error(`Unknown file: ${raw}`);
          if (this.lookupValidated(logical) && inspect(path.join(this.cwd, logical))?.isFile())
            continue;
          if (![...this.declarations.keys()].some((key) => key.startsWith(`${logical}/`)))
            throw new Error(`Unknown file: ${raw}`);
        }
      }
    }
    await this.checkTree(this.cwd);
  }

  private async checkTree(directory: string): Promise<void> {
    for (const name of await readdir(directory)) {
      const target = path.join(directory, name);
      const stat = await lstat(target);
      if (stat.isSymbolicLink()) throw new Error(`Symbolic link is not authorized: ${name}`);
      if (stat.isDirectory()) await this.checkTree(target);
    }
  }

  async changes() {
    const current = this.entries(true);
    const changed: Change[] = [];
    for (const [file, previous] of this.published) {
      if (current.has(file)) continue;
      const mapping = this.resolve(file);
      if (!mapping?.mutableName) throw new Error(`Required document was removed: ${file}`);
      changed.push({ file, path: mapping.path, previous, deleted: true });
    }
    for (const [file, local] of current) {
      const mapping = this.resolve(file);
      if (!mapping || mapping.readonly) continue;
      const content = await Bun.file(local).text();
      const previous = this.published.get(file);
      if (previous === content) continue;
      changed.push({
        file,
        path: mapping.path,
        content,
        ...(previous !== undefined && { previous }),
      });
    }
    for (const change of changed) {
      if (change.content === undefined) this.published.delete(change.file);
      else this.published.set(change.file, change.content);
    }
    return changed;
  }
}
