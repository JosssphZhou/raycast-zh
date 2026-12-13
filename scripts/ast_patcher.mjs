#!/usr/bin/env node
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import * as acorn from './lib/vendor/acorn.mjs';

const CSS_MOD_RE = /^[a-z0-9-]+__[A-Za-z0-9_-]+_[0-9a-f]{5}$/;

export function loadLocaleData(localeDir) {
  const manifestPath = path.join(localeDir, 'manifest.json');
  const staticPath = path.join(localeDir, 'static.json');
  const templatesPath = path.join(localeDir, 'templates.json');
  const overridesPath = path.join(localeDir, 'overrides.json');

  for (const required of [manifestPath, staticPath, templatesPath, overridesPath]) {
    if (!fs.existsSync(required)) {
      throw new Error(`Missing locale file: ${required}`);
    }
  }

  const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
  const staticJson = JSON.parse(fs.readFileSync(staticPath, 'utf8'));
  const templatesJson = JSON.parse(fs.readFileSync(templatesPath, 'utf8'));
  const overridesJson = JSON.parse(fs.readFileSync(overridesPath, 'utf8'));

  const coreStatic = new Map(Object.entries(staticJson.core ?? {}));
  const extendedStatic = new Map(Object.entries(staticJson.extended ?? {}));

  const coreTemplates = new Map();
  for (const item of templatesJson.core ?? []) {
    coreTemplates.set(JSON.stringify(item.from), item.to);
  }
  const extendedTemplates = new Map();
  for (const item of templatesJson.extended ?? []) {
    extendedTemplates.set(JSON.stringify(item.from), item.to);
  }

  return {
    manifest,
    coreStatic,
    extendedStatic,
    coreTemplates,
    extendedTemplates,
    filePrefixOverrides: overridesJson.filePrefixOverrides ?? {},
    uiProps: new Set(manifest.uiProperties ?? []),
    backendCoreProps: new Set(manifest.backendCoreProperties ?? []),
    backendExtendedProps: new Set(manifest.backendExtendedProperties ?? []),
    skipAllPrefixes: manifest.skipAllFilePrefixes ?? [],
    skipExtendedPrefixes: manifest.skipExtendedFilePrefixes ?? [],
    skipJsxChildrenTags: new Set(manifest.skipJsxChildrenTags ?? []),
  };
}

function getStaticString(node) {
  if (!node) return null;
  if (node.type === 'Literal' && typeof node.value === 'string') return node.value;
  if (node.type === 'TemplateLiteral' && node.expressions.length === 0 && node.quasis.length === 1) {
    return node.quasis[0].value.cooked;
  }
  return null;
}

function propKeyName(prop) {
  if (!prop || prop.type !== 'Property') return null;
  if (!prop.computed && prop.key.type === 'Identifier') return prop.key.name;
  if (prop.key.type === 'Literal' && typeof prop.key.value === 'string') return prop.key.value;
  return null;
}

function isCssModuleObject(objNode) {
  if (!objNode || objNode.type !== 'ObjectExpression') return false;
  for (const prop of objNode.properties) {
    if (prop.type === 'Property') {
      const value = getStaticString(prop.value);
      if (value && CSS_MOD_RE.test(value)) return true;
    }
  }
  return false;
}

function getUiPropContext(ancestors, uiProps, skipJsxChildrenTags) {
  if (ancestors.length > 0 && ancestors[ancestors.length - 1].node.type === 'TaggedTemplateExpression') {
    return null;
  }

  for (let i = ancestors.length - 1; i >= 0; i--) {
    const { node, key } = ancestors[i];
    if (node.type === 'Property' && key === 'value') {
      const propName = propKeyName(node);
      if (!uiProps.has(propName)) return null;

      if (i >= 1) {
        const objAnc = ancestors[i - 1];
        if (objAnc.node.type === 'ObjectExpression') {
          if (isCssModuleObject(objAnc.node)) return null;
          if (propName === 'children' && i >= 2) {
            const callAnc = ancestors[i - 2];
            if (
              callAnc.node.type === 'CallExpression' &&
              callAnc.node.arguments.length >= 2 &&
              callAnc.node.arguments[1] === objAnc.node
            ) {
              const tag = getStaticString(callAnc.node.arguments[0]);
              if (tag && skipJsxChildrenTags.has(tag)) return null;
            }
          }
        }
      }
      return propName;
    }
    if (node.type === 'Property' && key === 'key') return null;
    if (node.type === 'BinaryExpression') {
      if (node.operator === '+') continue;
      return null;
    }
    if (node.type === 'ConditionalExpression' && (key === 'consequent' || key === 'alternate')) continue;
    if (node.type === 'LogicalExpression' && (key === 'right' || node.operator !== '&&')) continue;
    if (node.type === 'ArrayExpression') continue;
    return null;
  }
  return null;
}

function encodeStringLiteral(str) {
  // Escape U+2028/U+2029 so emitted literals stay valid in every JS parser.
  return JSON.stringify(str)
    .replace(/\u2028/g, '\\u2028')
    .replace(/\u2029/g, '\\u2029');
}

function encodeTemplateQuasi(str) {
  return str
    .replace(/\\/g, '\\\\')
    .replace(/`/g, '\\`')
    .replace(/\$\{/g, '\\${')
    .replace(/\r/g, '\\r')
    .replace(/\n/g, '\\n')
    .replace(/\t/g, '\\t')
    .replace(/\u2028/g, '\\u2028')
    .replace(/\u2029/g, '\\u2029');
}

function verifyIsomorphic(before, after) {
  if (before === after) return true;
  if (!before || !after || typeof before !== 'object' || typeof after !== 'object') {
    return before === after;
  }
  if (Array.isArray(before) || Array.isArray(after)) {
    if (!Array.isArray(before) || !Array.isArray(after) || before.length !== after.length) return false;
    for (let i = 0; i < before.length; i++) {
      if (!verifyIsomorphic(before[i], after[i])) return false;
    }
    return true;
  }
  if (getStaticString(before) !== null && getStaticString(after) !== null) return true;
  if (before.type !== after.type) return false;
  if (before.type === 'TemplateElement') return true;
  for (const key of Object.keys(before)) {
    if (key === 'start' || key === 'end' || key === 'raw') continue;
    if (!verifyIsomorphic(before[key], after[key])) return false;
  }
  return true;
}

export function patchSource(code, relPath, localeData) {
  const base = path.basename(relPath);
  const isBackend = relPath === 'backend/index.mjs';
  const allowExtended = !localeData.skipExtendedPrefixes.some((prefix) => base.startsWith(prefix));

  const activeOverrides = {};
  for (const [prefix, mapping] of Object.entries(localeData.filePrefixOverrides)) {
    if (base.startsWith(prefix)) {
      Object.assign(activeOverrides, mapping);
    }
  }

  const astBefore = acorn.parse(code, { ecmaVersion: 'latest', sourceType: 'module', allowHashBang: true });
  const edits = [];
  let coreStaticHits = 0;
  let coreTemplateHits = 0;
  let extendedStaticHits = 0;
  let extendedTemplateHits = 0;

  function lookupStatic(en, uiProp) {
    if (Object.prototype.hasOwnProperty.call(activeOverrides, en)) {
      return { zh: activeOverrides[en], tier: 'core' };
    }
    if (localeData.coreStatic.has(en)) {
      if (!isBackend || localeData.backendCoreProps.has(uiProp)) {
        return { zh: localeData.coreStatic.get(en), tier: 'core' };
      }
    }
    if (allowExtended && localeData.extendedStatic.has(en)) {
      if (!isBackend || localeData.backendExtendedProps.has(uiProp)) {
        return { zh: localeData.extendedStatic.get(en), tier: 'extended' };
      }
    }
    return null;
  }

  function lookupTemplate(quasisKey, uiProp) {
    if (localeData.coreTemplates.has(quasisKey)) {
      if (!isBackend || localeData.backendCoreProps.has(uiProp)) {
        return { quasisTo: localeData.coreTemplates.get(quasisKey), tier: 'core' };
      }
    }
    if (allowExtended && localeData.extendedTemplates.has(quasisKey)) {
      if (!isBackend || localeData.backendExtendedProps.has(uiProp)) {
        return { quasisTo: localeData.extendedTemplates.get(quasisKey), tier: 'extended' };
      }
    }
    return null;
  }

  function walk(node, ancestors) {
    if (!node || typeof node !== 'object') return;
    if (Array.isArray(node)) {
      for (let i = 0; i < node.length; i++) walk(node[i], ancestors);
      return;
    }

    const staticText = getStaticString(node);
    if (staticText !== null) {
      const uiProp = getUiPropContext(ancestors, localeData.uiProps, localeData.skipJsxChildrenTags);
      if (uiProp) {
        const hit = lookupStatic(staticText, uiProp);
        if (hit && hit.zh !== staticText) {
          edits.push({ start: node.start, end: node.end, replacement: encodeStringLiteral(hit.zh) });
          if (hit.tier === 'core') coreStaticHits++;
          else extendedStaticHits++;
        }
      }
      return;
    }

    if (node.type === 'TemplateLiteral' && node.expressions.length > 0) {
      const uiProp = getUiPropContext(ancestors, localeData.uiProps, localeData.skipJsxChildrenTags);
      if (uiProp) {
        const quasisFrom = node.quasis.map((q) => q.value.cooked);
        const hit = lookupTemplate(JSON.stringify(quasisFrom), uiProp);
        if (hit && hit.quasisTo.length === node.quasis.length) {
          let changed = false;
          for (let i = 0; i < node.quasis.length; i++) {
            if (quasisFrom[i] !== hit.quasisTo[i]) {
              const quasi = node.quasis[i];
              edits.push({ start: quasi.start, end: quasi.end, replacement: encodeTemplateQuasi(hit.quasisTo[i]) });
              changed = true;
            }
          }
          if (changed) {
            if (hit.tier === 'core') coreTemplateHits++;
            else extendedTemplateHits++;
          }
        }
      }
      ancestors.push({ node, key: 'expressions' });
      for (const expr of node.expressions) walk(expr, ancestors);
      ancestors.pop();
      return;
    }

    for (const key of Object.keys(node)) {
      if (key === 'start' || key === 'end' || key === 'raw' || key === 'type') continue;
      const value = node[key];
      if (value && typeof value === 'object') {
        ancestors.push({ node, key });
        walk(value, ancestors);
        ancestors.pop();
      }
    }
  }

  walk(astBefore.body, []);
  if (edits.length === 0) {
    return {
      changed: false,
      output: code,
      coreStaticHits: 0,
      coreTemplateHits: 0,
      extendedStaticHits: 0,
      extendedTemplateHits: 0,
      totalEdits: 0,
    };
  }

  edits.sort((a, b) => a.start - b.start);
  for (let i = 1; i < edits.length; i++) {
    if (edits[i - 1].end > edits[i].start) {
      throw new Error(
        `Overlapping AST edits in ${relPath}: [${edits[i - 1].start},${edits[i - 1].end}] vs [${edits[i].start},${edits[i].end}]`
      );
    }
  }

  let output = code;
  for (let i = edits.length - 1; i >= 0; i--) {
    const edit = edits[i];
    output = output.slice(0, edit.start) + edit.replacement + output.slice(edit.end);
  }

  const astAfter = acorn.parse(output, { ecmaVersion: 'latest', sourceType: 'module', allowHashBang: true });
  if (!verifyIsomorphic(astBefore.body, astAfter.body)) {
    throw new Error(`AST isomorphism verification failed for ${relPath}`);
  }

  return {
    changed: true,
    output,
    coreStaticHits,
    coreTemplateHits,
    extendedStaticHits,
    extendedTemplateHits,
    totalEdits: edits.length,
  };
}

function syntaxCheckEsm(sourceText, relPath) {
  try {
    execFileSync(process.execPath, ['--input-type=module', '--check'], {
      input: sourceText,
      stdio: ['pipe', 'pipe', 'pipe'],
      maxBuffer: 64 * 1024 * 1024,
    });
  } catch (err) {
    const stderr = err.stderr ? err.stderr.toString('utf8').trim() : err.message;
    throw new Error(`Node syntax check failed for ${relPath}: ${stderr}`);
  }
}

export function patchAppResources(appPath, localeDir, { dryRun = false } = {}) {
  const localeData = loadLocaleData(localeDir);
  const resDir = path.join(appPath, localeData.manifest.resourceBundleSubpath);
  if (!fs.existsSync(resDir) || !fs.statSync(resDir).isDirectory()) {
    throw new Error(`Raycast resource bundle directory not found: ${resDir}`);
  }

  const targetFiles = [];
  const frontendDir = path.join(resDir, 'frontend');
  if (fs.existsSync(frontendDir) && fs.statSync(frontendDir).isDirectory()) {
    const entries = fs
      .readdirSync(frontendDir)
      .filter((name) => name.endsWith('.js') && !localeData.skipAllPrefixes.some((p) => name.startsWith(p)))
      .sort();
    for (const name of entries) {
      targetFiles.push(path.join('frontend', name));
    }
  }

  const backendEntry = path.join(resDir, 'backend', 'index.mjs');
  if (fs.existsSync(backendEntry) && fs.statSync(backendEntry).isFile()) {
    targetFiles.push('backend/index.mjs');
  }

  const stats = {
    dryRun,
    locale: localeData.manifest.locale,
    filesScanned: targetFiles.length,
    filesModified: 0,
    astVerified: 0,
    syntaxChecked: 0,
    coreStaticHits: 0,
    coreTemplateHits: 0,
    extendedStaticHits: 0,
    extendedTemplateHits: 0,
    totalLocalizedOccurrences: 0,
    topModifiedFiles: [],
  };

  const modifiedList = [];

  for (const relPath of targetFiles) {
    const absPath = path.join(resDir, relPath);
    const source = fs.readFileSync(absPath, 'utf8');
    const result = patchSource(source, relPath, localeData);
    if (!result.changed) continue;

    stats.astVerified++;
    syntaxCheckEsm(result.output, relPath);
    stats.syntaxChecked++;

    if (!dryRun) {
      const tmpPath = `${absPath}.raycast-zh-tmp-${process.pid}`;
      fs.writeFileSync(tmpPath, result.output, 'utf8');
      fs.renameSync(tmpPath, absPath);
    }

    stats.filesModified++;
    stats.coreStaticHits += result.coreStaticHits;
    stats.coreTemplateHits += result.coreTemplateHits;
    stats.extendedStaticHits += result.extendedStaticHits;
    stats.extendedTemplateHits += result.extendedTemplateHits;
    modifiedList.push({
      file: relPath,
      coreStatic: result.coreStaticHits,
      coreTemplate: result.coreTemplateHits,
      extendedStatic: result.extendedStaticHits,
      extendedTemplate: result.extendedTemplateHits,
      totalEdits: result.totalEdits,
    });
  }

  stats.totalLocalizedOccurrences =
    stats.coreStaticHits + stats.coreTemplateHits + stats.extendedStaticHits + stats.extendedTemplateHits;
  stats.topModifiedFiles = modifiedList.sort((a, b) => b.totalEdits - a.totalEdits).slice(0, 15);
  return stats;
}

function parseCliArgs(argv) {
  const args = { app: null, localeDir: null, dryRun: false, json: false };
  for (let i = 0; i < argv.length; i++) {
    const token = argv[i];
    if (token === '--app') args.app = argv[++i];
    else if (token === '--locale-dir') args.localeDir = argv[++i];
    else if (token === '--dry-run') args.dryRun = true;
    else if (token === '--json') args.json = true;
    else if (token === '-h' || token === '--help') {
      console.log('Usage: ast_patcher.mjs --app <Raycast.app> --locale-dir <locales/zh-CN> [--dry-run] [--json]');
      process.exit(0);
    } else {
      throw new Error(`Unknown argument: ${token}`);
    }
  }
  if (!args.app || !args.localeDir) {
    throw new Error('Both --app and --locale-dir are required.');
  }
  return args;
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  try {
    const opts = parseCliArgs(process.argv.slice(2));
    const summary = patchAppResources(path.resolve(opts.app), path.resolve(opts.localeDir), {
      dryRun: opts.dryRun,
    });
    if (opts.json) {
      process.stdout.write(`${JSON.stringify(summary, null, 2)}\n`);
    } else {
      const mode = summary.dryRun ? '[dry-run] ' : '';
      console.log(
        `${mode}Scanned ${summary.filesScanned} files; localized ${summary.totalLocalizedOccurrences} UI strings across ${summary.filesModified} files (AST verified: ${summary.astVerified}, syntax checked: ${summary.syntaxChecked}).`
      );
    }
  } catch (err) {
    console.error(`Error: ${err.message}`);
    process.exit(1);
  }
}
