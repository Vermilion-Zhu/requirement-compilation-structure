import { expect, test, type BrowserContext, type Frame, type Locator, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";

type Target = { role?: string; name?: string; text?: string; declaration?: string; within?: Target; either_action?: boolean;
  bindings?: Record<string, string>; record?: true | { column: string; value: string } | { text: string } };
type Step = { op: string; target?: Target; value?: string | number | string[]; key?: string; url?: string; actor?: string;
  check?: string; items?: Target | Target[]; width?: number; height?: number;
  scope_source?: string; navigation_role?: "button" | "link" | "either" | "menu_action";
  unique_destination?: boolean; allowed_values?: string[];
  comparison?: "members" | "ordered" | "nondecreasing" | "nonincreasing" };
type Declaration = { id: string; requirement_id: string; role: string; label: string; container?: string;
  default_accessible_name?: string; resolved_accessible_name?: string; role_alternatives?: string[]; template?: boolean;
  prose_region?: boolean };
export type CasePlan = { requirement_id: string; title: string; source: string; selection_tag: string;
  variables?: Record<string, { value: string; unique?: boolean }>; steps: Step[]; ui_checks?: string[] };

function interpolate(value: string, variables: Record<string, string>): string {
  return value.replace(/\$\{([\w.]+)\}/g, (_match, key) => {
    if (!(key in variables)) throw new Error(`Undefined case variable ${key}`);
    return variables[key];
  });
}

function declaredName(value: string, variables: Record<string, string>, bindings: Record<string, string> = {}): string {
  const slots = /\{([^{}]+)\}/g;
  if (/[{}]/.test(value.replace(slots, ""))) throw new Error("Malformed declaration template");
  return value.replace(slots, (_match, slot: string) => {
    if (!slot.trim()) throw new Error("Malformed declaration template");
    const key = Object.hasOwn(bindings, slot) ? bindings[slot] : slot;
    if (!Object.hasOwn(variables, key)) throw new Error(`Undefined declaration variable ${key}`);
    return variables[key];
  });
}

async function locate(scope: Page | Locator, target: Target, variables: Record<string, string>,
  declarations: Record<string, Declaration>, collection?: Target, requireUniqueRecord = true,
  roles?: string[]): Promise<Locator> {
  const declaration = target.declaration ? declarations[target.declaration] : undefined;
  const explicitParent = target.within ? await locate(scope, target.within, variables, declarations, collection) : undefined;
  if (typeof target.record === "object" && "column" in target.record && explicitParent) {
    return locateRecord(explicitParent, target.record.column,
      interpolate(target.record.value, variables), requireUniqueRecord);
  }
  let recordParent = explicitParent;
  if (!explicitParent && declaration?.container && declaration.container !== collection?.declaration) {
    const owner = declarations[declaration.container];
    const ownerName = owner.resolved_accessible_name ?? owner.default_accessible_name ?? owner.label;
    if (!collection?.name || owner.role !== collection.role
        || declaredName(ownerName, variables, target.bindings) !== interpolate(collection.name, variables)) {
      recordParent = await locate(scope, { declaration: declaration.container, bindings: target.bindings },
        variables, declarations, collection);
    }
  }
  const parent = recordParent ?? scope;
  if (target.text) return parent.getByText(interpolate(target.text, variables), { exact: true });
  const role = declaration?.role ?? target.role;
  if (!role) throw new Error("A target needs a declared role or text");
  const name = target.name !== undefined ? interpolate(target.name, variables) : declaration
    ? declaredName(declaration.resolved_accessible_name ?? declaration.default_accessible_name ?? declaration.label,
        variables, target.bindings) : undefined;
  const byRole = (candidate: string) =>
    parent.getByRole(candidate as Parameters<Page["getByRole"]>[0], { name, exact: true });
  const [primary, ...alternates] = roles ?? [role, ...(declaration?.role_alternatives ?? [])];
  let result = alternates.reduce((current, alternate) => current.or(byRole(alternate)), byRole(primary));
  const identityText = typeof target.record === "object" && "text" in target.record
    ? interpolate(target.record.text, variables) : undefined;
  if (identityText !== undefined) {
    if (!identityText.trim()) throw new Error("Record identity must be nonempty");
    result = result.filter({ has: result.page().getByText(identityText, { exact: true }).filter({ visible: true }) });
  }
  if (target.record === true || identityText !== undefined) {
    if (recordParent) await expect(recordParent, "Expected one collection for the record").toHaveCount(1);
    if (requireUniqueRecord) await expect(result, `Expected one record with identity ${identityText ?? name}`).toHaveCount(1);
  }
  return result;
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^{}$()|[\]\\]/g, "\\$&");
}

async function readRecordColumn(scope: Locator, column: string, checkLayout = false): Promise<{
  cells: string[]; issue?: string; columnIndex?: number; unsupportedLayout?: boolean;
}> {
  const named = scope.getByRole("columnheader", { name: column, exact: true });
  // A native thead can convey column headers without explicit scope or role.
  const title = new RegExp("^\\s*" + column.trim().split(/\s+/).map(escapeRegExp).join("\\s+") + "\\s*$");
  const nativeHeaders = scope.locator('thead th:not([role]):not([scope="row"]):not([scope="rowgroup"])')
    .filter({ hasText: title, visible: true });
  return named.or(nativeHeaders).evaluateAll((matches, checkLayout) => {
    const headers = matches.filter(header => !header.closest('[aria-hidden="true"]'));
    const rowSelector = 'tr,[role="row"]';
    const cellSelector = 'td,th,[role="cell"],[role="gridcell"],[role="rowheader"],[role="columnheader"]';
    const tableSelector = 'table,[role="table"],[role="grid"],[role="treegrid"]';
    function cells(row: Element) {
      return [...row.querySelectorAll(cellSelector)].filter(cell => cell.closest(rowSelector) === row);
    }
    function visibleText(node: Node): string {
      if (node.nodeType === Node.TEXT_NODE) return node.textContent ?? "";
      if (!(node instanceof Element) || node.matches('[hidden],[aria-hidden="true"],script,style')) return "";
      const style = getComputedStyle(node);
      if (style.display === "none" || style.visibility === "hidden" || style.visibility === "collapse"
          || style.opacity === "0") return "";
      if (node.tagName === "BR") return " ";
      // CSS layout does not insert a character boundary into the accessible record text.
      return [...node.childNodes].map(visibleText).join("");
    }
    if (headers.length !== 1) return { cells: [], issue: "Identity column matches: " + headers.length };
    const header = headers[0];
    const headerRow = header.closest(rowSelector);
    const table = header.closest(tableSelector);
    if (!headerRow || !table) return { cells: [], issue: "Identity column has no semantic table row" };
    const index = cells(headerRow).indexOf(header);
    if (index < 0) return { cells: [], issue: "Identity column position could not be read" };
    const rows = [...table.querySelectorAll(rowSelector)].filter(row =>
      row !== headerRow && row.closest(tableSelector) === table && !row.closest("thead,[aria-hidden=true]")
      && row.getClientRects().length && getComputedStyle(row).visibility === "visible");
    const rowSet = new Set<Element | null>(rows);
    const unsupportedLayout = checkLayout && (rows.some(row => rowSet.has(row.parentElement?.closest(rowSelector) ?? null))
      || [headerRow, ...rows].some(row => cells(row).some((cell, index) => row.children[index] !== cell ||
        ["colspan", "rowspan", "aria-colspan", "aria-rowspan"].some(name => Number(cell.getAttribute(name)) > 1))));
    return { columnIndex: index, unsupportedLayout, cells: rows.map(row => {
      const cell = cells(row)[index];
      return cell ? visibleText(cell).replace(/\s+/g, " ").trim() : "";
    }) };
  }, checkLayout);
}

async function locateRecord(table: Locator, column: string, identity: string, requireUniqueRecord: boolean): Promise<Locator> {
  const value = identity.replace(/\s+/g, " ").trim();
  if (!value) throw new Error("Record identity must be nonempty");
  let columnIndex = 0;
  await expect.poll(async () => {
    const count = await table.count();
    if (count !== 1) return { matches: 0, issue: `Named table matches: ${count}` };
    const state = await readRecordColumn(table, column, true);
    columnIndex = state.columnIndex ?? 0;
    const issue = state.issue ?? (state.unsupportedLayout ? "Nested rows or merged columns" : "");
    const matches = requireUniqueRecord ? state.cells.filter(cell => cell === value).length : null;
    return { matches, issue };
  }, { message: `Locate record by ${column} = ${value}` }).toEqual({ matches: requireUniqueRecord ? 1 : null, issue: "" });
  const pattern = new RegExp("^\\s*" + value.split(" ").map(escapeRegExp).join("\\s+") + "\\s*$");
  const cell = table.page().locator(`:scope > :nth-child(${columnIndex + 1}):is(td,th,[role="cell"],[role="gridcell"],[role="rowheader"])`)
    .filter({ hasText: pattern, visible: true });
  return table.locator('tr,[role="row"]').filter({ has: cell, visible: true });
}

async function checkRecordKeys(scope: Locator, column: string, expected: string[], ordered: boolean): Promise<void> {
  const token = (key: string) => new RegExp("(?<![\\p{L}\\p{N}_])"
    + escapeRegExp(key) + "(?![\\p{L}\\p{N}_])", "u");
  const matchers = expected.map(key => ({ key, matcher: token(key) }));
  if (new Set(expected).size !== expected.length || expected.some(key => !key)) {
    throw new Error("Resolved record identities must be distinct and nonempty");
  }
  const compare = (keys: string[]) => ordered ? keys : [...keys].sort();
  const goal = { keys: compare(expected), unreadable: [], issue: "" };
  let observed: { keys: string[]; unreadable: { row: number; text: string }[]; issue: string } | undefined;
  try {
    await expect.poll(async () => {
      const result = await readRecordColumn(scope, column);
      const keys: string[] = [];
      const unreadable: { row: number; text: string }[] = [];
      result.cells.forEach((cell, index) => {
        const exact = expected.includes(cell) ? [cell] : matchers.filter(item => item.matcher.test(cell)).map(item => item.key);
        if (exact.length === 1) keys.push(exact[0]);
        else unreadable.push({ row: index + 1, text: cell });
      });
      observed = { keys, unreadable, issue: result.issue ?? "" };
      return { ...observed, keys: compare(keys) };
    }).toEqual(goal);
  } catch (error) {
    if (!observed) throw error;
    throw new Error("Record keys: " + JSON.stringify({
      check: "record_keys", column, comparison: ordered ? "ordered" : "members", expected, observed,
    }), { cause: error });
  }
}

async function checkRelativeOrder(items: Locator[]): Promise<void> {
  const expected = { matches: items.map(() => 1), outOfOrder: [] };
  await expect.poll(async () => {
    const groups = await Promise.all(items.map(item => item.elementHandles()));
    const matches = groups.map(group => group.length);
    const outOfOrder: number[] = [];
    try {
      if (matches.every(count => count === 1)) {
        for (let index = 1; index < groups.length; index++) {
          const follows = await groups[index - 1][0].evaluate((previous, next) => {
            const position = previous.compareDocumentPosition(next);
            return (position & Node.DOCUMENT_POSITION_DISCONNECTED) === 0
              && (position & Node.DOCUMENT_POSITION_FOLLOWING) !== 0
              && !previous.contains(next);
          }, groups[index][0]);
          if (!follows) outOfOrder.push(index + 1);
        }
      }
      return { matches, outOfOrder };
    } finally {
      await Promise.all(groups.flat().map(handle => handle.dispose()));
    }
  }, { message: "Expected one visible element per record, in the requested relative order" }).toEqual(expected);
}

async function checkNumericOrder(items: Locator, ascending: boolean): Promise<void> {
  const amount = /^(?:(?:[A-Z]{3}|[$€£¥￥])\s*)?([+\-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?:\s*(?:[A-Z]{3}|[$€£¥￥]))?$/;
  await expect.poll(async () => {
    const text = await items.allInnerTexts();
    const numbers = text.map(value => {
      const match = value.trim().match(amount);
      return match ? Number(match[1].replaceAll(",", "").replace("−", "-")) : NaN;
    });
    if (numbers.length < 2) return `Only ${numbers.length} visible values`;
    for (let i = 0; i < numbers.length; i++) {
      if (!Number.isFinite(numbers[i])) return `Item ${i + 1} is not a readable number`;
      if (i && (ascending ? numbers[i - 1] > numbers[i] : numbers[i - 1] < numbers[i])) {
        return `Items ${i} and ${i + 1}: ${numbers[i - 1]} then ${numbers[i]} violate ${ascending ? "ascending" : "descending"} order`;
      }
    }
    return true;
  }, { message: "Expected visible, individually readable amounts in numeric order" })
    .toBe(true);
}

async function visibleInteger(target: Locator): Promise<number | null> {
  const texts = await target.filter({ visible: true }).allInnerTexts();
  if (texts.length !== 1) return null;
  const text = texts[0].trim();
  if (!/^[+\-−]?(?:\d{1,3}(?:,\d{3})+|\d+)$/.test(text)) return null;
  const value = Number(text.replaceAll(",", "").replace("−", "-"));
  return Number.isSafeInteger(value) ? value : null;
}

type DomHygieneLabels = { regionOnlyLabels: string[]; requiredRegionLabels: string[]; allowedDualLabels: string[] };

async function inspectDomHygiene(page: Page, labels: DomHygieneLabels) {
  return await page.evaluate(({ regionOnlyLabels, requiredRegionLabels, allowedDualLabels }) => {
    let warning: string | undefined;
    const isVisible = (element: Element) => {
      if (element.closest('[aria-hidden="true"]')) return false;
      const { width, height } = element.getBoundingClientRect();
      if (width <= 0 || height <= 0) return false;
      const style = getComputedStyle(element);
      return style.visibility === "visible" && style.opacity !== "0";
    };
    if (regionOnlyLabels.length) {
      const names = new Set(regionOnlyLabels);
      const required = new Set(requiredRegionLabels);
      const validRegions = new Set<string>();
      for (const element of document.querySelectorAll('section[aria-label], [role="region"][aria-label]')) {
        const label = element.getAttribute("aria-label")!.trim();
        if (names.has(label) && isVisible(element)) validRegions.add(label);
      }
      for (const element of document.querySelectorAll(":is(div, span, p)[aria-label]:not([role])")) {
        const label = element.getAttribute("aria-label")!.trim();
        if (!names.has(label) || validRegions.has(label)) continue;
        if (isVisible(element)) {
          const issue = `Declared region "${label}" appears on a visible <${element.localName}> without a role. Add role="region" or use a <section> with aria-label.`;
          if (required.has(label)) return { error: issue, warning };
          warning ??= issue;
        }
      }
    }

    const allowed = new Set(allowedDualLabels);
    const containerSelector = ':is(section, div, form, article, aside, main, [role="region"])[aria-label]';
    const excludedInputTypes = new Set(["hidden", "submit", "button", "reset"]);
    for (const control of document.querySelectorAll<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>("input, textarea, select")) {
      if (control instanceof HTMLInputElement && excludedInputTypes.has(control.type)) continue;
      if (!isVisible(control)) continue;
      const fieldLabels = new Set([control.getAttribute("aria-label")?.trim()]);
      for (const label of control.labels ?? []) {
        const copy = label.cloneNode(true) as HTMLLabelElement;
        copy.querySelectorAll("input, textarea, select, button").forEach(nested => nested.remove());
        fieldLabels.add(copy.textContent?.trim());
      }
      for (let ancestor = control.parentElement; ancestor; ancestor = ancestor.parentElement) {
        if (!ancestor.matches(containerSelector)) continue;
        const label = ancestor.getAttribute("aria-label")!.trim();
        if (label && fieldLabels.has(label) && !allowed.has(label)) {
          return { error: `Container <${ancestor.localName}> and form control <${control.localName}> share the label "${label}".`, warning };
        }
      }
    }

    return { error: null, warning };
  }, labels);
}

function pagePath(page: Page): string {
  const url = new URL(page.url());
  const hashRoute = url.hash.startsWith("#/") ? url.hash.split("?")[0] : "";
  return url.pathname + hashRoute;
}

function flexibleRoles(role: Step["navigation_role"]) {
  if (role === "menu_action") return ["link", "button", "menuitem"];
  if (role === "either") return ["link", "button"];
}

function describeStep(step: Step, index: number) {
  const { op, check, key, items, comparison, actor, scope_source, navigation_role, url, width, height } = step;
  const roles = flexibleRoles(navigation_role);
  const target = navigation_role ? { ...step.target, role: roles ? undefined : navigation_role, one_of_roles: roles } : step.target;
  const expected = op === "expect" && !step.allowed_values && !Array.isArray(step.value) ? step.value : undefined;
  const value = typeof expected === "string" ? expected.slice(0, 240) : expected;
  return { number: index + 1, op, target, check, key, items, comparison, actor, scope_source, navigation_role, url, width, height, value, allowed_values: step.allowed_values };
}

async function selectControlOption(page: Page, locator: Locator, text: string, openOnCustom = true): Promise<void> {
  await expect(locator).toHaveCount(1);
  const match = await locator.evaluate((element, target) => {
    if (element instanceof HTMLSelectElement) {
      const options = [...element.options];
      const byLabel = options.find(opt => opt.label.trim() === target.trim());
      if (byLabel) return { kind: "select", byLabel: byLabel.label };
      const byText = options.find(opt => opt.text.trim() === target.trim());
      if (byText) return { kind: "select", byLabel: byText.text };
      return { kind: "select", value: target };
    }
    if (element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement || (element as HTMLElement).isContentEditable) {
      return { kind: "input" };
    }
    return { kind: "custom" };
  }, text);
  if (match.kind === "select") {
    if (match.byLabel !== undefined) await locator.selectOption({ label: match.byLabel });
    else await locator.selectOption(match.value!);
    return;
  }
  if (openOnCustom || match.kind === "custom") {
    await locator.click();
    const option = page.getByRole("option", { name: text, exact: true }).filter({ visible: true }).first();
    if (await option.count() > 0) {
      await option.click();
      return;
    }
  }
  if (match.kind === "input") {
    await locator.fill(text);
    return;
  }
  await page.getByRole("option", { name: text, exact: true }).click();
}

async function fillGridOrControl(page: Page, locator: Locator, text: string): Promise<void> {
  await expect(locator).toHaveCount(1);
  const cellKind = await locator.evaluate(element => {
    if (element instanceof HTMLSelectElement) return "select";
    if (element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement ||
        (element as HTMLElement).isContentEditable) {
      return "direct";
    }
    if (element.getAttribute("role")?.toLowerCase() === "combobox") return "combobox";
    return element.matches('[role="gridcell"],[role="cell"],td,th') ? "cell" : "other";
  });
  if (cellKind === "select" || cellKind === "combobox") {
    await selectControlOption(page, locator, text, cellKind === "combobox");
    return;
  }
  if (cellKind !== "cell") {
    await locator.fill(text);
    return;
  }
  const innerSelector = 'input:not([type="hidden"]), textarea, [contenteditable="true"]';
  const innerEditor = locator.locator(innerSelector).filter({ visible: true }).first();
  if (await innerEditor.count() > 0) {
    await innerEditor.fill(text);
    return;
  }
  const hasFocusedCellEditor = await locator.evaluate((element, selector) => {
    const active = document.activeElement;
    if (!active?.matches(selector)) return false;
    const editor = active.getBoundingClientRect();
    if (editor.width <= 0 || editor.height <= 0 || getComputedStyle(active).visibility !== "visible") {
      return false;
    }
    if (element.contains(active)) return true;
    const cell = element.getBoundingClientRect();
    return editor.left < cell.right && editor.right > cell.left && editor.top < cell.bottom && editor.bottom > cell.top;
  }, innerSelector);
  if (hasFocusedCellEditor) {
    await page.locator(":focus").fill(text);
    return;
  }
  await locator.dblclick();
  if (await locator.evaluate(el => (el as HTMLElement).isContentEditable)) {
    await locator.fill(text);
    return;
  }
  if (await innerEditor.count() > 0) {
    await innerEditor.fill(text);
    return;
  }
  const focusedEditor = page.locator(":focus").and(page.locator(innerSelector));
  if (await focusedEditor.count() > 0) {
    await focusedEditor.fill(text);
    return;
  }
  await locator.click();
  await page.keyboard.insertText(text);
}

async function pressGridOrControl(page: Page, locator: Locator, key: string): Promise<void> {
  await expect(locator).toHaveCount(1);
  const isCellWrapper = await locator.evaluate(element =>
    !(element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement ||
      element instanceof HTMLSelectElement || (element as HTMLElement).isContentEditable) &&
    element.matches('[role="gridcell"],[role="cell"],td,th'));
  if (isCellWrapper) {
    const innerEditor = locator.locator('input:not([type="hidden"]), textarea, [contenteditable="true"]')
      .filter({ visible: true }).first();
    if (await innerEditor.count() > 0) {
      await innerEditor.press(key);
      return;
    }
    const activeInsideOrOverlay = await locator.evaluate(element => {
      const active = document.activeElement;
      if (!active) return false;
      if (element.contains(active)) return true;
      if (!active.matches('input:not([type="hidden"]), textarea, [contenteditable="true"]')) return false;
      // A floating cell editor overlaps its cell; an unrelated focused field elsewhere does not qualify.
      const cell = element.getBoundingClientRect();
      const editor = active.getBoundingClientRect();
      return editor.left < cell.right && editor.right > cell.left && editor.top < cell.bottom && editor.bottom > cell.top;
    });
    if (activeInsideOrOverlay) {
      await page.keyboard.press(key);
      return;
    }
  }
  await locator.press(key);
}

async function executeStep(page: Page, step: Step, variables: Record<string, string>,
  declarations: Record<string, Declaration>, numbers: Map<string, number>,
  counts: Map<string, number>, applicationURL?: string): Promise<void> {
  if (step.op === "goto") {
    const path = interpolate(step.url!, variables);
    await page.goto(applicationURL ? new URL(path, applicationURL).href : path);
    return;
  }
  if (step.op === "reload") {
    await page.reload();
    return;
  }
  if (step.op === "viewport") {
    await page.setViewportSize({ width: step.width!, height: step.height! });
    return;
  }
  const value = typeof step.value === "string" ? interpolate(step.value, variables) : step.value;
  if (step.op === "press" && !step.target) {
    await page.keyboard.press(value as string);
    return;
  }
  if (step.op === "expect" && step.check === "url") {
    const expectedUrl = value as string;
    const includeQuery = expectedUrl.includes("?");
    const origin = new URL(applicationURL ?? page.url()).origin;
    await expect.poll(() => {
      const parsed = new URL(page.url());
      if (parsed.origin !== origin) return `cross-origin: ${parsed.origin}${parsed.pathname}`;
      const hash = parsed.hash.startsWith("#/") ? (includeQuery ? parsed.hash : parsed.hash.split("?")[0]) : "";
      return parsed.pathname + (includeQuery ? parsed.search : "") + hash;
    }).toBe(expectedUrl);
    return;
  }
  const target = step.target!;
  const requireUniqueRecord = (step.op !== "remember_count"
    && (step.op !== "expect" || !["hidden", "count", "count_delta"].includes(step.check ?? "")));
  const navigationRole = step.navigation_role;
  const flexible = flexibleRoles(navigationRole);
  const locator = await locate(page, target, variables, declarations, undefined, requireUniqueRecord,
    flexible ?? (navigationRole ? [navigationRole] : undefined));
  if (navigationRole) {
    const action = flexible ? locator :
      await locate(page, target, variables, declarations, undefined, requireUniqueRecord, ["link", "button"]);
    await expect(action, "Expected one navigation action in the declared area").toHaveCount(1);
  }
  switch (step.op) {
    case "click":
      if (step.unique_destination) {
        const sameNameButton = await locate(page, { ...target, role: "button" }, variables, declarations);
        await expect(locator.or(sameNameButton)).toHaveCount(1);
      }
      await locator.click();
      break;
    case "dblclick": await locator.dblclick(); break;
    case "hover": await locator.hover(); break;
    case "fill": await fillGridOrControl(page, locator, value as string); break;
    case "press": await pressGridOrControl(page, locator, value as string); break;
    case "select_option": await selectControlOption(page, locator, value as string); break;
    case "check": await locator.check(); break;
    case "uncheck": await locator.uncheck(); break;
    case "remember_number": {
      await expect.poll(async () => {
        const baseline = await visibleInteger(locator);
        if (baseline === null) return false;
        numbers.set(step.key!, baseline);
        return true;
      }, { message: `Expected one visible integer to remember as "${step.key}"` }).toBe(true);
      break;
    }
    case "remember_count": {
      if (target.within) {
        await expect(await locate(page, target.within, variables, declarations)).toBeVisible();
      }
      await expect.poll(async () => {
        const first = await locator.count();
        await page.waitForTimeout(120);
        const second = await locator.count();
        if (first !== second) return false;
        counts.set(step.key!, second);
        return true;
      }, { message: `Expected settled count to remember as "${step.key}"` }).toBe(true);
      break;
    }
    case "expect": {
      const declaration = target.declaration ? declarations[target.declaration] : undefined;
      const expectedName = declaration?.resolved_accessible_name ?? declaration?.default_accessible_name;
      if (step.check === "visible" && expectedName !== undefined) {
        await expect(locator).toHaveAccessibleName(declaredName(expectedName, variables, target.bindings));
      }
      switch (step.check) {
        case "integer_at_least":
        case "integer_at_most": {
          const observed = expect.poll(() => visibleInteger(locator), {
            message: `Expected one visible integer: ${step.check} ${value}`,
          });
          if (step.check === "integer_at_least") await observed.toBeGreaterThanOrEqual(value as number);
          else await observed.toBeLessThanOrEqual(value as number);
          break;
        }
        case "number_delta": {
          const baseline = numbers.get(step.key!);
          if (baseline === undefined) throw new Error(`Missing numeric baseline "${step.key}"`);
          const expected = baseline + (value as number);
          if (!Number.isSafeInteger(expected)) throw new Error(`Numeric comparison is outside the safe integer range`);
          await expect.poll(() => visibleInteger(locator), {
            message: `Expected displayed value ${expected} at offset ${value} from "${step.key}" (${baseline})`,
          }).toBe(expected);
          break;
        }
        case "visible": await expect(locator).toBeVisible(); break;
        case "focused": await expect(locator).toBeFocused(); break;
        case "in_viewport":
          await expect(locator).toBeVisible();
          await expect(locator).toBeInViewport();
          break;
        case "hidden": await expect(locator).toBeHidden(); break;
        case "count": await expect(locator).toHaveCount(value as number); break;
        case "count_delta": {
          const baseline = counts.get(step.key!);
          if (baseline === undefined) throw new Error(`Missing count baseline "${step.key}"`);
          const expected = baseline + (value as number);
          if (!Number.isSafeInteger(expected) || expected < 0) {
            throw new Error(`Count comparison target ${expected} is invalid`);
          }
          await expect(locator).toHaveCount(expected);
          break;
        }
        case "text":
        case "contains_text": {
          const expected = value as string;
          const exact = step.check === "text";
          await expect(locator).toBeVisible();
          if (expected.includes("\n")) {
            const lines = expected.replace(/\r\n/g, "\n").split("\n").map(escapeRegExp).join("\\r?\\n");
            const pattern = exact ? new RegExp(`^${lines}$`) : new RegExp(`(?:^|\\n)${lines}(?:\\n|$)`);
            await expect(locator).toHaveText(pattern, { useInnerText: true });
          } else if (exact) await expect(locator).toHaveText(expected, { useInnerText: true });
          else await expect(locator).toContainText(expected, { useInnerText: true });
          break;
        }
        case "not_contains_text":
          if (step.scope_source) await expect(locator).toHaveCount(1);
          await expect(locator).not.toContainText(value as string);
          break;
        case "value": {
          await expect(locator).toHaveCount(1);
          if (step.allowed_values) {
            await expect(locator).toHaveValue(new RegExp("^(?:" + step.allowed_values.map(escapeRegExp).join("|") + ")$"));
            break;
          }
          const usesCellValue = await locator.evaluate(element =>
            !(element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement ||
              element instanceof HTMLSelectElement) &&
            element.matches('[role="gridcell"],[role="cell"],td,th,[contenteditable="true"]'));
          if (usesCellValue) {
            await expect(locator).toBeVisible();
            await expect.poll(() => locator.evaluate(element => {
              const editors = element.querySelectorAll<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>(
                "input,textarea,select");
              for (const editor of editors) {
                const { width, height } = editor.getBoundingClientRect();
                const style = getComputedStyle(editor);
                if (width > 0 && height > 0 && style.visibility === "visible" && style.opacity !== "0") {
                  return editor.value;
                }
              }
              return ((element as HTMLElement).innerText ?? element.textContent ?? "").replace(/\s+/g, " ").trim();
            })).toBe(value as string);
          } else {
            await expect(locator).toHaveValue(value as string);
          }
          break;
        }
        case "checked": await expect(locator).toBeChecked({ checked: value as boolean }); break;
        case "record_keys": {
          const keys = (step.value as string[]).map(key => interpolate(key, variables).replace(/\s+/g, " ").trim());
          await checkRecordKeys(locator, interpolate(step.key!, variables), keys, step.comparison === "ordered");
          break;
        }
        case "relative_order":
        case "numeric_order": {
          await expect(locator).toHaveCount(1);
          const itemLocator = async (item: Target) => (await locate(locator, item, variables, declarations, target,
            true, item.either_action ? navigationRoles : undefined))
            .filter({ visible: true });
          if (step.check === "relative_order") await checkRelativeOrder(await Promise.all((step.items as Target[]).map(itemLocator)));
          else await checkNumericOrder(await itemLocator(step.items as Target), step.comparison === "nondecreasing");
          break;
        }
        case "attribute": await expect(locator).toHaveAttribute(interpolate(step.key!, variables), value as string); break;
        case "accessible_name": await expect(locator).toHaveAccessibleName(value as string); break;
        default: throw new Error(`Unknown assertion ${step.check}`);
      }
      break;
    }
    default: throw new Error(`Unknown operation ${step.op}`);
  }
}

export async function execute(page: Page, plan: CasePlan, declarations: Record<string, Declaration>, applicationURL?: string): Promise<void> {
  const regionLabels = new Set<string>();
  const requiredRegionLabels = new Set<string>();
  const usedDeclarations = new Set(plan.ui_checks);
  const otherLabels = new Set<string>();
  const containerRoles = new Set(["region", "form", "dialog", "group", "navigation"]);
  const fieldRoles = new Set(["textbox", "searchbox", "combobox", "spinbutton", "listbox", "checkbox", "radio", "slider", "switch"]);
  const containerLabels = new Set<string>();
  const fieldLabels = new Set<string>();
  for (const declaration of Object.values(declarations)) {
    const label = (declaration.resolved_accessible_name ?? declaration.default_accessible_name ?? declaration.label).trim();
    if (!label || declaration.template || /[{}]/.test(label)) continue;
    if (declaration.role === "region") {
      if (!declaration.prose_region) {
        regionLabels.add(label);
        if (declaration.requirement_id === plan.requirement_id || usedDeclarations.has(declaration.id)) {
          requiredRegionLabels.add(label);
        }
      }
    } else {
      otherLabels.add(label);
    }
    if (containerRoles.has(declaration.role)) containerLabels.add(label);
    if (fieldRoles.has(declaration.role)) fieldLabels.add(label);
  }
  const hygieneLabels = {
    regionOnlyLabels: [...regionLabels].filter(label => !otherLabels.has(label)),
    requiredRegionLabels: [...requiredRegionLabels],
    allowedDualLabels: [...containerLabels].filter(label => fieldLabels.has(label)),
  };
  const checkedPaths = new Map<Page, Set<string>>();
  let hygieneIssue: string | null = null;
  const variables = Object.fromEntries(Object.entries(plan.variables ?? {}).map(([key, item]) => {
    if (!item.unique) return [key, item.value];
    const identity = randomUUID();
    const value = item.value.includes("${unique}")
      ? item.value.replaceAll("${unique}", identity.replaceAll("-", ""))
      : `${item.value} [${identity}]`;
    return [key, value];
  }));
  const annotations = test.info().annotations;
  const numbers = new Map<string, number>();
  const counts = new Map<string, number>();
  const diagnostic = { type: "arc-plan-step", description: "" };
  annotations.push(diagnostic);
  const domWarnings = new Set<string>();
  async function checkDom(actorPage: Page) {
    const checked = checkedPaths.get(actorPage)!;
    const path = pagePath(actorPage);
    if (hygieneIssue || checked.has(path)) return;
    const { error, warning } = await inspectDomHygiene(actorPage, hygieneLabels);
    hygieneIssue = error;
    checked.add(path);
    if (warning && !domWarnings.has(warning) && domWarnings.size < 4) {
      domWarnings.add(warning);
      annotations.push({ type: "arc-dom-warning", description: `${path}: ${warning}` });
    }
  }
  let activeActor = plan.steps[0].actor ?? "default";
  const actorPages = new Map([[activeActor, page]]);
  const actorContexts: BrowserContext[] = [];
  const recent = new Map<string, ReturnType<typeof describeStep>[]>();
  const reloads = new Map<string, { step: number; before: string; after: string }>();
  const routes = new Map<Page, { step: number; from: string; to: string }[]>();
  const removeListeners: (() => void)[] = [];
  let currentStep = 0;
  function trackRoutes(actorPage: Page) {
    checkedPaths.set(actorPage, new Set());
    let previous = pagePath(actorPage);
    const listener = (frame: Frame) => {
      if (frame !== actorPage.mainFrame()) return;
      const next = pagePath(actorPage);
      if (next === previous) return;
      const trail = routes.get(actorPage) ?? [];
      routes.set(actorPage, [...trail.slice(-4), { step: currentStep, from: previous, to: next }]);
      previous = next;
    };
    actorPage.on("framenavigated", listener);
    removeListeners.push(() => actorPage.off("framenavigated", listener));
  }
  trackRoutes(page);
  try {
    for (const [index, step] of plan.steps.entries()) {
      currentStep = index + 1;
      activeActor = step.actor ?? activeActor;
      let actorPage = actorPages.get(activeActor);
      const completed = recent.get(activeActor) ?? [];
      const location = {
        source: plan.source,
        step: describeStep(step, index),
        previous_step: index > 0 ? describeStep(plan.steps[index - 1], index - 1) : null,
        actor: activeActor === "default" ? undefined : activeActor,
        page_path_before_step: actorPage ? pagePath(actorPage) : undefined,
        recent_steps: completed.length ? completed : undefined,
        last_reload: reloads.get(activeActor),
        route_changes: actorPage ? routes.get(actorPage) : undefined,
      };
      // Record the active step before awaiting it so a test timeout can still report where it stopped.
      diagnostic.description = JSON.stringify(location);
      try {
        if (!actorPage) {
          const browser = page.context().browser();
          if (!browser) throw new Error("Named test actors need a Playwright browser fixture");
          const context = await browser.newContext({ storageState: { cookies: [], origins: [] } });
          actorContexts.push(context);
          actorPage = await context.newPage();
          actorPages.set(activeActor, actorPage);
          trackRoutes(actorPage);
        }
        await executeStep(actorPage, step, variables, declarations, numbers, counts, applicationURL);
        if (!["expect", "hover", "remember_number", "remember_count"].includes(step.op)) {
          checkedPaths.get(actorPage)?.clear();
        }
        if (step.op === "expect") await checkDom(actorPage);
        recent.set(activeActor, [...completed.slice(-3), location.step]);
        if (step.op === "reload" && location.page_path_before_step !== undefined) {
          reloads.set(activeActor, {
            step: location.step.number, before: location.page_path_before_step, after: pagePath(actorPage),
          });
        }
      } catch (error) {
        // Preserve the actual rejection alongside the expected outcome. Never
        // let a closing page or a navigation replace the original failure.
        const alerts = actorPage && step.op === "expect"
          ? await actorPage.getByRole("alert").filter({ visible: true }).allInnerTexts().catch(() => [])
          : [];
        diagnostic.description = JSON.stringify({ ...location,
          visible_alerts: alerts.length ? alerts.slice(0, 2).map(text => text.trim().slice(0, 180)) : undefined,
          page_path_at_error: actorPage ? pagePath(actorPage) : undefined,
          route_changes: actorPage ? routes.get(actorPage) : undefined,
        });
        throw error;
      }
    }
    for (const actorPage of actorPages.values()) await checkDom(actorPage);
    if (hygieneIssue) throw new Error(hygieneIssue);
    annotations.splice(annotations.indexOf(diagnostic), 1);
  } finally {
    removeListeners.forEach(remove => remove());
    await Promise.allSettled(actorContexts.map(context => context.close()));
  }
}
