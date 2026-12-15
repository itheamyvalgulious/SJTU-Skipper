import type { ImageContent, TextContent } from "@oh-my-pi/pi-ai";
import type { ToolDefinition } from "@oh-my-pi/pi-coding-agent/extensibility/extensions/types";
import { parseReviewReport } from "./review";
import type { SessionExtensions } from "./schemas";

interface CallbackBase {
  session_id: string;
  role: string;
  name: string;
}
export type CallbackRequest = CallbackBase &
  (
    | { kind: "context"; arguments: object }
    | { kind: "tool"; arguments: { parameters: unknown; workspace: Record<string, string> } }
    | {
        kind: "completion_hook";
        arguments: {
          text: string;
          tool_calls: ToolCallRecord[];
          workspace: Record<string, string>;
        };
      }
  );
export interface CompletionHookResult {
  continue: string;
}
export interface ExtensionToolResult {
  content: (TextContent | ImageContent)[];
  details: Record<string, unknown>;
  isError?: boolean;
}
export type CallbackResult = string | ExtensionToolResult | CompletionHookResult | null;
export type RuntimeCallback = (
  request: CallbackRequest,
  signal?: AbortSignal,
) => Promise<CallbackResult>;
export interface ToolCallRecord {
  name: string;
  arguments: unknown;
  result: unknown;
}
function isImage(part: unknown): boolean {
  return typeof part === "object" && part !== null && "type" in part && part.type === "image";
}

export function withoutToolImages(result: unknown): unknown {
  if (!result || typeof result !== "object" || !("content" in result)) return result;
  const { content } = result;
  if (!Array.isArray(content) || !content.some(isImage)) return result;
  return { ...result, content: content.filter((part) => !isImage(part)) };
}

interface DiagramReview {
  changedTargets: readonly string[];
  failedTargets: readonly string[];
  toolCalls: readonly ToolCallRecord[];
}

export function diagramStatus(
  targets: readonly string[],
  { failedTargets, toolCalls }: DiagramReview,
) {
  const failed = new Set(failedTargets);
  const attempted = new Set<string>();
  for (const { name, result } of toolCalls) {
    if (name !== "render_tikz" || !result || typeof result !== "object" || !("details" in result))
      continue;
    const details = result.details;
    if (!details || typeof details !== "object" || !("file" in details) || !("ok" in details))
      continue;
    const { file, ok } = details;
    if (typeof file !== "string" || typeof ok !== "boolean" || !targets.includes(file)) continue;
    attempted.add(file);
    if (ok) failed.delete(file);
    else failed.add(file);
  }
  return { attempted, failed };
}

interface CompletionHook {
  name: string;
  run: () => Promise<{ continue: string } | null>;
}

export async function completionHooks(
  text: string,
  targets: readonly string[] | undefined,
  hooks: NonNullable<SessionExtensions["completion_hooks"]>,
  invoke: (name: string) => Promise<CompletionHookResult | null>,
  diagramReview?: DiagramReview,
  sceneId?: string,
): Promise<string[]> {
  const pipeline: CompletionHook[] = [];
  if (targets !== undefined)
    pipeline.push({
      name: "review/report",
      run: async () => {
        try {
          const report = parseReviewReport(text, targets, sceneId);
          if (sceneId === undefined && diagramReview) {
            const { attempted, failed } = diagramStatus(targets, diagramReview);
            const missing = diagramReview.changedTargets.filter((file) => !attempted.has(file));
            if (missing.length)
              return {
                continue: `Call render_tikz for each of these files: ${JSON.stringify(missing)}.`,
              };
            const unreported = [...failed].filter(
              (file) =>
                report.correct ||
                !report.findings.some((item) => item.file_path === file && item.priority === 0),
            );
            if (unreported.length)
              return {
                continue: `Set correct to false. Report a priority 0 finding for each failed render: ${JSON.stringify(unreported)}.`,
              };
          }
          return null;
        } catch (error) {
          return {
            continue: `${error instanceof Error ? error.message : String(error)}\nReturn ONLY a raw JSON object (no leading explanation, no markdown code fences) that satisfies the review schema.`,
          };
        }
      },
    });
  const ordered = [...hooks].sort(
    (a, b) =>
      a.priority - b.priority ||
      (a.owner < b.owner ? -1 : a.owner > b.owner ? 1 : 0) ||
      (a.id < b.id ? -1 : a.id > b.id ? 1 : 0),
  );
  const names = new Set<string>();
  for (const hook of ordered) {
    const name = `${hook.owner}/${hook.id}`;
    if (names.has(name)) throw new Error(`Duplicate completion hook: ${name}`);
    names.add(name);
    pipeline.push({
      name,
      run: async () => {
        const result = await invoke(name);
        if (result === null) return null;
        if (!result.continue.trim()) throw new Error(`Invalid completion hook result: ${name}`);
        return result;
      },
    });
  }
  const reasons: string[] = [];
  for (const hook of pipeline) {
    const result = await hook.run();
    if (result) reasons.push(`[${hook.name}] ${result.continue}`);
  }
  return reasons;
}

export function extensionTools(
  tools: NonNullable<SessionExtensions["tools"]>,
  invoke: (name: string, parameters: unknown, signal?: AbortSignal) => Promise<ExtensionToolResult>,
): ToolDefinition[] {
  return tools.map((tool) => ({
    name: tool.name,
    label: tool.label ?? tool.name,
    description: tool.description,
    parameters: tool.parameters as ToolDefinition["parameters"],
    loadMode: "essential",
    execute: (_id, parameters, signal) => invoke(tool.name, parameters, signal),
  }));
}
