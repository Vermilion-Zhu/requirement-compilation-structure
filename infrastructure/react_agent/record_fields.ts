import ts from "typescript";
import type { Plugin } from "vite";

// Limit the transform to distinct fields of one record separated by explicit
// delimiters. Keep authoring sources intact for exact edits and diagnostics.
const SKIP_TAGS = /^(button|a|label|option|select|textarea|svg|code|pre|script|style|title|summary|h[1-6]|th|dt|caption|figcaption)$/;
const SKIP_ROLES = /^(button|link|tab|menuitem|menuitemcheckbox|menuitemradio|option|checkbox|radio|switch|combobox|listbox|textbox|searchbox|spinbutton|slider|heading|columnheader|rowheader|gridcell|tooltip|progressbar|meter|timer)$/;
const CONTAINERS = new Set(["p", "div", "span", "li", "dd", "td", "header", "article", "section"]);
const SEPARATOR = /^\s+[·•→—|]\s+$/u;
const LEFT_DELIMITER = /^(?:[·•→—|]|.*?\s[·•→—|])\s+$/u;
const RIGHT_DELIMITER = /^\s+[·•→—|](?:\s|$)/u;

function valid(tree: ts.SourceFile) {
  return !(tree as ts.SourceFile & { parseDiagnostics?: unknown[] }).parseDiagnostics?.length;
}

function hasExcludedRole(opening: ts.JsxOpeningElement, tree: ts.SourceFile): boolean {
  for (const prop of opening.attributes.properties) {
    if (!ts.isJsxAttribute(prop) || prop.name.getText(tree) !== "role") continue;
    if (!prop.initializer || !ts.isStringLiteral(prop.initializer)) return true;
    if (SKIP_ROLES.test(prop.initializer.text.trim().toLowerCase())) return true;
  }
  return false;
}

export function renderFields(source: string) {
  if (!/\s[·•→—|]\s/u.test(source)) return;
  const parse = (text: string) => ts.createSourceFile("view.tsx", text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const tree = parse(source);
  if (!valid(tree)) return;
  const edits = new Map<number, number>();

  function field(child: ts.JsxChild | undefined) {
    if (!child) return;
    if (ts.isJsxElement(child)) {
      if (child.children.length !== 1 || hasExcludedRole(child.openingElement, tree)) return;
      if (!/^(strong|b|span)$/.test(child.openingElement.tagName.getText(tree))) return;
      child = child.children[0];
    }
    if (!ts.isJsxExpression(child) || !child.expression) return;
    const expr = child.expression;
    if (ts.isPropertyAccessExpression(expr) && ts.isIdentifier(expr.expression)) {
      return { owner: expr.expression.text, key: expr.name.text };
    }
  }

  function cleanBoundaries(children: ts.NodeArray<ts.JsxChild>, index: number, owner: string, key: string): boolean {
    const prior = index > 0 ? children[index - 1] : undefined;
    if (prior !== undefined) {
      if (!ts.isJsxText(prior)) return false;
      if (/^\s+$/u.test(prior.text)) {
        if (index > 1) {
          const prev = field(children[index - 2]);
          if (!prev || prev.owner !== owner || prev.key === key) return false;
        }
      } else if (!LEFT_DELIMITER.test(prior.text)) {
        return false;
      }
    }
    const next = index + 1 < children.length ? children[index + 1] : undefined;
    if (next !== undefined) {
      if (!ts.isJsxText(next)) return false;
      if (/^\s+$/u.test(next.text)) {
        if (index + 1 !== children.length - 1) return false;
      } else if (!RIGHT_DELIMITER.test(next.text)) {
        return false;
      }
    }
    return true;
  }

  function inspect(node: ts.Node) {
    if (ts.isJsxElement(node)) {
      const tag = node.openingElement.tagName.getText(tree);
      if (SKIP_TAGS.test(tag) || hasExcludedRole(node.openingElement, tree)) return;
      const children = node.children;
      if (CONTAINERS.has(tag)) {
        for (let i = 1; i + 1 < children.length; i++) {
          const separator = children[i];
          if (!ts.isJsxText(separator) || !SEPARATOR.test(separator.text)) continue;
          const left = field(children[i - 1]), right = field(children[i + 1]);
          if (!left || !right || left.owner !== right.owner || left.key === right.key) continue;
          const leftClean = cleanBoundaries(children, i - 1, left.owner, left.key);
          const rightClean = cleanBoundaries(children, i + 1, right.owner, right.key);
          if ((separator.text.includes("→") || separator.text.includes("—")) && (!leftClean || !rightClean)) {
            continue;
          }
          for (const [index, ok] of [[i - 1, leftClean], [i + 1, rightClean]] as const) {
            if (!ok) continue;
            const child = children[index];
            if (ts.isJsxExpression(child)) edits.set(child.getStart(tree), child.end);
          }
        }
      }
    }
    ts.forEachChild(node, inspect);
  }

  inspect(tree);
  if (!edits.size) return;
  let text = source;
  for (const [start, end] of [...edits].sort((a, b) => b[0] - a[0])) {
    text = text.slice(0, start) + "<span>" + text.slice(start, end) + "</span>" + text.slice(end);
  }
  if (valid(parse(text))) return text;
}

export const recordFields: Plugin = {
  name: "record-fields",
  enforce: "pre",
  transform(source, id) {
    const cleanId = id.split("?", 1)[0].replaceAll("\\", "/");
    if (!cleanId.endsWith(".tsx") || !cleanId.includes("/src/") || cleanId.includes("/node_modules/")) return;
    const code = renderFields(source);
    if (code !== undefined) return { code, map: null };
  },
};
