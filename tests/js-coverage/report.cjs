// Der Browser-Test erfasst V8-Coverage; Istanbul wandelt sie in Sonars LCOV-Format um.
"use strict";
const fs = require("node:fs/promises");
const path = require("node:path");
const { fileURLToPath } = require("node:url");
const v8ToIstanbul = require("v8-to-istanbul");
const { createCoverageMap } = require("istanbul-lib-coverage");
const { createContext } = require("istanbul-lib-report");
const reports = require("istanbul-reports");

async function main() {
  const root = path.resolve(__dirname, "../..");
  const output = path.join(root, "js-coverage");
  const raw = path.join(output, "raw");
  const scripts = path.join(root, "apps/portal/static/portal");
  const map = createCoverageMap({});
  for (const file of await fs.readdir(raw)) {
    if (!file.endsWith(".json")) continue;
    const { result } = JSON.parse(await fs.readFile(path.join(raw, file), "utf8"));
    for (const script of result) {
      const source = fileURLToPath(script.url);
      if (path.dirname(source) !== scripts || path.extname(source) !== ".js") {
        throw new Error("Unzulässige Quelle im Coverage-Bericht.");
      }
      const converter = v8ToIstanbul(source);
      await converter.load();
      converter.applyCoverage(script.functions);
      map.merge(converter.toIstanbul());
    }
  }
  if (!map.files().length) throw new Error("Keine Browser-Coverage vorhanden.");
  const context = createContext({ dir: output, coverageMap: map });
  reports.create("lcovonly", { projectRoot: root }).execute(context);
  reports.create("text-summary").execute(context);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
