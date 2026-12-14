const imports = (text, dir) =>
  [...text.matchAll(/\b(?:from|import)\s*\(?\s*["'](\.{1,2}\/[^"']+)["']/g)].map((m) =>
    path.resolve(dir, m[1]),
  );

const used = "scripts/used.py";
const note = "[doc](references/my%20file.md)";
