"use strict";

const fs = require("node:fs");
const path = require("node:path");

const frontendDir = __dirname;
const packageDir = path.resolve(frontendDir, "../../node_modules/glisse");
const packageJsonPath = path.join(packageDir, "package.json");
const sourcePath = path.join(packageDir, "dist/index.js");
const licensePath = path.join(packageDir, "LICENSE");
const outputDir = path.join(frontendDir, "dist/vendor");
const outputPath = path.join(outputDir, "glisse.js");
const outputLicensePath = path.join(outputDir, "glisse-LICENSE.txt");

const pkg = JSON.parse(fs.readFileSync(packageJsonPath, "utf8"));
if (pkg.name !== "glisse" || pkg.version !== "1.0.2" || pkg.license !== "MIT") {
  throw new Error(`Expected glisse@1.0.2 with MIT license; found ${pkg.name}@${pkg.version} (${pkg.license}).`);
}

let source = fs.readFileSync(sourcePath, "utf8");
const importReact = /^import \{ Children, cloneElement, createContext, forwardRef, isValidElement, useCallback, useContext, useEffect, useId, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState \} from "react";$/m;
const importJsx = /^import \{ Fragment, jsx, jsxs \} from "react\/jsx-runtime";$/m;
const importDom = /^import \{ createPortal, flushSync \} from "react-dom";$/m;
const exportPattern = /^export \{ ([^\r\n]+) \};$/m;

for (const [name, pattern] of [["React", importReact], ["jsx runtime", importJsx], ["ReactDOM", importDom]]) {
  const matches = source.match(pattern);
  if (!matches || matches.length !== 1) throw new Error(`Expected exactly one recognized ${name} import in glisse dist/index.js.`);
}
const exportMatches = [...source.matchAll(new RegExp(exportPattern.source, "gm"))];
const exportMatch = exportMatches[0];
if (exportMatches.length !== 1) {
  throw new Error("Expected exactly one final named export declaration in glisse dist/index.js.");
}
if (!/^"use client";\r?\n/.test(source)) throw new Error('Expected the "use client" directive at the start of glisse dist/index.js.');

source = source.replace(importReact, "const { Children, cloneElement, createContext, forwardRef, isValidElement, useCallback, useContext, useEffect, useId, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState } = React;");
source = source.replace(importJsx, "const { Fragment, jsx, jsxs } = jsxRuntime;");
source = source.replace(importDom, "const { createPortal, flushSync } = ReactDOM;");
source = source.replace(exportPattern, `return { ${exportMatch[1]} };`);
source = source.replace(/^"use client";\r?\n/, '"use client";\n\nexport function createGlisse(React, jsxRuntime, ReactDOM) {\n');
source += "\n}\n";

fs.mkdirSync(outputDir, { recursive: true });
fs.writeFileSync(outputPath, source, "utf8");
fs.copyFileSync(licensePath, outputLicensePath);
process.stdout.write(`Generated ${path.relative(frontendDir, outputPath)} and ${path.relative(frontendDir, outputLicensePath)}\n`);
