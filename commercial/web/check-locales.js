import { readFileSync, readdirSync } from "node:fs";
import { deepStrictEqual, ok } from "node:assert/strict";
function keys(object, prefix = "") {
  return Object.entries(object)
    .flatMap(([key, value]) => {
      const path = prefix + key;
      if (typeof value === "object") return keys(value, path + ".");
      ok(typeof value === "string" && value.trim(), path);
      return [path];
    })
    .sort();
}
const expected = keys(JSON.parse(readFileSync("src/locales/en.json", "utf8")));
deepStrictEqual(
  keys(JSON.parse(readFileSync("src/portal/es-UY.json", "utf8"))),
  keys(JSON.parse(readFileSync("src/portal/en.json", "utf8"))),
);
deepStrictEqual(
  keys(JSON.parse(readFileSync("src/locales/es-UY.json", "utf8"))),
  expected,
);
for (const file of readdirSync("src").filter((file) => file.endsWith(".tsx"))) {
  const source = readFileSync("src/" + file, "utf8");
  for (const match of source.matchAll(/\bt\(\s*"([^"]+)"\s*\)/g))
    ok(expected.includes(match[1]), file + " " + match[1]);
}
