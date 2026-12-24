/**
 * 测试专用：调用已安装 whiteboard-cli 0.2.13 内置的语义 SVG 节点转换器。
 *
 * 0.2.13 的公开 CLI 不提供 `--to svg`；它的 `screenshotSVG` 是 Skia 路径
 * 快照，不含 marker / stroke-dasharray。这里不改写安装包，只在 Node 的
 * 独立进程内加载安装包分块的临时副本，停用其 CLI 自启动入口，并追加一个
 * 仅供测试读取的导出名。被测的是实际安装包的转换器代码，不是测试自写的
 * SVG 生成逻辑。线上 `lark-cli whiteboard +export --output-type svg` 返回的
 * 是飞书服务端导出，不在本探针的覆盖范围。
 */
import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync, symlinkSync, unlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

export const CHUNK = "dist/chunk.B5pg3CB8.js";
export const ORIGINAL_SHA256 = "7663C2D308ABD9C8AB08626717DE1E991C45089442DFA425784C4F90704275B8";
export const PATCHED_SHA256 = "1C851A31EF500B82C252FD653F7643AB44A5A11C8481DC1F0D01DA7C02EAADC4";
const MAIN_MARKER = "(async function(){const hxH=cos;let a01;try{a01=(function(){const hxF=a03";
const EXPORT_SIGNATURE = "export{brx as $";
const TEST_EXPORT = "export { cgD as __lineArrowSvgNode };";
const RENDERER_EXPORT = "export { aJ5 as HeadlessWhiteboard };";

const sha256 = (text) => createHash("sha256").update(text, "utf8").digest("hex").toUpperCase();

/** 读取安装包分块，返回字节级证据；不读取全局缓存中的另一个副本。 */
export function inspectChunk(packageDir) {
  const path = join(packageDir, CHUNK);
  const bytes = readFileSync(path);
  const text = bytes.toString("utf8");
  const hash = sha256(text);
  if (hash !== ORIGINAL_SHA256 && hash !== PATCHED_SHA256) {
    throw new Error(`unknown whiteboard-cli chunk SHA-256: ${hash}`);
  }
  if (text.indexOf(MAIN_MARKER) < 0 || text.split(EXPORT_SIGNATURE).length !== 2) {
    throw new Error("whiteboard-cli chunk layout changed; test probe cannot locate CLI/export boundaries");
  }
  return { path, text, hash, patched: hash === PATCHED_SHA256 };
}

/**
 * 生成不执行 CLI 主函数的测试探针模块。`variant` 为 `original` 或 `patched`：
 * 后者仅替换同一个 LINE_ARROW 长度常量，以便在未改安装时也回归补丁行为。
 */
export function makeProbe(packageDir, directory, variant = "original") {
  let { text } = inspectChunk(packageDir);
  if (variant === "patched" && sha256(text) === ORIGINAL_SHA256) {
    const site = "case 0x1:return 3.5+ck1;";
    if (text.split(site).length !== 2) throw new Error("LINE_ARROW site not unique");
    text = text.replace(site, "case 0x1:return 3+ck1;");
  }
  if (variant === "original" && sha256(text) === PATCHED_SHA256) {
    const site = "case 0x1:return 3+ck1;";
    if (text.split(site).length !== 2) throw new Error("patched LINE_ARROW site not unique");
    text = text.replace(site, "case 0x1:return 3.5+ck1;");
  }
  const mainAt = text.indexOf(MAIN_MARKER);
  const exportAt = text.lastIndexOf(EXPORT_SIGNATURE);
  if (mainAt < 0 || exportAt < mainAt) throw new Error("cannot locate CLI auto-run/export boundary");
  // 先令原 CLI 的顶层 async IIFE 不执行，再在已有 export 前追加唯一测试导出。
  const head = text.slice(0, mainAt) + "if(false)" + text.slice(mainAt, exportAt);
  const probe = head + (variant === "renderer" ? RENDERER_EXPORT : TEST_EXPORT) + text.slice(exportAt);
  const file = join(directory, `whiteboard-cli-${variant}.mjs`);
  writeFileSync(file, probe, "utf8");
  return file;
}

export async function withProbe(packageDir, variant, callback) {
  const directory = mkdtempSync(join(tmpdir(), "devflow-line-arrow-"));
  // 临时探针需要从安装包的 node_modules 解析 jsdom/canvas 等依赖。
  const link = join(directory, "node_modules");
  try {
    symlinkSync(join(packageDir, "node_modules"), link, process.platform === "win32" ? "junction" : "dir");
    const file = makeProbe(packageDir, directory, variant);
    return await callback(await import(pathToFileURL(file).href));
  } finally {
    try {
      unlinkSync(link);
    } catch {
      // 链接未创建或已被移除时仍要清理临时目录本身。
    }
    rmSync(directory, { recursive: true, force: true });
  }
}

/** 对真实 PageDetail 节点调用安装包内部转换器，返回节点、defs 和原始 path 属性。 */
export async function convertConnectors(packageDir, pageDetail, variant = "original") {
  return withProbe(packageDir, variant, async (probe) => {
    const results = [];
    for (const node of pageDetail.nodes.filter((item) => item.info?.connectorV2)) {
      const context = { defs: [] };
      const converted = probe.__lineArrowSvgNode(node, context, undefined);
      if (!converted || converted.tag !== "g") continue;
      const path = converted.children.find((child) => child.tag === "path");
      if (!path) continue;
      const markerId = path.attrs["marker-end"]?.match(/^url\(#(.+)\)$/)?.[1];
      const marker = context.defs.find((definition) => definition.includes(`id="${markerId}"`)) ?? null;
      results.push({ id: node.id, path: path.attrs, marker, context, converted });
    }
    return results;
  });
}

const escapeXml = (value) =>
  String(value).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");

function serializeNode(node) {
  if (typeof node === "string") return escapeXml(node);
  const attrs = Object.entries(node.attrs ?? {}).map(([key, value]) => ` ${key}="${escapeXml(value)}"`).join("");
  const children = (node.children ?? []).map(serializeNode).join("");
  return `<${node.tag}${attrs}>${children}</${node.tag}>`;
}

/** 将单个真实 connector 的语义 SVG 节点树包成完整 SVG；marker 来自同一转换上下文。 */
export function semanticSvgFor(result) {
  const defs = (result.context.defs ?? []).join("");
  return `<svg xmlns="http://www.w3.org/2000/svg"><defs>${defs}</defs>${serializeNode(result.converted)}</svg>`;
}

/** 只返回真实的 line_arrow 语义 SVG；排除 triangle_arrow 等非目标箭头。 */
export async function lineArrowSvgs(packageDir, pageDetail, variant = "installed") {
  const results = await convertConnectors(packageDir, pageDetail, variant);
  return results
    .filter((result) => markerGeometry(result.marker).shape === "M 0 -6 L 6 0 L 0 6 M 0 0 L 6 0")
    .map((result) => ({ id: result.id, dotted: result.path["stroke-dasharray"] === "2 4", svg: semanticSvgFor(result) }));
}

/**
 * 调用 0.2.13 的公开本地 SVG 能力 screenshotSVG，用于验证它不是语义 SVG 导出。
 * 返回值只是 Skia 渲染后的路径快照，不含 marker / stroke-dasharray。
 */
export async function localScreenshotSvg(packageDir, pageDetail) {
  return withProbe(packageDir, "renderer", async (probe) => {
    const whiteboard = new probe.HeadlessWhiteboard();
    try {
      await whiteboard.init();
      await whiteboard.loadPageDetail(pageDetail);
      await whiteboard.waitForResources();
      return whiteboard.screenshotSVG({ convertTextToPaths: false }).toString("utf8");
    } finally {
      whiteboard.destroy();
    }
  });
}

/** 只解析有 line_arrow 的 marker 的数字属性；不把其他箭头类型当作 line_arrow。 */
export function markerGeometry(marker) {
  const text = marker ?? "";
  const number = (name) => {
    const match = text.match(new RegExp(`\\b${name}="([^"]+)"`));
    return match ? Number(match[1]) : NaN;
  };
  const shape = text.match(/<path\b[^>]*\bd="([^"]+)"/)?.[1] ?? null;
  return { refX: number("refX"), refY: number("refY"), shape, text };
}

/** 实线的 4 元 dasharray 是“0 0 线长-尾部 尾部”；虚线的 2 元模式不受影响。 */
export function dashTail(dash) {
  const values = String(dash ?? "").trim().split(/\s+/).map(Number);
  if (values.length !== 4 || values[0] !== 0 || values[1] !== 0) return null;
  return { line: values[2], tail: values[3] };
}

export function assertLineArrowGeometry(result, { refX, tail, width = 2 }) {
  const { marker, path, id } = result;
  const geometry = markerGeometry(marker);
  if (geometry.refX !== refX || geometry.refY !== 0) {
    throw new Error(`${id}: marker tip refX=${geometry.refX}, expected ${refX}`);
  }
  if (geometry.shape !== `M 0 ${-tail} L ${tail} 0 L 0 ${tail} M 0 0 L ${tail} 0`) {
    throw new Error(`${id}: marker path changed: ${geometry.shape}`);
  }
  if (path["stroke-width"] !== String(width)) throw new Error(`${id}: unexpected stroke-width ${path["stroke-width"]}`);
  const dash = dashTail(path["stroke-dasharray"]);
  if (!dash || dash.tail !== tail) throw new Error(`${id}: solid connector tail is ${dash?.tail}, expected ${tail}`);
  const match = path.d.match(/^M ([\d.eE+-]+) ([\d.eE+-]+) L ([\d.eE+-]+) ([\d.eE+-]+)$/);
  if (!match) throw new Error(`${id}: unexpected connector path ${path.d}`);
  const [x0, y0, x1, y1] = match.slice(1).map(Number);
  const length = Math.hypot(x1 - x0, y1 - y0);
  if (Math.abs(y1 - y0) > 1e-9 || Math.abs(dash.line - (length - tail)) > 1e-6) {
    throw new Error(`${id}: connector tail does not match its length: ${JSON.stringify(dash)}, length=${length}`);
  }
  // 只检查绑定存在；具体 marker 编号由 defs 顺序决定，不作几何断言。
  if (!path["marker-end"]?.startsWith("url(#connector-arrow-")) throw new Error(`${id}: marker binding missing`);
  return { geometry, dash };
}
