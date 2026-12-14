export type Decision = "allow" | "deny" | "inherit";
export type Matrix = Record<string, Record<string, Decision>>;
export interface Policy {
  permissions: { name: string; label: string; user: Decision }[];
  roles: Matrix;
}

export function roleNames(matrix: Matrix): string[] {
  const fixed = ["user", "root", "disable"];
  return [
    ...fixed,
    ...Object.keys(matrix)
      .filter((name) => !fixed.includes(name))
      .sort(),
  ];
}
