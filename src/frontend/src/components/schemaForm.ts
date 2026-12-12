import type { JsonObject, JsonPrimitive, JsonSchema, JsonValue } from "../api/schemas";

export type SchemaValue = JsonPrimitive | undefined | SchemaValue[] | SchemaObject;
export type SchemaObject = { [key: string]: SchemaValue };

export function resolveSchema(schema: JsonSchema, root: JsonSchema): JsonSchema {
  if (!schema.$ref?.startsWith("#/")) return schema;
  let target: JsonValue | undefined = root as JsonObject;
  for (const key of schema.$ref.slice(2).split("/")) {
    if (typeof target !== "object" || target === null) return schema;
    target = (target as JsonObject)[key.replace(/~1/g, "/").replace(/~0/g, "~")];
  }
  if (typeof target !== "object" || target === null) return schema;
  const { $ref: _ref, ...rest } = schema;
  return { ...resolveSchema(target as JsonSchema, root), ...rest };
}

export function schemaType(schema: JsonSchema, value?: SchemaValue): string {
  const type = Array.isArray(schema.type)
    ? schema.type.find((item) => item !== "null")
    : schema.type;
  if (type) return type;
  if (schema.properties || schema.additionalProperties) return "object";
  if (schema.items) return "array";
  if (Array.isArray(value)) return "array";
  if (value !== null && typeof value === "object") return "object";
  if (typeof value === "boolean" || typeof value === "number") return typeof value;
  return "string";
}

export function schemaMatches(schema: JsonSchema, value: SchemaValue, root: JsonSchema): boolean {
  const resolved = resolveSchema(schema, root);
  if (resolved.anyOf) return resolved.anyOf.some((item) => schemaMatches(item, value, root));
  if (resolved.oneOf) return resolved.oneOf.some((item) => schemaMatches(item, value, root));
  if (resolved.const !== undefined) return Object.is(resolved.const, value);
  if (resolved.enum) return resolved.enum.some((item) => Object.is(item, value));
  if (value === null)
    return (
      resolved.type === "null" ||
      resolved.nullable === true ||
      (Array.isArray(resolved.type) && resolved.type.includes("null"))
    );
  if (resolved.type === undefined && !resolved.properties && !resolved.items) return true;
  const type = schemaType(resolved, value);
  if (type === "array") return Array.isArray(value);
  if (type === "object") {
    if (typeof value !== "object" || Array.isArray(value)) return false;
    return (
      (resolved.required ?? []).every((key) => key in value) &&
      Object.entries(resolved.properties ?? {}).every(
        ([key, child]) => !(key in value) || schemaMatches(child, value[key], root),
      )
    );
  }
  if (type === "integer") return Number.isInteger(value);
  return typeof value === type;
}

export function schemaDefault(schema: JsonSchema, root: JsonSchema): JsonValue {
  const resolved = resolveSchema(schema, root);
  if (resolved.default !== undefined)
    return JSON.parse(JSON.stringify(resolved.default)) as JsonValue;
  if (resolved.const !== undefined) return resolved.const;
  if (resolved.enum?.length) return resolved.enum[0] ?? null;
  const branch = (resolved.anyOf ?? resolved.oneOf)?.find(
    (item) => resolveSchema(item, root).type !== "null",
  );
  if (branch) return schemaDefault(branch, root);
  switch (schemaType(resolved)) {
    case "object":
      return Object.fromEntries(
        (resolved.required ?? []).map((key) => [
          key,
          schemaDefault(resolved.properties?.[key] ?? {}, root),
        ]),
      );
    case "array":
      return Array.from({ length: resolved.minItems ?? 0 }, () =>
        schemaDefault(resolved.items ?? {}, root),
      );
    case "boolean":
      return false;
    case "number":
    case "integer":
      return (
        resolved.minimum ??
        (resolved.exclusiveMinimum !== undefined
          ? resolved.exclusiveMinimum + (resolved.multipleOf ?? 1)
          : 0)
      );
    case "null":
      return null;
    default:
      return "";
  }
}
